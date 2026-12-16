"""Inputs of the model stage for CT.gov trials the deterministic funnel could not decide (no model is called here).

    python -m scripts.data.ctgov_model_queue --decisions decisions.jsonl.gz --meta meta.jsonl.gz [--meta ...] \
        --results results.jsonl --out queue.jsonl.gz --summary queue-summary.json

One item per trial and question, with everything the question needs from the HISTORICAL version (dated before
disclosure) and, for groups, the estimate's groups from the results. Kinds:
  outcome_match   the funnel stopped at `version` (paraphrase / unclear / discrepancy): is the target outcome, at its
                  time point, one of the outcomes this version planned (primary or secondary)?
  group_mapping   stopped at `metadata` with a semantic reason: which planned arm is each compared group?
  acceptance      passed every deterministic check: the final acceptance read (strong model or person), listed so the
                  whole remainder is in one file.
Each item carries the fixed question, the JSON schema of the answer and the evidence paths, so any model or person can
answer it and the answer can be merged back by (nct_id, kind).
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import re
from pathlib import Path

from scripts.data.ctgov_record_meta import read_jsonl

QUESTIONS = {
    "outcome_match": (
        "The TARGET is an outcome for which a result was later reported. PLANNED lists the outcomes of the trial's "
        "registry record as archived on version_date, before the result was disclosed. Is the TARGET the same outcome "
        "as one PLANNED outcome (same quantity, possibly reworded), and is its time point one the plan names? Answer "
        "only from these texts.",
        {"type": "object", "required": ["same_outcome", "same_time_point", "planned_index"],
         "properties": {"same_outcome": {"enum": ["yes", "no", "unclear"]},
                        "same_time_point": {"enum": ["yes", "no", "unclear"]},
                        "planned_index": {"type": ["integer", "null"]}, "note": {"type": "string"}}}),
    "group_mapping": (
        "GROUPS are the groups a reported estimate compares (from the results). ARMS are the arms of the trial's registry "
        "record as archived on version_date, before disclosure. Map each group to the arm it is, or null if none; "
        "answer only from these texts.",
        {"type": "object", "required": ["mapping"],
         "properties": {"mapping": {"type": "array", "items": {"type": "object", "required": ["group", "arm"],
                                                              "properties": {"group": {"type": "string"},
                                                                             "arm": {"type": ["string", "null"]}}}},
                        "population_consistent": {"enum": ["yes", "no", "unclear"]}, "note": {"type": "string"}}}),
}


def planned(meta: dict | None, ev: dict) -> tuple[list[dict], str]:
    if meta and not meta.get("parse_error"):
        out = [{"i": i, "as": "primary", **o} for i, o in enumerate(meta.get("primary_outcomes") or [])]
        out += [{"i": len(out) + i, "as": "secondary", **o} for i, o in enumerate(meta.get("secondary_outcomes") or [])]
        if out:
            return out, f"{meta.get('kind')} version metadata"
    return ([{"i": 0, "as": "primary", "measure": ev.get("planned_measure"), "timeFrame": ev.get("planned_timeframe")}],
            "best-matching planned primary outcome only (full version text pending)")


def build(decisions, meta_rows, results_rows):
    META = {}
    for r in meta_rows:
        META[(r["nct_id"], r["timestamp"])] = r
        if r.get("final_timestamp"):
            META[(r["nct_id"], r["final_timestamp"])] = r
    RES = {r["nct_id"]: r for r in results_rows if not r.get("error")}
    for d in decisions:
        steps = {s["step"]: s for s in d["steps"]}
        snap = (steps.get("snapshot") or {}).get("evidence") or {}
        src = snap.get("version_source") or ""
        m = re.search(r"/web/(\d{14})", src)
        meta = META.get((d["nct_id"], m.group(1))) if m else None
        base = {"nct_id": d["nct_id"], "ledger_stage": d["ledger_stage"], "batch": d.get("batch"),
                "version_date": snap.get("version_date"), "version_source": src, "version_kind": snap.get("version_kind"),
                "funnel_reason": d.get("reason"), "rule_version": d.get("rule_version")}
        if d.get("stop_step") == "version" and d.get("decision") == "queue":
            ev = steps["version"].get("evidence") or {}
            pl, how = planned(meta, ev)
            q, schema = QUESTIONS["outcome_match"]
            yield {**base, "kind": "outcome_match", "question": q, "answer_schema": schema,
                   "target": {"outcome": ev.get("target_outcome"), "timeframe": ev.get("target_timeframe")},
                   "planned": pl, "planned_source": how,
                   "complete": how.endswith("metadata")}
        elif d.get("stop_step") == "metadata" and str(d.get("reason", "")).startswith("semantic:"):
            ev = steps["metadata"].get("evidence") or {}
            res = RES.get(d["nct_id"]) or {}
            titles = set(ev.get("estimate_groups") or [])
            groups = [g for om in res.get("outcome_measures") or [] for g in om.get("groups") or [] if g["title"] in titles]
            seen, gl = set(), []
            for g in groups:
                if g["title"] not in seen:
                    seen.add(g["title"]); gl.append({"title": g["title"], "description": g.get("description")})
            q, schema = QUESTIONS["group_mapping"]
            yield {**base, "kind": "group_mapping", "question": q, "answer_schema": schema, "groups": gl,
                   "arms": (meta or {}).get("arms") or [], "interventions": (meta or {}).get("interventions") or [],
                   "eligibility": ((meta or {}).get("eligibility") or {}), "design": (meta or {}).get("design"),
                   "complete": bool(meta and gl)}
        elif d.get("decision") == "ready_for_model_acceptance":
            yield {**base, "kind": "acceptance", "evidence": {k: (v.get("evidence") if isinstance(v, dict) else None)
                                                             for k, v in steps.items()},
                   "complete": True}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--decisions", required=True)
    ap.add_argument("--meta", action="append", default=[])
    ap.add_argument("--results")
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary", required=True)
    a = ap.parse_args(argv)
    meta = [r for p in a.meta for r in read_jsonl(p)]
    res = read_jsonl(a.results) if a.results else []
    n = collections.Counter()
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        for it in build(read_jsonl(a.decisions), meta, res):
            n[(it["kind"], it["complete"])] += 1
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    s = {f"{k}|complete={c}": v for (k, c), v in sorted(n.items())}
    Path(a.summary).write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(s))


if __name__ == "__main__":
    main()
