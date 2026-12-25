"""Client of a knowledge service that runs as a separate process and speaks JSON lines. This repository holds no data of it.

The service is named by the environment, because its place differs between machines:
    KNOWLEDGE_CMD   "python -m tools.kg.access pipe --db build/skeleton.db --tier0 build/tier0"
    KNOWLEDGE_ROOT  the folder the command starts in
    KNOWLEDGE_AFTER "python -m tools.kg.after_run"      optional: gets the path of every finished run, for the reading queue

In a run config:
    knowledge: {shadow: true}                 what the service knows about every claim is written down; no score changes
    knowledge: {shadow: true, tier0: true}    also adds its literature candidates to the pool (this changes what is read)
    knowledge: {..., release: ID}             start only on this data release

The date and the release are pinned when the run starts; an answer for another date or release stops the call.

`forecast` is the code of one card. The service finds the trial behind it in a closed file (its command names the file), hides that trial and
what is linked to it, and opens the rest of its data as it was known before the day of the card. One process serves one forecast: no call
can change the code, and the caller never learns which trial it is. Without a code the service hides everything about any benchmark trial.

    python -m hyparena.search.knowledge RUN.json --out RUN.shadow.json      # shadow pass over a saved run, no model calls
"""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import threading


class KnowledgeError(RuntimeError):
    pass


def split(command: str, windows: bool = os.name == "nt") -> list[str]:
    """Like the shell of the machine: a backslash is part of a Windows path, elsewhere it is an escape."""
    if not windows:
        return shlex.split(command)
    return [x[1:-1] if len(x) > 1 and x[0] == x[-1] and x[0] in "\"'" else x for x in shlex.split(command, posix=False)]


class Knowledge:
    def __init__(self, as_of: str | None = None, release: str | None = None, cmd: list[str] | None = None, cwd: str | None = None, log: str | None = None,
                 forecast: str | None = None):
        cmd = cmd or split(os.environ.get("KNOWLEDGE_CMD", ""))
        if not cmd:
            raise KnowledgeError("the config asks for `knowledge`, but KNOWLEDGE_CMD is not set")
        self.as_of, self.forecast, self.lock, self.errors = as_of or date.today().isoformat(), forecast, threading.Lock(), []
        cmd = [*cmd, "--as-of", self.as_of, *(["--release", release] if release else []), *(["--log", log] if log else []), *(["--forecast", forecast] if forecast else [])]
        self.process = subprocess.Popen(cmd, cwd=cwd or os.environ.get("KNOWLEDGE_ROOT") or None, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        text=True, encoding="utf-8")
        try:
            hello = self._line()
            if hello.get("as_of") != self.as_of or not hello.get("ready") or release not in (None, hello["ready"]):
                raise KnowledgeError(hello.get("error") or f"the service did not accept {self.as_of} and release {release}")
            if hello.get("forecast") != forecast:                          # an older service would ignore the code and hide by the common list
                raise KnowledgeError("the service does not serve this forecast alone")
        except KnowledgeError:
            self.close()
            raise
        self.release, self.tools = hello["ready"], list(hello.get("tools") or [])

    def _line(self) -> dict:
        line = self.process.stdout.readline()
        if not line:
            raise KnowledgeError("the knowledge service stopped")
        try:
            return json.loads(line)
        except ValueError as e:
            raise KnowledgeError("the knowledge service did not answer in JSON") from e

    def call(self, tool: str, **args) -> dict:
        """The whole answer {release, as_of, coverage, answer}. Safe from several threads."""
        with self.lock:
            try:
                self.process.stdin.write(json.dumps({"tool": tool, "as_of": self.as_of, "release": self.release, **args}, ensure_ascii=False, default=str) + "\n")
                self.process.stdin.flush()
            except OSError as e:
                raise KnowledgeError("the knowledge service stopped") from e
            value = self._line()
        if "error" in value:
            raise KnowledgeError(f"{tool}: {value['error']}")
        if (value.get("release"), value.get("as_of")) != (self.release, self.as_of):
            raise KnowledgeError(f"{tool}: the answer is for {value.get('release')} on {value.get('as_of')}, the run is pinned to {self.release} on {self.as_of}")
        return value

    def tier0_leads(self, query: str, as_of: str | None = None, top_k: int = 100) -> list[str]:
        """`tier0_provider` of retrieve_unified_medcpt. A failure is kept in `errors`: a run without the channel must say so."""
        try:
            if as_of and as_of != self.as_of:
                raise KnowledgeError(f"asked as of {as_of}, the run is pinned to {self.as_of}")
            answer = self.call("search_literature", query=query, limit=top_k)["answer"]
            if answer["status"] != "searched":
                raise KnowledgeError("search_literature: " + answer["status"])
            return [str(a["pmid"]) for a in answer["articles"] if a.get("pmid")]
        except KnowledgeError as e:
            self.errors.append(str(e))
            raise

    def meta(self) -> dict:
        return {"release": self.release, "as_of": self.as_of, "errors": list(self.errors), **({"forecast": self.forecast} if self.forecast else {})}

    def close(self):
        for stream in (self.process.stdin, self.process.stdout):
            stream.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _pmids(records) -> set[str]:
    return {str(r["linked_pmid"]) for r in records or [] if str(r.get("linked_pmid") or "").isdigit()}


