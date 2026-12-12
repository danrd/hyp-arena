"""One ledger row per ClinicalTrials.gov trial for the registry benchmark: which estimates exist, how far each recovery
step got, and what to do next (specs/data/ctgov-ledger-2026-12-12.yaml).

    python -m scripts.data.ctgov_ledger build --src DIR --out ledger.jsonl.gz [--summary summary.json]

DIR holds the deliveries in the fixed layout of SOURCES below (the private repository keeps a manifest that maps each
path to its Drive file and a pull script that fills DIR). Free: no network, no model calls. The ledger only collects
statuses that the deliveries already carry; it accepts nothing into the benchmark by itself. Data stay private:
write the outputs to the private repository or its Drive folder, never here.
"""
from __future__ import annotations

import argparse
import collections
import csv
import gzip
import json
from pathlib import Path

# Relative paths inside --src. Folders hold cp-*.results.jsonl files, one subfolder per package.
SOURCES = {
    "roster": "roster/registry-all-draft.jsonl.gz",
    "group_derived": "group/derived-comparisons.csv",
    "group_additional": "group/additional-comparisons.csv",
    "group_queue": "group/queue.csv",
    "group_review": "group/registry-review-new-comparisons.csv",
    "outstanding_registry": "group/outstanding-registry-tables.csv",
    "outstanding_external": "group/outstanding-external-sources.csv",
    "recovery_index": "recovery/index-NCT.csv",
    "recovery_submission": "recovery/submission",
    "recovery_flags": "recovery/submission-recovered-flags.jsonl",
    "event_routing": "recovery/event-count-routing.csv",
    "event_corrected": "recovery/corrected-draft-comparisons.jsonl",
    "route05": "recovery/routing-05.csv",
    "script_draft": "recovery/script-draft.jsonl",
    "hydrogen_submission": "hydrogen/submission",
    "recheck_routing": "hydrogen/recheck-routing.csv",
    "recheck_index": "recheck/submission-index.csv",
    "recheck_submission": "recheck/submission",
    "recheck_clarification": "recheck/clarification",
    "recheck_negative": "recheck/negative",
    "first100_routing": "recheck/first100-final-routing.csv",
    "bulk_audit": "recheck/candidate-source-audit.csv",
    "alternatives": "recheck/recovered-alternatives.jsonl",
    "eligibility": "eligibility/candidate-decisions.csv",
    "misses_routing": "eligibility/possible-misses-routing.csv",
    "missed_submission": "missed/submission",
    "missed_decisions": "missed/candidate-decisions.csv",
}

# Stages, furthest first. A trial takes the first stage whose condition holds (see stage_of).
STAGES = ["released", "blocked", "candidate", "verified_draft", "draft", "recovery_open", "external_queue", "no_estimate"]
NEXT = {
    "released": "none",
    "blocked": "none: critical error confirmed; re-entry only with a new source",
    "candidate": "plan_gate, then the hold named in the candidate decision",
    "verified_draft": "plan_gate, then semantic group check",
    "draft": "plan_gate, then arithmetic and semantic group check",
    "recovery_open": "plan_gate first; recovery work only for trials that pass it",
    "external_queue": "plan_gate first; source search only for trials that pass it",
    "no_estimate": "none planned",
}


def _csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _jsonl(path: Path) -> list[dict]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _results(folder: Path) -> list[tuple[str, dict]]:
    """(package, row) for every cp-*.results.jsonl under folder (package = subfolder name, or '' at the top)."""
    out = []
    for p in sorted(folder.rglob("cp-*.results.jsonl")):
        pkg = p.parent.name if p.parent != folder else ""
        out += [(pkg, r) for r in _jsonl(p)]
    return out


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


QUOTE_ONLY = {"no_verbatim_result_quote_in_snapshot"}


def audit_verdict(flag: dict) -> str:
    """The rule of the submission audit (audit_returned.py, 2026-12-11): numbers reproduced when no issue other than the
    missing verbatim quote; verified when, in addition, no method or scope flag was raised."""
    if set(flag.get("issues", [])) - QUOTE_ONLY:
        return "failed_numbers"
    return "method_review" if flag.get("review") else "verified"


def _est(pool: str, metric, value, lower, upper, outcome=None, timeframe=None, **extra) -> dict:
    e = {"pool": pool, "metric": metric, "value": _num(value), "lower": _num(lower), "upper": _num(upper),
         "outcome": outcome, "timeframe": timeframe}
    e.update({k: v for k, v in extra.items() if v not in (None, "", [])})
    return e


class Ledger:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    def row(self, nct: str) -> dict:
        r = self.rows.get(nct)
        if r is None:
            r = self.rows[nct] = {"nct_id": nct, "registry": {}, "estimates": [], "recovery": {}, "queues": {}}
        return r

    def rec(self, nct: str, **kv):
        self.row(nct)["recovery"].update({k: v for k, v in kv.items() if v not in (None, "")})


