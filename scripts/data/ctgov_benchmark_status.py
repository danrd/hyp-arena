"""One status per CT.gov trial for the retrospective registry benchmark: ready, prospective or irrevocable.

    python -m scripts.data.ctgov_benchmark_status --decisions funnel.jsonl.gz --gate gate.jsonl.gz \
        --ledger ledger.jsonl.gz [--group-estimates est.jsonl.gz] [--plan-window window.json] --out status.jsonl.gz

The funnel (ctgov_funnel) says where each trial stopped; this file says whether the stop can still be lifted for a
retrospective benchmark point. Rules (fixed, no probabilities):
  ready        all deterministic checks passed (ready_for_model_acceptance); plan_before_completion (strict mode)
               says whether a passing plan version is dated on or before the actual primary completion.
  irrevocable  the registry route cannot give a point, whatever is checked later:
     out_of_pool                     already released as a point, or a critical error confirmed;
     date_gate_g1 / date_gate_g2     the record was first posted on/after disclosure (G1) or after primary completion
                                     (G2): no prospective plan in the registry;
     no_plan_copy_found              no copy of the record before disclosure in the sources searched: the web archive
                                     index (nearest copy before disclosure) and the AACT snapshots (monthly since
                                     2017; none between first posting and disclosure, or disclosure before 2017);
                                     the registry's own record history was not reachable and is named as unchecked;
     plan_without_primary_outcomes   the record before disclosure (AACT snapshot) lists no primary outcome;
     outcome_changed                 the plan version before disclosure states another outcome, time point, measure
                                     kind, direction or comparison than the reported one (real_mismatch of the
                                     funnel, except "other outcomes named", which still needs a meaning check);
     plan_without_time_frame         the planned outcome gives no time frame (strict mode: the time point is part of
                                     the hypothesis);
                                     For trials without an estimate the posted primary outcomes are checked against
                                     the AACT plan version (--plan-versions) the same way;
     single_group                    every posted primary outcome has one group: no between-group comparison;
     no_group_data                   the registry posts no group values for the primary outcomes;
     plan_single_arm                 the plan version names one arm while the estimate compares two groups.
  prospective  everything else, with the next action (archive search, a meaning check, a comparator choice, group
               mapping, a hold) - it may still become ready or irrevocable. A trial that passed every check but whose CI
               bound nearest to zero lies within BORDERLINE (2%) of the CI width from zero is held here too
               (borderline_significance): the benchmark keeps only points with an unambiguous outcome.
Strict mode (run the version match and the funnel with --strict-completion, and give the strict --plan-window): the
plan is a version dated on or before the actual primary completion; a trial whose versions all fall between completion
and disclosure stops at the snapshot step and is prospective (archive_search_before_completion). With
--archive-search (web archive index looked up for a copy on/before the actual primary completion): none found ->
irrevocable no_plan_copy_found; a copy found and downloaded that still gives no plan version with primary outcomes ->
prospective archived_copy_unparsed (an earlier copy or a manual read may still give it).
Irrevocable trials are kept as calibration and test data (use = "calibration_and_tests"): an outcome change is a
labelled example of a switched outcome, a single-group trial of a design without comparison, and so on.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import math
import re
from pathlib import Path

AACT_FIRST = "2017-01-05"
EQ = ("recovery_open", "external_queue", "no_estimate")
CHANGE_NOT_FINAL = ("discrepancy_other_outcomes_named",)


def read_jsonl(path):
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def group_summary(rows: list[dict]) -> str:
    """single_group / no_group_data / computable / crossover / needs_choice over the trial's primary outcomes."""
    st = [r["status"] for r in rows]
    if not st:
        return "no_primary_posted"
    if any(s == "computed" for s in st):
        return "computable"
    if all(s in ("groups_1", "groups_0") for s in st):
        return "single_group" if any(s == "groups_1" for s in st) else "no_group_data"
    if all(s in ("groups_1", "groups_0", "group_without_value") for s in st):
        return "no_group_data" if not any(s == "groups_1" for s in st) else "single_group"
    if all(s in ("groups_1", "groups_0", "group_without_value", "crossover_design") for s in st):
        return "crossover"
    return "needs_choice"


def plan_check(rows: list[dict]) -> tuple[str, str] | None:
    """(category, sub-reason) of the best-graded posted primary outcome against the AACT plan version before
    disclosure (ctgov_version_match rows with the posted primary outcomes as targets), as the funnel grades step 7."""
    from scripts.data.ctgov_funnel import PASS_GRADES, version_category, version_subreason
    from scripts.data.ctgov_version_match import GRADES
    graded = [r for r in rows if r.get("grade") in GRADES]
    if not graded:
        return None
    best = min(graded, key=lambda r: GRADES.index(r["grade"]))
    if best["grade"] in PASS_GRADES:
        return "named", best["grade"]
    sub = version_subreason(best, [{"measure": r.get("target_outcome")} for r in graded])
    return version_category(sub), sub


