"""What a benchmark is, fixed by hashes, and what a run must be to be counted on it.

    python -m hyparena.system.forecast_contract make --id benchmark-v1.1 --cases CASES --key KEY --sets SETS --numbers NUMBERS     # the hashes, for specs/system/forecast-contracts.json

`specs/system/forecast-contracts.json` names the benchmarks. Of each it holds hashes only: of the whole files (cards with their targets and dates, key with
labels and pairs, named sets of pairs, reported numbers) and of every card row, without its code. Nothing of it tells a label and nothing of it is put in a prompt.
There is no option to pass: the benchmark is found by the cards themselves, so the commands of the protocol stay as they are.

- `of`         the benchmark that the cards belong to. Any part of its cards will do: a plan is asked in stages. One changed card among them is refused.
               Cards of no benchmark can be asked only of the stand-in that calls no model.
- `written`    what a run writes down: the benchmark, the hash of every card row, of every row of the context, of the added wordings.
- `run_fault`  whether the saved rows are those of the manifest, once each, on the same cards and context.
- `stage_fault` whether every request of the folder has a final answer. Asked by the count.
- `files_fault` whether key, sets and numbers are the frozen ones. It is asked by the count and never by the program that asks the model.

A folder made before this file has no such record. It is refused and not converted: what it was asked on cannot be proved afterwards.
`masked` and `reworded` are added to the frozen cards later, by rules of their own. They are not a part of the benchmark; the run that uses them holds their hash.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path

PLACE = Path(__file__).resolve().parents[2] / "specs/system/forecast-contracts.json"
ADDED = ("masked", "reworded")
FILES = ("cases", "key", "sets", "numbers")
STAND_IN = {"model": "stand-in"}
STANDING = ("admission", "evidence", "voice", "open_fields")      # what the graph says a row may be used for (longevity-kg, tools/kg/evidence.py)


def sha(value) -> str:
    return hashlib.sha256((value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)).encode()).hexdigest()


def known() -> dict[str, dict]:
    return json.loads(PLACE.read_text(encoding="utf-8"))


def frozen(case: dict) -> dict:
    return {k: v for k, v in case.items() if k not in ADDED}


def row_sha(case: dict) -> str:
    return sha(frozen(case))[:16]


def text_of(cases: list[dict]) -> str:
    """The frozen file again, byte for byte, out of cards that may hold added wordings."""
    return "".join(json.dumps(frozen(c), ensure_ascii=False) + "\n" for c in cases)


def make(cases: list[dict], **files: Path) -> dict:
    texts = {n: p.read_text(encoding="utf-8") for n, p in files.items() if p}
    return dict(cards=len(cases), files=dict(cases=sha(text_of(cases)), **{n: sha(t) for n, t in texts.items()}), rows=sorted(map(row_sha, cases)))


def of(cases: list[dict]) -> tuple[dict | None, str | None]:
    """(the benchmark of these cards with its name and hash, or None; what is wrong)."""
    mine = [row_sha(c) for c in cases]
    for name, c in known().items():
        have = set(c["rows"])
        if bad := [x["code"] for x, h in zip(cases, mine) if h not in have]:
            if len(bad) < len(cases):
                return None, f"{len(bad)} of {len(cases)} cards are not those of {name}: {sorted(bad)[:5]}"
            continue
        if len(set(mine)) != len(mine):
            return None, "a card is given twice"
        return dict(id=name, sha256=sha(c), cards=c["cards"], **{k: c[k] for k in ("files", "note") if k in c}), None
    return None, None


def is_evidence(row: dict) -> bool:
    """Accepted and called evidence by the graph itself. A missing mark is a no."""
    return row.get("evidence") is True and row.get("admission") == "accepted"


# ---- what a run writes down

def seal(row: dict) -> str:
    return sha({k: v for k, v in row.items() if k != "seal"})


def written(cases: list[dict], variants, given: dict[tuple, dict]) -> dict:
    """Goes into the manifest, so a second start with another card, wording or context is refused by the comparison of manifests."""
    parts = defaultdict(dict)
    for (code, part), g in sorted(given.items()):
        parts[part][code] = sha(g)
    bench, _ = of(cases)
    return dict(benchmark={k: bench[k] for k in ("id", "sha256")} if bench else None, case_rows={c["code"]: row_sha(c) for c in sorted(cases, key=lambda c: c["code"])},
                added={v: {c["code"]: sha(c[v]) for c in cases if c.get(v)} for v in ADDED if v in variants}, context_rows=dict(parts))


def start_fault(cases: list[dict], model: dict, given: dict[tuple, dict]) -> str | None:
    """Why this run may not start."""
    bench, why = of(cases)
    if why:
        return why
    if bad := [f"{c}/{p}" for (c, p), g in sorted(given.items()) if any(x["kind"] == "row" and not is_evidence(x) for x in g["items"])]:
        return f"the context holds rows of the graph that are not accepted as evidence: {bad[:5]}"
    if not bench:
        return None if model == STAND_IN else "these cards are of no known benchmark (specs/system/forecast-contracts.json): only the stand-in may be asked"
    if bad := [f"{c}/{p}" for (c, p), g in sorted(given.items()) if g.get("seal") != seal(g)]:
        return f"the context was changed after it was made, or was made before it was sealed: {bad[:5]}"
    return None


# ---- what may be counted

def run_fault(manifest: dict, rows: list[dict], cases: list[dict], attempts: int, parts_of: dict[str, tuple]) -> str | None:
    """Why the answers of this folder may not be used. `parts_of`: the parts of the context that each arm needs."""
    if "case_rows" not in manifest:
        return "the run was made before the benchmark was written into runs: it is not counted and not converted"
    if manifest["benchmark"] is None and manifest["model"] != STAND_IN:
        return "a real model was asked on cards of no known benchmark"
    if manifest["benchmark"] and sha(known().get(manifest["benchmark"]["id"])) != manifest["benchmark"]["sha256"]:
        return f"{manifest['benchmark']['id']} is not the benchmark that is known here under this name"
    by, mine, seal_ = {c["code"]: c for c in cases}, manifest["case_rows"], sha(manifest)
    if bad := [c for c, h in mine.items() if c not in by or row_sha(by[c]) != h]:
        return f"the cards, targets, versions or dates differ from those that were asked: {sorted(bad)[:5]}"
    if bad := [f"{c}/{v}" for v, of_ in manifest["added"].items() for c in mine if (sha(by[c][v]) if by[c].get(v) else None) != of_.get(c)]:
        return f"another added wording: {sorted(bad)[:5]}"
    tries = defaultdict(list)
    for r in rows:
        key = r["code"], r["arm"], r["variant"], r["repeat"]
        name, case = "/".join(map(str, key)), by.get(r["code"])
        if r.get("run_sha256") != seal_:
            return f"{name}: a row of another run"
        if r["code"] not in mine or r["arm"] not in manifest["arms"] or r["variant"] not in manifest["variants"] or r["repeat"] not in range(manifest["repeats"]):
            return f"{name}: the manifest does not ask for it"
        if (r["card_version"], r["as_of"]) != (case["card_version"], (case.get("basis") or {}).get("date")):
            return f"{name}: another version or date of the card"
        if r["status"] == "ok":
            want = {p: manifest["context_rows"].get(p, {}).get(r["code"]) for p in parts_of[r["arm"]]}
            if {p: g["sha256"] for p, g in (r.get("context") or {}).items()} != want or None in want.values():
                return f"{name}: another context"
        tries[key].append(r)
    for key, mine_ in tries.items():
        name = "/".join(map(str, key))
        if [r["attempt"] for r in mine_] != list(range(1, len(mine_) + 1)) or len(mine_) > attempts:
            return f"{name}: its attempts are not 1, 2, 3 in order"
        if any(r["status"] != "error" for r in mine_[:-1]):
            return f"{name}: asked again after an answer"
    return None


def stage_fault(manifest: dict, rows: list[dict], attempts: int) -> str | None:
    """The count needs a final answer to every request: read, not to be asked, or failed as often as it may be asked."""
    last = {(r["code"], r["arm"], r["variant"], r["repeat"]): r for r in rows}
    mine, tries = manifest["case_rows"], last.values()
    whole = len(mine) * len(manifest["arms"]) * len(manifest["variants"]) * manifest["repeats"]
    open_ = whole - len(tries) + sum(r["status"] == "error" and r["attempt"] < attempts for r in tries)
    return f"the stage is not complete: {open_} of {whole} requests have no final answer; start the run again" if open_ else None


def files_fault(bench: dict | None, cases: list[dict], **files: Path | None) -> str | None:
    """Why key, sets and numbers may not be used with these cards. The count needs all cards of the benchmark, also for a run on a part of them."""
    if not bench:
        return None
    if "key" not in bench["files"]:
        return f"{bench['id']} has no key: nothing about the forecast may be counted on it"
    if sha(text_of(cases)) != bench["files"]["cases"]:
        return f"the count needs the whole file of cards of {bench['id']}, in its order"
    bad = [n for n, p in files.items() if p and sha(Path(p).read_text(encoding="utf-8")) != bench["files"].get(n)]
    return f"not the frozen file of {bench['id']}: {', '.join(bad)}" if bad else None


def about(manifest: dict, cases: list[dict], key: list[dict], rows: list[dict]) -> dict:
    """What was counted, printed beside the numbers."""
    asked, pairs = {r["code"] for r in rows}, defaultdict(set)
    for k in key:
        pairs[k["pair"]].add(k["code"])
    return dict(benchmark=manifest["benchmark"] or "none: synthetic cards and the stand-in", cards_asked=len(asked), cards=len(cases), pairs_with_one_point_asked=sum(len(two & asked) == 1 for two in pairs.values()))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("make",))
    ap.add_argument("--id", required=True)
    ap.add_argument("--note")
    for f in FILES:
        ap.add_argument(f"--{f}", type=Path, required=f == "cases")
    a = ap.parse_args(argv)
    cases = [json.loads(x) for x in a.cases.read_text(encoding="utf-8").splitlines() if x.strip()]
    print(json.dumps({a.id: dict(**({"note": a.note} if a.note else {}), **make(cases, key=a.key, sets=a.sets, numbers=a.numbers))}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