def load(src: Path) -> Ledger:
    L = Ledger()
    P = {k: src / v for k, v in SOURCES.items()}

    # Roster: every trial with a registry result, its dates and the registry analyses that passed the basic check.
    for r in _jsonl(P["roster"]):
        row = L.row(r["nct_id"])
        row["title"] = r.get("title")
        row["registry"] = {
            "registration_first_post": r.get("registration_first_post"),
            "results_first_post": r.get("registry_result_first_post"),
            "triage": r.get("status"),
            "release_point": r.get("existing_release_point"),
            "first_disclosure_verified": r.get("first_disclosure_verified"),
        }
        if r.get("status") == "mechanical_pass":
            for p in r.get("primary_results", []):
                for a in p.get("analyses", []):
                    if a.get("fit_for_numeric_screen"):
                        rep = a.get("reported", {})
                        row["estimates"].append(_est("registry_analysis", rep.get("paramType"), a.get("estimate"),
                                                     a.get("interval_lower"), a.get("interval_upper"),
                                                     p.get("title"), p.get("timeframe"), locator=a.get("locator")))

    # Comparisons computed from registry group tables (three passes).
    for key, pool in (("group_derived", "group_table"), ("group_additional", "group_table_refined")):
        for r in _csv(P[key]):
            L.row(r["nct_id"])["estimates"].append(_est(pool, r["metric"], r["value"], r["ci_lower"], r["ci_upper"],
                                                        r["primary_outcome"], r["timeframe"], locator=r.get("source_locator")))
    for r in _csv(P["group_review"]):
        L.row(r["nct_id"])["estimates"].append(_est("group_arm_mapping", r["metric"], r["value"], r["ci_lower"],
                                                    r["ci_upper"], r["outcome"], r["horizon"], locator=r.get("outcome_locator")))
    for r in _csv(P["group_queue"]):
        L.row(r["nct_id"])["queues"]["group_table"] = r["status"]
    for key, name in (("outstanding_registry", "registry_tables"), ("outstanding_external", "external_sources")):
        for r in _csv(P[key]):
            L.row(r["nct_id"])["queues"][name] = r.get("next_action") or r["status"]

    # Recovery of the 32,926 unresolved trials: six queues, script submission and its audits.
    for r in _csv(P["recovery_index"]):
        L.rec(r["nct_id"], queue=r["queue"], job=r["job"], triage_reason=r.get("triage_reason"))
    retained = {}
    for r in _csv(P["route05"]):
        L.rec(r["nct_id"], route05=r["status"], hydrogen_queue=r.get("queue"))
        retained[r["nct_id"]] = r["status"]
    for _, r in _results(P["recovery_submission"]):
        L.rec(r["nct_id"], script_state=r["state"])
        if retained.get(r["nct_id"]) == "retained_verified_draft":
            c, n = r.get("comparison") or {}, r.get("numeric_inputs") or {}
            L.row(r["nct_id"])["estimates"].append(_est("recovery_verified", n.get("metric"), n.get("estimate"),
                                                        n.get("ci_lower"), n.get("ci_upper"), c.get("outcome"),
                                                        c.get("time_frame"), outcome_index=c.get("outcome_index")))
    for r in _jsonl(P["recovery_flags"]):
        L.rec(r["nct_id"], audit=audit_verdict(r))
    for r in _csv(P["event_routing"]):
        L.rec(r["nct_id"], event_count_repair=r["status"])
    for r in _jsonl(P["event_corrected"]):
        e = r.get("estimate", {})
        L.row(r["nct_id"])["estimates"].append(_est("recovery_event_corrected", e.get("metric"), e.get("value"),
                                                    e.get("lower"), e.get("upper"), r.get("outcome"), r.get("time_frame")))
    for r in _jsonl(P["script_draft"]):
        for d in r.get("drafts", []):
            e = d.get("estimate", {})
            L.row(r["nct_id"])["estimates"].append(_est("recovery_script", e.get("metric"), e.get("value"), e.get("lower"),
                                                        e.get("upper"), d.get("outcome"), d.get("time_frame")))
    for nct, status in retained.items():
        if status == "retained_verified_draft":
            L.row(nct)["recovery"]["verified_draft"] = True

    # Hydrogen deliveries: the first pass, the recheck and its control hundred, the possible misses.
    for pkg, r in _results(P["hydrogen_submission"]):
        L.rec(r["nct_id"], hydrogen_state=r["state"], hydrogen_package=pkg)
    for r in _csv(P["recheck_routing"]):
        L.rec(r["nct_id"], recheck_route=r["route"])
    for r in _csv(P["recheck_index"]):
        L.rec(r["nct_id"], recheck_package=r["package"])
    for pkg, r in _results(P["recheck_submission"]):
        L.rec(r["nct_id"], recheck_status=r["status"])
    for _, r in _results(P["recheck_negative"]):   # later deliveries on the control hundred replace the first answer
        L.rec(r["nct_id"], recheck_status=r["status"], recheck_redone="negative_audit")
    for _, r in _results(P["recheck_clarification"]):
        L.rec(r["nct_id"], recheck_status=r["status"], recheck_redone="clarification")
    for r in _csv(P["first100_routing"]):
        L.rec(r["nct_id"], first100_screen=r["screen_decision"])
    for r in _csv(P["bulk_audit"]):
        L.rec(r["nct_id"], bulk_audit=r["disposition"])
        if r["disposition"] != "blocked_critical":
            L.row(r["nct_id"])["estimates"].append(_est("recheck_verified", r["metric"], r["submitted_estimate"], None, None,
                                                        hold=r["disposition"]))
    for r in _jsonl(P["alternatives"]):
        L.rec(r["nct_id"], alternative=r.get("status"))
    for r in _csv(P["misses_routing"]):
        L.rec(r["nct_id"], miss_routing=r["routing"])
    for pkg, r in _results(P["missed_submission"]):
        L.rec(r["nct_id"], miss_status=r["status"], miss_package=pkg)
        c = r.get("comparison") or {}
        if r["status"] == "verified":
            u = c.get("uncertainty") or {}
            L.row(r["nct_id"])["estimates"].append(_est("missed_verified", c.get("metric"), c.get("estimate"), u.get("low"),
                                                        u.get("high"), primary_index=c.get("primary_index")))
    for r in _csv(P["missed_decisions"]):
        L.rec(r["nct_id"], miss_disposition=r["disposition"])
    elig = collections.defaultdict(list)
    for r in _csv(P["eligibility"]):
        elig[r["nct_id"]].append(r["decision"])
        for e in L.row(r["nct_id"])["estimates"]:
            if e["pool"] == "recheck_verified":
                e["hold"] = r["decision"]
                e.setdefault("outcome", None)
                e["outcome"] = e["outcome"] or r.get("target_outcome") or None
                e["timeframe"] = e.get("timeframe") or r.get("planned_time") or None
        if r["origin"] == "recovered_alternative":
            L.row(r["nct_id"])["estimates"].append(_est("recheck_alternative", None, None, None, None, r["target_outcome"],
                                                        r["planned_time"], hold=r["decision"]))
    for nct, ds in elig.items():
        L.rec(nct, eligibility=sorted(set(ds)))
    for r in L.rows.values():
        r["stage"] = stage_of(r)
        r["next_action"] = NEXT[r["stage"]]
    return L


