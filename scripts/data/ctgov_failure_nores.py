"""Second cohort of the failure base: registry trials WITHOUT posted results that resemble the first cohort (share an
intervention MeSH term and a condition MeSH term with one of its trials). Rule: specs/data/ctgov-failure-base-2026-12-16.yaml
(section no_results_cohort). Registry metadata only; no model calls.

A trial without posted results has no outcome: it is never a null, never a refutation. What it can tell: that it was
stopped and why (only when the registry states the reason), that it was withdrawn before enrolment, or that it was
completed and results are not posted.

    python -m scripts.data.ctgov_failure_nores --pairs pairs-studies.jsonl --first-cohort ctgov-failure-base-v4.jsonl \
        --as-of 2026-12-17 --out nores.jsonl --summary nores-summary.json
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
from pathlib import Path

from scripts.data.ctgov_failure_base import STOP_CLASSES, read_jsonl, stop_class

STATUSES = {"COMPLETED", "TERMINATED", "SUSPENDED", "WITHDRAWN"}


def stop_evidence(status: str, why: str | None) -> tuple[str, str | None]:
    """confirmed: the registry states a reason that matches a class; stated_unclassified: a reason is stated but matches
    no class; unknown: stopped without a stated reason; not_stopped: completed."""
    if status == "COMPLETED":
        return "not_stopped", None
    cls = stop_class(status, why)
    if cls == "not_stated":
        return "unknown", None
    if cls == "other":
        return "stated_unclassified", None
    return "confirmed", cls


def month(d: str | None) -> str | None:
    return d[:7] if d else None


def classify(st: dict, as_of: dt.date) -> dict:
    ps = st.get("protocolSection") or {}
    sm = ps.get("statusModule") or {}
    de = ps.get("designModule") or {}
    ei = de.get("enrollmentInfo") or {}
    status = sm.get("overallStatus")
    ev, cls = stop_evidence(status, sm.get("whyStopped"))
    pc = (sm.get("primaryCompletionDateStruct") or {})
    overdue = None
    if status in ("COMPLETED", "TERMINATED") and pc.get("date"):
        y, m = (int(x) for x in pc["date"][:7].split("-"))
        overdue = (as_of.year - y) * 12 + (as_of.month - m) > 12
    group = {"COMPLETED": "completed_no_results", "WITHDRAWN": "withdrawn_before_enrolment"}.get(status, "stopped_early")
    dv = st.get("derivedSection") or {}
    return {
        "nct_id": (ps.get("identificationModule") or {}).get("nctId"),
        "cohort": "no_posted_results",
        "outcome": "not_posted",          # never a null or a refutation
        "status": status, "status_group": group,
        "stop_evidence": ev, "stop_class": cls, "why_stopped": sm.get("whyStopped"),
        "actual_n": ei.get("count") if (ei.get("type") or "").upper() == "ACTUAL" else None,
        "enrollment_type": ei.get("type"),
        "first_post": month((sm.get("studyFirstPostDateStruct") or {}).get("date")),
        "primary_completion": month(pc.get("date")), "primary_completion_type": pc.get("type"),
        "stop_known_by": month((sm.get("lastUpdatePostDateStruct") or {}).get("date")) if ev != "not_stopped" else None,
        "results_overdue_12m": overdue,
        "phases": de.get("phases"), "allocation": (de.get("designInfo") or {}).get("allocation"),
        "sponsor_class": ((ps.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}).get("class"),
        "intervention_mesh": [m["term"] for m in (dv.get("interventionBrowseModule") or {}).get("meshes") or []],
        "condition_mesh": [m["term"] for m in (dv.get("conditionBrowseModule") or {}).get("meshes") or []],
        "condition_ancestors": [m["term"] for m in (dv.get("conditionBrowseModule") or {}).get("ancestors") or []],
    }


def prior_stop_check(first: list[dict], second: list[dict], min_prior: int = 2) -> dict:
    """For each first-cohort trial: second-cohort trials sharing an intervention-condition pair whose stop status was
    public (stop_known_by, or first_post for trials not stopped) before the first-cohort trial was first posted. Is the
    first-cohort trial stopped early more often when most of these earlier look-alikes were stopped with a confirmed
    reason? Unknown-reason stops are counted separately and never as confirmed."""
    idx = collections.defaultdict(list)
    for r in second:
        for i in r["intervention_mesh"]:
            for c in r["condition_mesh"]:
                idx[(i, c)].append(r)
    out = collections.Counter()
    for f in first:
        if not f.get("first_post"):
            continue
        seen = {}
        for i in f["intervention_mesh"]:
            for c in f["condition_mesh"]:
                for r in idx.get((i, c), []):
                    known = r["stop_known_by"] or r["first_post"]
                    if r["status_group"] != "withdrawn_before_enrolment" and known and known < f["first_post"]:
                        seen[r["nct_id"]] = r
        if len(seen) < min_prior:
            out["no_prior"] += 1
            continue
        confirmed = sum(r["stop_evidence"] == "confirmed" for r in seen.values()) / len(seen)
        g = "prior_often_stopped_confirmed" if confirmed >= 0.3 else "prior_rarely_stopped_confirmed"
        out[g + "|n"] += 1
        out[g + "|stopped"] += f["stop_class"] is not None
    res = {"no_prior": out["no_prior"]}
    for g in ("prior_often_stopped_confirmed", "prior_rarely_stopped_confirmed"):
        n = out[g + "|n"]
        res[g] = {"trials": n, "stopped": out[g + "|stopped"], "share_stopped": round(out[g + "|stopped"] / n, 3) if n else None}
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=Path, required=True)
    ap.add_argument("--first-cohort", type=Path, required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--summary", type=Path, required=True)
    a = ap.parse_args()
    as_of = dt.date.fromisoformat(a.as_of)
    first = read_jsonl(a.first_cohort)
    first_ids = {r["nct_id"] for r in first}
    rows, pairs_of, errors, excluded = {}, collections.defaultdict(set), 0, collections.Counter()
    for rec in read_jsonl(a.pairs):
        if rec.get("error"):
            errors += 1
            continue
        for st in rec["studies"]:
            r = classify(st, as_of)
            if not r["nct_id"]:
                continue
            if r["nct_id"] in first_ids:
                excluded["in_first_cohort"] += 1
                continue
            if st.get("hasResults") or r["status"] not in STATUSES:
                excluded["has_results_or_status"] += 1
                continue
            rows[r["nct_id"]] = r
            pairs_of[r["nct_id"]].add(tuple(rec["pair"]))
    with open(a.out, "w", encoding="utf-8") as f:
        for k, r in sorted(rows.items()):
            r["matched_pairs"] = sorted(map(list, pairs_of[k]))
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    R = list(rows.values())
    all_pairs = {tuple(p) for r in R for p in r["matched_pairs"]}
    c = lambda fn: dict(collections.Counter(fn(r) for r in R).most_common())
    summary = {
        "rule": "ctgov-failure-base no_results_cohort 2026-12-16", "as_of": a.as_of, "trials": len(R),
        "pair_queries_failed": errors, "excluded": dict(excluded),
        "status_group": c(lambda r: r["status_group"]), "stop_evidence": c(lambda r: r["stop_evidence"]),
        "confirmed_stop_class": dict(collections.Counter(r["stop_class"] for r in R if r["stop_evidence"] == "confirmed").most_common()),
        "completed_results_overdue_12m": c(lambda r: r["results_overdue_12m"] if r["status"] == "COMPLETED" else "n/a"),
        "sponsor_class": c(lambda r: r["sponsor_class"]),
        "first_cohort_trials_with_lookalikes": sum(1 for f in first if any(
            (i, cc) in all_pairs for i in f["intervention_mesh"] for cc in f["condition_mesh"])),
        "prior_stop_check": prior_stop_check(first, R),
        "stop_class_names": [n for n, _ in STOP_CLASSES],
    }
    a.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps({k: summary[k] for k in ("trials", "status_group", "stop_evidence")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