def shadow_item(item: dict, k: Knowledge) -> dict:
    """What the service has for one hypothesis next to what the run found. Reads the item, never changes it."""
    card, ver = item.get("card") or {}, item.get("verification") or {}
    found = {c.get("id"): c for c in ver.get("claims") or []}
    read = {str(p) for p in ver.get("searched_pmids") or []}
    claims, errors = [], []
    for claim in card.get("claims") or []:
        mine = found.get(claim["id"]) or {}
        used = {side: _pmids(mine.get(side)) for side in ("evidence", "counterevidence")}
        row = {"claim": claim["id"], "run": {s: sorted(v) for s, v in used.items()}}
        try:
            records = k.call("search_claim", claim={f: claim[f] for f in ("id", "subject", "relation", "object", "qualifiers") if f in claim})["answer"]["records"]
            have = {side: _pmids(records.get(side)) for side in ("evidence", "counterevidence")}
            row["graph"] = {s: sorted(v) for s, v in have.items()}
            row["graph_new"] = sorted((have["evidence"] | have["counterevidence"]) - used["evidence"] - used["counterevidence"])
            row["graph_never_read"] = sorted(set(row["graph_new"]) - read)
            row["opposite"] = sorted((have["evidence"] & used["counterevidence"]) | (have["counterevidence"] & used["evidence"]))
        except KnowledgeError as e:
            errors.append(str(e))
        claims.append(row)
    out = {"claims": claims}
    pico = card.get("pico") or {}
    names = [i.get("label") for i in pico.get("intervention") or [] if i.get("label")]
    outcome = (pico.get("outcome") or {}).get("label") or ""
    try:
        if names:
            out["pairs"] = k.call("pair_summary", intervention=names[0], outcome=outcome)["answer"]["pairs"][:10]
            found = k.call("search_registries", words=f"{names[0]} {(pico.get('population') or {}).get('condition') or ''}", limit=20)["answer"]
            out["trials"], out["trials_match"] = [t["trial"] for t in found["trials"]], found.get("match")
    except KnowledgeError as e:
        errors.append(str(e))
    return {**out, **({"errors": errors} if errors else {})}


def shadow(result: dict, k: Knowledge) -> dict:
    """{hypothesis id: ...} for the finished result; the caller stores it beside the scores."""
    return {x["id"]: shadow_item(x, k) for x in result["items"] if x.get("card")}


def summary(value: dict) -> dict:
    claims = [c for x in value.values() for c in x["claims"]]
    return {"hypotheses": len(value), "claims": len(claims), "claims_known_to_graph": sum(any((c.get("graph") or {}).values()) for c in claims),
            "claims_with_new_papers": sum(bool(c.get("graph_never_read")) for c in claims),
            "new_papers": len({p for c in claims for p in c.get("graph_never_read") or []}),
            "opposite": sum(bool(c.get("opposite")) for c in claims), "errors": sum(len(x.get("errors") or []) for x in value.values())}


def hand_over(path: Path) -> str:
    """Give the saved run to KNOWLEDGE_AFTER. The run is already on disk, so a failure is reported and does not lose it."""
    cmd = split(os.environ.get("KNOWLEDGE_AFTER", ""))
    if not cmd:
        return "no: KNOWLEDGE_AFTER is not set"
    try:
        done = subprocess.run([*cmd, str(path.resolve())], cwd=os.environ.get("KNOWLEDGE_ROOT") or None, capture_output=True, text=True, encoding="utf-8", timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"no: {type(e).__name__}"
    lines = (done.stdout if not done.returncode else done.stderr).strip().splitlines() or ["no message"]
    return lines[-1] if not done.returncode else "no: " + lines[-1]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("run", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--release")
    a = ap.parse_args(argv)
    result = json.loads(a.run.read_text(encoding="utf-8"))
    with Knowledge(result["meta"].get("as_of"), a.release) as k:
        value = shadow(result, k)
        a.out.write_text(json.dumps({"knowledge": k.meta(), "summary": summary(value), "items": value}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary(value)))


if __name__ == "__main__":
    sys.exit(main())