CANDIDATE_POOLS = {"recheck_verified", "recheck_alternative", "missed_verified"}
VERIFIED_POOLS = {"registry_analysis", "recovery_verified", "recovery_event_corrected", "recovery_script"}
DRAFT_POOLS = {"group_table", "group_table_refined", "group_arm_mapping"}


def stage_of(r: dict) -> str:
    rec, pools = r.get("recovery", {}), {e["pool"] for e in r.get("estimates", [])}
    if (r.get("registry") or {}).get("release_point"):
        return "released"
    if rec.get("bulk_audit") == "blocked_critical" and not (pools - {"recheck_verified"}):
        return "blocked"
    if pools & CANDIDATE_POOLS:
        return "candidate"
    if pools & VERIFIED_POOLS or rec.get("verified_draft"):
        return "verified_draft"
    if pools & DRAFT_POOLS:
        return "draft"
    if rec:
        return "recovery_open"
    if (r.get("queues") or {}).get("external_sources"):
        return "external_queue"
    return "no_estimate"


def summarize(L: Ledger) -> dict:
    rows = list(L.rows.values())
    by = lambda f: dict(collections.Counter(f(r) for r in rows if f(r) is not None).most_common())
    pools = collections.Counter()
    pool_trials = collections.Counter()
    for r in rows:
        ps = {e["pool"] for e in r["estimates"]}
        pools.update(e["pool"] for e in r["estimates"])
        pool_trials.update(ps)
    rec = [r for r in rows if r["recovery"]]
    rb = lambda k: dict(collections.Counter(r["recovery"].get(k) for r in rec if r["recovery"].get(k)).most_common())
    return {
        "trials": len(rows),
        "stages": {s: sum(r["stage"] == s for r in rows) for s in STAGES},
        "estimate_trials": sum(bool(r["estimates"]) for r in rows),
        "estimates_by_pool": dict(pools.most_common()),
        "trials_by_pool": dict(pool_trials.most_common()),
        "triage": by(lambda r: r["registry"].get("triage")),
        "recovery": {"trials": len(rec), **{k: rb(k) for k in (
            "queue", "script_state", "audit", "event_count_repair", "route05", "hydrogen_state", "recheck_route",
            "recheck_package", "recheck_status", "bulk_audit", "miss_routing", "miss_status", "miss_disposition")}},
        "eligibility": dict(collections.Counter(d for r in rec for d in r["recovery"].get("eligibility", [])).most_common()),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--src", required=True, type=Path)
    b.add_argument("--out", required=True, type=Path)
    b.add_argument("--summary", type=Path)
    a = ap.parse_args(argv)
    L = load(a.src)
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        for nct in sorted(L.rows):
            f.write(json.dumps(L.rows[nct], ensure_ascii=False, sort_keys=True) + "\n")
    s = summarize(L)
    if a.summary:
        a.summary.write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"trials": s["trials"], "stages": s["stages"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