def before_completion(rows: list[dict], g: dict | None) -> bool | None:
    """Strict mode: does a plan version dated on or before the actual primary completion pass for a target? None when
    the completion date is not an actual one. A version between completion and disclosure was written when the data
    existed; the funnel accepts it, the strict benchmark does not."""
    from scripts.data.ctgov_funnel import PASS_GRADES
    pc = (g or {}).get("primary_completion")
    if not pc or (g or {}).get("primary_completion_type") != "ACTUAL":
        return None
    return any(v.get("grade") in PASS_GRADES and (v.get("date") or "")[:10] <= pc
               for r in rows for v in r.get("grades_by_version") or [])


BORDERLINE = 0.02   # Daniil 2026-12-20: only points whose outcome is unambiguous; borderline ones go to the reserve
NI_TYPES = {"NON_INFERIORITY", "EQUIVALENCE", "NON_INFERIORITY_OR_EQUIVALENCE", "NON_INFERIORITY_OR_EQUIVALENCE_LEGACY"}
DIFF_NAME = re.compile(r"differ|contrast|\blsmd\b", re.I)


def accepted_estimate(d: dict) -> dict:
    return next((s.get("evidence") or {} for s in d.get("steps") or [] if s.get("step") == "estimate_data"), {})


def borderline(d: dict) -> float | None:
    """Distance of the CI bound nearest to the no-effect value (1 on the log scale for ratios, 0 otherwise) from it,
    as a fraction of the CI width, when below BORDERLINE; 0.0 for a ratio with a bound <= 0 (no log scale, the
    interval itself is malformed); None otherwise or without an interval."""
    from scripts.data.ctgov_effect_label import family
    ev = accepted_estimate(d)
    lo, hi = ev.get("lower"), ev.get("upper")
    if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)) or hi <= lo:
        return None
    if family(ev.get("metric") or "", None) == "ratio":
        if lo <= 0:
            return 0.0
        lo, hi = math.log(lo), math.log(hi)
    f = min(abs(lo), abs(hi)) / (hi - lo)
    return f if f < BORDERLINE else None


def unknown_metric(d: dict) -> str | None:
    """The metric name when its family (and so its no-effect value) is not known and the name does not say it is a
    difference; None otherwise."""
    from scripts.data.ctgov_effect_label import family
    ev = accepted_estimate(d)
    if not ev:
        return None
    m = ev.get("metric") or ""
    if family(m, None) is not None or DIFF_NAME.search(m):
        return None
    return m or "missing"


def status_of(d: dict, g: dict, L: dict, grp: list[dict] | None, window: dict | None,
              plan: tuple[str, str] | None = None, strict: bool | None = None,
              searched: bool | None = None, exhausted: bool = False, analysis_types: list[str] | None = None) -> dict:
    """searched (strict mode): web archive index lookup for a copy on/before the actual primary completion —
    True found, False looked up and none found, None not looked up. exhausted: every web archive copy before the
    cutoff was downloaded and none gave a plan version with primary outcomes (no other path to the plan).
    analysis_types: non-inferiority types of the registry analysis the accepted estimate matches (ready points)."""
    stop, reason, dec = d.get("stop_step"), d.get("reason") or "", d.get("decision")
    gate = (g or {}).get("gate") or ""
    disc = (g or {}).get("disclosure") or ""
    last = (d.get("steps") or [{}])[-1]
    ev = last.get("evidence") or {}

    def irr(cls, **kw):
        return {"status": "irrevocable", "class": cls, "use": "calibration_and_tests", **kw}

    def pro(nxt, **kw):
        return {"status": "prospective", "next": nxt, **kw}

    if dec == "ready_for_model_acceptance":
        if analysis_types is not None and NI_TYPES.intersection(analysis_types):
            return pro("non_inferiority_analysis", detail="the accepted estimate is a registry analysis of type "
                       + "/".join(sorted(analysis_types)) + ": 'no difference' and 'not worse' are different answers",
                       plan_before_completion=strict)
        metric = unknown_metric(d)
        if metric is not None:
            return pro("metric_family_unknown", detail=f"metric '{metric}': its no-effect value is not known",
                       plan_before_completion=strict)
        near = borderline(d)
        if near is not None:
            return pro("borderline_significance", detail=f"CI bound nearest to zero is {near:.4f} of the CI width "
                       f"from zero (< {BORDERLINE}); the class may depend on rounding or the recomputation",
                       plan_before_completion=strict)
        return {"status": "ready", "class": "ready_for_model_acceptance", "use": "benchmark_candidate",
                "plan_before_completion": strict}
    if stop == "ledger_state":
        return irr("out_of_pool", detail=reason)
    if gate.startswith("G1"):
        return irr("date_gate_g1", detail=gate)
    if gate.startswith("G2"):
        return irr("date_gate_g2", detail=gate)
    if stop == "estimate":       # no estimate: what the posted group tables allow
        gs = group_summary(grp or [])
        if gs in ("single_group", "no_group_data"):
            return irr(gs, detail=reason)
        if window and window.get("why") == "no_primary_outcomes":
            return irr("plan_without_primary_outcomes", detail="the AACT plan version lists no primary outcome")
        if plan and plan[0] == "real_mismatch" and plan[1] not in CHANGE_NOT_FINAL:
            return irr("outcome_changed", detail=f"posted primary outcomes vs AACT plan: {plan[1]}")
        if plan and plan[0] == "data_gap" and "time" in plan[1]:
            return irr("plan_without_time_frame", detail=f"posted primary outcomes vs AACT plan: {plan[1]}")
        if window is not None and not window.get("usable") and searched is False:
            return irr("no_plan_copy_found", detail="web archive index: no copy on/before primary completion; AACT: "
                       + (window.get("why") or "no snapshot in the plan window"), unchecked=["registry_history"])
        if window is not None and not window.get("usable") and searched and plan is None and exhausted:
            return irr("no_parsable_plan_copy", detail="every web archive copy before completion was downloaded; "
                       "none gave a plan version with primary outcomes", group_table=gs)
        if window is not None and not window.get("usable") and searched and plan is None:
            return pro("archived_copy_unparsed", detail="a web archive copy before completion was downloaded but "
                       "gave no plan version with primary outcomes", group_table=gs)
        if window is not None and not window.get("usable") and not searched:     # plan gate first
            return pro("archive_search", detail=f"{reason}; AACT: {window.get('why') or 'no snapshot in the plan window'}"
                       + ("" if disc >= AACT_FIRST else " (disclosure before 2017)"), group_table=gs)
        if gs == "needs_choice" and any(r["status"] == "param_type_geometric_mean" for r in grp or []):
            return pro("geometric_mean_ratio", detail=f"{reason}; a primary outcome posts geometric means: a ratio of "
                       "geometric means could be recomputed on the log scale (decision pending)", plan_check=plan)
        if gs == "needs_choice":     # 3+ groups, several rows, a measure that does not convert: no single answer
            return irr("no_unambiguous_comparison", detail=f"{reason}; posted group tables give no single comparison "
                       "without choosing groups, rows or a model", group_statuses=sorted({r["status"] for r in grp or []}))
        if gs == "crossover":
            return irr("crossover_no_paired_estimate", detail=f"{reason}; crossover: the posted group table gives no "
                       "paired estimate and the registry has no analysis")
        return pro("estimate_recovery", detail=f"{reason};{gs}", plan_check=plan)
    if stop == "target":
        return pro("target_outcome", detail=reason)
    if stop == "archive_copy" and reason != "no_copy_before_disclosure_in_index":
        return pro("archive_search", detail=reason)
    if stop == "archive_copy" and window and window.get("why") == "no_primary_outcomes":
        return irr("plan_without_primary_outcomes", detail="AACT snapshot before disclosure: " + (window.get("why") or ""))
    if stop == "archive_copy":
        return irr("no_plan_copy_found", detail="web archive index: no copy before disclosure; AACT: "
                   + ("disclosure before 2017" if disc < AACT_FIRST else (window or {}).get("why") or "no snapshot between first posting and disclosure"),
                   unchecked=["registry_history"])
    if stop == "snapshot":
        if ev.get("detail") == "no snapshot before primary completion" and searched is False:
            return irr("no_plan_copy_found", detail="web archive index: no copy on/before primary completion; "
                       "plan versions exist only after it", unchecked=["registry_history"])
        if searched and exhausted:
            return irr("no_parsable_plan_copy", detail="every web archive copy before completion was downloaded; "
                       "none gave a plan version with primary outcomes")
        if ev.get("detail") == "no snapshot before primary completion" and searched:
            return pro("archived_copy_unparsed", detail="a web archive copy before completion was downloaded but "
                       "gave no plan version with primary outcomes")
        if ev.get("detail") == "no snapshot before primary completion":     # strict mode
            return pro("archive_search_before_completion", detail="plan versions exist only between primary completion "
                       "and disclosure; search the web archive index for a copy before completion")
        if exhausted:
            return irr("no_parsable_plan_copy", detail="every web archive copy before completion was downloaded; "
                       "none gave a plan version with primary outcomes")
        return pro("download_archived_copy", detail=reason)
    if stop == "version":
        cat = ev.get("category") or ""
        if cat == "real_mismatch" and reason not in CHANGE_NOT_FINAL:
            return irr("outcome_changed", detail=reason, version_date=ev.get("version_date"))
        if cat == "data_gap":
            if "time_frame_missing" in reason or "time_missing_in_plan" in reason:
                return irr("plan_without_time_frame", detail=reason)
            return pro("plan_version_with_outcomes", detail=reason)
        return pro("meaning_check", detail=reason)
    if stop == "estimate_data":
        return pro("estimate_hold" if reason == "hold" else "estimate_interval", detail=reason)
    if stop == "metadata":
        if reason == "semantic:plan_has_fewer_than_two_arms" and len(ev.get("plan_arms") or []) == 1:
            return irr("plan_single_arm", detail=reason)
        return pro("group_mapping" if "groups" in reason else "plan_metadata", detail=reason)
    return pro("review", detail=f"{stop}:{reason}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--decisions", required=True)
    ap.add_argument("--gate", required=True)
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--group-estimates", help="ctgov_group_estimate output for the trials without an estimate")
    ap.add_argument("--plan-window", help="{nct: {aact, usable, why}}: an AACT plan version within the cutoff (first posting .. "
                    "disclosure, strict: .. actual primary completion) and whether it is usable")
    ap.add_argument("--plan-versions", action="append", default=[],
                    help="ctgov_version_match rows with the posted primary outcomes as targets (trials without estimate)")
    ap.add_argument("--versions", action="append", default=[],
                    help="ctgov_version_match rows of the funnel batches (strict flag: a passing version before completion)")
    ap.add_argument("--archive-search", action="append", default=[],
                    help="ctgov_kaggle_wayback captures (strict: --before completion): looked-up trials and whether a "
                         "copy on/before primary completion exists")
    ap.add_argument("--archive-exhausted", action="append", default=[],
                    help="NCT list: every web archive copy before the cutoff tried, none gave a plan (ctgov_kaggle_cdx)")
    ap.add_argument("--analysis-types", help="ctgov_selected_analysis output: types of the registry analysis used")
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary")
    a = ap.parse_args(argv)
    G = {r["nct_id"]: r for r in read_jsonl(a.gate)}
    L = {r["nct_id"]: r for r in read_jsonl(a.ledger)}
    grp = collections.defaultdict(list)
    if a.group_estimates:
        for r in read_jsonl(a.group_estimates):
            grp[r["nct_id"]].append(r)
    win = json.loads(Path(a.plan_window).read_text()) if a.plan_window else None
    pv = collections.defaultdict(list)
    for p in a.plan_versions:
        for r in read_jsonl(p):
            pv[r["nct_id"]].append(r)
    bv = collections.defaultdict(list)
    for p in a.versions:
        for r in read_jsonl(p):
            if r.get("grades_by_version"):
                bv[r["nct_id"]].append(r)
    found = {}
    for p in a.archive_search:
        for r in read_jsonl(p):
            found[r["nct_id"]] = bool(r.get("capture_before_disclosure"))
    exhausted = set()
    for p in a.archive_exhausted:
        exhausted |= set(Path(p).read_text().split())
    atypes = {r["nct_id"]: r["types"] for r in read_jsonl(a.analysis_types)} if a.analysis_types else {}
    C = collections.Counter()
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        for d in read_jsonl(a.decisions):
            n = d["nct_id"]
            s = status_of(d, G.get(n), L.get(n) or {}, grp.get(n) if a.group_estimates else None,
                          (win.get(n) or {"aact": False}) if win is not None else None, plan_check(pv.get(n) or []),
                          before_completion(bv.get(n) or [], G.get(n)) if a.versions else None, found.get(n),
                          n in exhausted, atypes.get(n))
            rec = {"nct_id": n, "ledger_stage": d.get("ledger_stage"), "stop_step": d.get("stop_step"),
                   "funnel_reason": d.get("reason"), **s}
            C[(s["status"], s.get("class") or s.get("next"))] += 1
            if s["status"] == "ready":
                C[("ready_plan_before_completion", str(s.get("plan_before_completion")))] += 1
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    main_ = {k: v for k, v in C.items() if k[0] in ("ready", "prospective", "irrevocable")}
    out = {"trials": sum(main_.values()),
           "status": {st: sum(v for (s, _), v in main_.items() if s == st) for st in ("ready", "prospective", "irrevocable")},
           "by_class": {f"{s}:{c}": v for (s, c), v in sorted(C.items(), key=lambda kv: (kv[0][0], -kv[1]))}}
    if a.summary:
        Path(a.summary).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
