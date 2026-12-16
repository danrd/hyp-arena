"""Deterministic screening funnel over the whole CT.gov ledger: one reversible decision record per trial.

    python -m scripts.data.ctgov_funnel --ledger ledger.jsonl.gz --gate gate-all.jsonl.gz --dates dates-all.jsonl.gz \
        --captures candidate=candidates.jsonl --captures verified_draft=captures-verified_draft.jsonl \
        --captures draft=captures-draft.jsonl \
        --batch vd1213a=kaggle-all-input.jsonl:versions-vd1213a.jsonl ... \
        --out decisions.jsonl.gz --summary funnel.json

Steps, in order; a trial stops at the first step it does not pass. Only a provable cause excludes a trial:
  1 ledger_state   released (already a benchmark point: out of the new pool) | blocked (critical error confirmed) -> exclude
  2 estimate       stage candidate / verified_draft / draft has an accepted estimate; other stages -> queue
  3 date_gate      G3 passes; G1 (record first posted on/after disclosure) and G2 (posted after primary completion)
                   -> exclude from the registry route (reversible with an independently dated protocol or SAP)
  4 target         at least one target outcome derived from the estimates; else queue
  5 archive_copy   archive index search done and a copy before disclosure found; not searched / none found -> queue
                   (the index shows the nearest copy, so "none found" is not "none exists")
  6 snapshot       trial assigned to a download batch and a snapshot with primary outcomes saved before disclosure;
                   else queue (cause per capture is not kept by the batches: no outcome section, network error)
  7 version        best target grade of ctgov_version_match: exact passes; paraphrase, unclear and discrepancy -> queue
                   with a sub-reason (time point only, other outcomes named, target not a current primary outcome)
  8 estimate_data  an estimate of an exact-matched target with value and both CI bounds, no hold; else queue
  9 metadata       population, arms and comparison groups of the historical version vs the estimate: not in the stored
                   artifacts (snapshots keep primary outcomes only) -> every trial reaching it waits here
Nothing is deleted: each record keeps every step it went through with its evidence (dates, capture URL and timestamp,
snapshot source and date, planned and target outcome text, estimate numbers), the stop step, the decision
(exclude / queue / wait) and the rule version, so a changed rule re-derives the same file.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import re
from pathlib import Path

from scripts.data.ctgov_plan_gate import norm
from scripts.data.ctgov_version_match import GRADES

RULE_VERSION = "ctgov-funnel/2 2026-12-16"
STEPS = ["ledger_state", "estimate", "date_gate", "target", "archive_copy", "snapshot", "version", "estimate_data",
         "metadata", "final"]
WITH_ESTIMATE = {"candidate", "verified_draft", "draft"}
PASS_GRADES = ("exact", "exact_normalized")


def read_jsonl(path) -> list[dict]:
    p = Path(path)
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt", encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


# ---------- per-step helpers ----------

def target_estimates(target: dict, ledger_row: dict, prim: list[dict]) -> list[dict]:
    """The ledger estimates behind one target (same normalised outcome and time frame, as ctgov_plan_gate.targets)."""
    out = []
    for e in ledger_row.get("estimates") or []:
        t, tf = e.get("outcome"), e.get("timeframe")
        idx = e.get("primary_index", e.get("outcome_index"))
        if not t and isinstance(idx, int) and 0 <= idx < len(prim):
            t, tf = prim[idx].get("measure"), prim[idx].get("timeFrame")
        if (norm(t), norm(tf)) == (norm(target.get("outcome")), norm(target.get("timeframe"))) or \
                (target.get("pool") == "current_primary" and not t):
            out.append(e)
    return out


def checkable(e: dict) -> bool:
    return e.get("value") is not None and e.get("lower") is not None and e.get("upper") is not None and not e.get("hold")


def in_current_primary(outcome: str, prim: list[dict]) -> bool:
    n = norm(outcome)
    return any(norm(p.get("measure")) == n for p in prim)


def version_subreason(row: dict, prim: list[dict]) -> str:
    g, ev = row["grade"], row.get("evidence") or {}
    if g == "paraphrase":
        return "paraphrase_time_checked" if ev.get("timeframe_checked") else "paraphrase_time_not_checked"
    if g == "unclear":
        why = ev.get("reason", "")
        if why.startswith("version without"):
            return "unclear_no_primary_outcomes"
        if why.startswith("short outcome"):
            return "unclear_short_outcome_in_long_text"
        if "not directly comparable" in why:
            return "unclear_time_not_comparable"
        return "unclear_partial_title"
    if g == "discrepancy":
        if "other time point" in ev.get("reason", ""):
            return "discrepancy_time_point_only"
        if not in_current_primary(row.get("target_outcome") or "", prim):
            return "discrepancy_target_not_current_primary"
        return "discrepancy_other_outcomes_named"
    return g


def best_capture(rec: dict) -> dict | None:
    before = [c for c in rec.get("captures") or [] if c.get("before_disclosure")]
    pool = before or rec.get("captures") or []
    return min(pool, key=lambda c: c.get("timestamp") or "") if before else (pool[0] if pool else None)


# ---------- the funnel ----------

def decide(nct: str, L: dict, G: dict | None, D: dict, captures: dict, assigned: dict, versions: dict) -> dict:
    prim = (D or {}).get("primary_outcomes") or []
    stage = L.get("stage")
    rec = {"nct_id": nct, "ledger_stage": stage, "gate": (G or {}).get("gate"), "batch": assigned.get(nct),
           "rule_version": RULE_VERSION, "steps": []}

    def step(name, result, reason, **ev):
        rec["steps"].append({"step": name, "result": result, "reason": reason, **({"evidence": ev} if ev else {})})
        if result != "pass":
            rec.update(stop_step=name, decision=result, reason=reason)
        return result == "pass"

    # 1 ledger state
    if stage == "released":
        step("ledger_state", "exclude", "already_released_point", release_point=L["registry"].get("release_point"))
        return rec
    if stage == "blocked":
        step("ledger_state", "exclude", "critical_error_confirmed", next_action=L.get("next_action"))
        return rec
    step("ledger_state", "pass", "open")
    # 2 estimate
    if stage not in WITH_ESTIMATE:
        step("estimate", "queue", f"no_accepted_estimate:{stage}", next_action=L.get("next_action"))
        return rec
    step("estimate", "pass", "accepted_estimate", n=len(L.get("estimates") or []),
         pools=sorted({e.get("pool") for e in L.get("estimates") or []}))
    # 3 date gate
    if G is None:
        step("date_gate", "queue", "gate_row_missing")
        return rec
    dates = {k: G.get(k) for k in ("first_post", "primary_completion", "disclosure", "plan_lead_days")}
    if G["gate"].startswith("G1"):
        step("date_gate", "exclude", "G1_record_posted_on_or_after_disclosure", **dates,
             reversible_by="independently dated protocol before disclosure")
        return rec
    if G["gate"].startswith("G2"):
        step("date_gate", "exclude", "G2_record_posted_after_primary_completion", **dates,
             reversible_by="dated protocol or SAP before primary completion")
        return rec
    step("date_gate", "pass", "G3_prospective", **dates)
    # 4 target
    targets = G.get("targets") or []
    if not targets:
        step("target", "queue", "no_target_outcome")
        return rec
    step("target", "pass", "targets", n=len(targets))
    # 5 archive copy
    cap = captures.get(nct)
    if cap is None:
        step("archive_copy", "queue", "archive_search_not_run")
        return rec
    c = best_capture(cap)
    if not cap.get("capture_before_disclosure"):
        step("archive_copy", "queue", "no_copy_before_disclosure_in_index", search=cap.get("search"), look_before=cap.get("look_before"),
             nearest_timestamp=(c or {}).get("timestamp"), nearest_url=(c or {}).get("url"))
        return rec
    step("archive_copy", "pass", "copy_before_disclosure", search=cap.get("search"), look_before=cap.get("look_before"),
         timestamp=c.get("timestamp"), url=c.get("url"), n_captures=len(cap.get("captures") or []))
    # 6 snapshot
    if nct not in assigned:
        step("snapshot", "queue", "not_assigned_to_download_batch")
        return rec
    vrows = versions.get(nct) or []
    graded = [r for r in vrows if r.get("grade") in GRADES]
    if not graded:
        why = (vrows[0].get("reason") if vrows else None) or "not_in_version_match_output"
        step("snapshot", "queue", "no_saved_snapshot_before_disclosure", batch=assigned[nct], detail=why)
        return rec
    order = list(GRADES)
    best = min(graded, key=lambda r: (order.index(r["grade"]), r.get("version_date") or ""))
    step("snapshot", "pass", "snapshot_before_disclosure", batch=assigned[nct], version_date=best.get("version_date"),
         version_source=best.get("version_source"), version_kind=best.get("version_kind"),
         n_versions_before=best.get("n_versions_before"))
    # 7 version
    rec["targets"] = [{"i": r.get("target_index"), "grade": r["grade"], "sub": version_subreason(r, prim)} for r in graded]
    ev = best.get("evidence") or {}
    vev = {"target_outcome": best.get("target_outcome"), "target_timeframe": best.get("target_timeframe"),
           "planned_measure": ev.get("planned_measure_compared") or ev.get("planned_measure"),
           "planned_timeframe": ev.get("planned_timeframe"), "timeframe_relation": ev.get("timeframe_relation"),
           "title_jaccard": ev.get("title_jaccard"), "version_date": best.get("version_date"),
           "latest_grade": best.get("latest_grade")}
    vev["planned_as"] = ev.get("planned_as")
    if ev.get("canonical_title"):
        vev["canonical_title"] = ev["canonical_title"]
    if best["grade"] not in PASS_GRADES:
        step("version", "queue", version_subreason(best, prim), **vev)
        return rec
    step("version", "pass", best["grade"] + ("_secondary" if ev.get("planned_as") == "secondary" else ""), **vev)
    # 8 estimate data (targets matched exactly or after normalisation)
    exact_t = [t for i, t in enumerate(targets) if any(r.get("target_index") == i and r["grade"] in PASS_GRADES for r in graded)]
    ests = [e for t in exact_t for e in target_estimates(t, L, prim)]
    good = [e for e in ests if checkable(e)]
    if not good:
        e = ests[0] if ests else {}
        step("estimate_data", "queue", "hold" if e.get("hold") else ("estimate_without_ci" if ests else "estimate_not_linked"),
             metric=e.get("metric"), value=e.get("value"), lower=e.get("lower"), upper=e.get("upper"), hold=e.get("hold"))
        return rec
    e = good[0]
    step("estimate_data", "pass", "value_and_ci", metric=e.get("metric"), value=e.get("value"), lower=e.get("lower"),
         upper=e.get("upper"), pool=e.get("pool"), locator=e.get("locator"), n_checkable=len(good))
    # 9 metadata of the same historical version and the groups the estimate compares
    if META is None:
        step("metadata", "wait", "population_and_groups_not_in_stored_snapshots",
             needed="arms, eligibility/population and the compared groups of the historical version")
        return rec
    src = best.get("version_source") or ""
    m = re.search(r"/web/(\d{14})", src)
    meta = META.get((nct, m.group(1))) if m else None
    if meta is None:
        why = "legacy_version_metadata_pending_raw" if best.get("version_kind") == "legacy_html" else "version_metadata_missing"
        step("metadata", "wait", why, version_source=src)
        return rec
    if meta.get("parse_error"):
        step("metadata", "queue", "version_metadata_parse_error", version_source=src, error=meta["parse_error"])
        return rec
    rec["plan_meta"] = {"public_date": meta.get("public_date"), "kind": meta.get("kind"), **completeness_of(meta)}
    res = RESULTS.get(nct)
    if res is None or res.get("error"):
        step("metadata", "wait", "results_groups_not_fetched" if res is None else "results_groups_fetch_error",
             error=(res or {}).get("error"))
        return rec
    groups, how = estimate_groups(e, res)
    if not groups:
        step("metadata", "queue", "semantic:estimate_groups_unresolved", how=how)
        return rec
    arms = meta.get("arms") or []
    mapping = map_groups(groups, arms)
    ev9 = {"estimate_groups": [g["title"] for g in groups], "group_source": how,
           "plan_arms": [a.get("label") for a in arms], "mapping": mapping,
           "plan_eligibility": bool((meta.get("eligibility") or {}).get("criteria")),
           "plan_allocation": (meta.get("design") or {}).get("allocation"), "version_date": meta.get("public_date")}
    if len(arms) < 2:
        step("metadata", "queue", "semantic:plan_has_fewer_than_two_arms", **ev9)
        return rec
    if not ev9["plan_eligibility"]:
        step("metadata", "queue", "incomplete:plan_without_eligibility", **ev9)
        return rec
    kinds = [x["how"] for x in mapping]
    targets_ = [x["arm"] for x in mapping]
    if all(k in ("equal", "contained") for k in kinds) and len(set(targets_)) == len(targets_):
        step("metadata", "pass", "groups_mapped_" + ("equal" if all(k == "equal" for k in kinds) else "contained"), **ev9)
        rec.update(stop_step="final", decision="ready_for_model_acceptance", reason="all deterministic checks passed")
        return rec
    step("metadata", "queue", "semantic:groups_not_mapped_by_label", **ev9)
    return rec


META = None       # (nct, timestamp) -> meta row of ctgov_record_meta
RESULTS = None    # nct -> results groups row


def completeness_of(m: dict) -> dict:
    return {"arms": len(m.get("arms") or []), "eligibility": bool((m.get("eligibility") or {}).get("criteria")),
            "allocation": (m.get("design") or {}).get("allocation"),
            "secondary_outcomes": len(m.get("secondary_outcomes") or [])}


def estimate_groups(e: dict, res: dict) -> tuple[list[dict], str]:
    """Groups an estimate compares: the analysis' groupIds, or the only two groups of its outcome measure."""
    loc = e.get("locator") or ""
    mm = re.search(r"outcomeMeasures/(\d+)(?:/analyses/(\d+))?", loc)
    oms = res.get("outcome_measures") or []
    idx = int(mm.group(1)) if mm else e.get("outcome_index", e.get("primary_index"))
    if not isinstance(idx, int) or not 0 <= idx < len(oms):
        return [], "outcome_measure_not_found"
    om = oms[idx]
    gs = {g["id"]: g for g in om.get("groups") or []}
    if mm and mm.group(2) is not None:
        ai = int(mm.group(2))
        an = (om.get("analyses") or [])
        if ai < len(an) and an[ai].get("groupIds"):
            return [gs[i] for i in an[ai]["groupIds"] if i in gs], "analysis_group_ids"
        return [], "analysis_not_found"
    if len(gs) == 2:
        return list(gs.values()), "only_two_groups"
    return [], f"outcome_measure_has_{len(gs)}_groups"


def map_groups(groups: list[dict], arms: list[dict]) -> list[dict]:
    from scripts.data.ctgov_version_match import canonical
    out = []
    for g in groups:
        cg = canonical(g.get("title") or "")
        eq = [a for a in arms if cg and canonical(a.get("label") or "") == cg]
        if len(eq) == 1:
            out.append({"group": g.get("title"), "arm": eq[0].get("label"), "how": "equal"})
            continue
        co = [a for a in arms if cg and (cg <= canonical(" ".join([a.get("label") or ""] + list(a.get("interventions") or [])))
                                         or canonical(a.get("label") or "") <= cg and canonical(a.get("label") or ""))]
        if len(co) == 1:
            out.append({"group": g.get("title"), "arm": co[0].get("label"), "how": "contained"})
        else:
            out.append({"group": g.get("title"), "arm": None, "how": "ambiguous" if co else "none"})
    return out


def run(ledger, gate, dates, captures: dict, batches: dict) -> list[dict]:
    G = {r["nct_id"]: r for r in gate}
    D = {r["nct_id"]: r for r in dates}
    cap = {}
    assigned, versions = {}, collections.defaultdict(list)
    for name, (inp, vrows) in batches.items():
        for r in inp:
            assigned.setdefault(r["nct_id"], name)
            cap.setdefault(r["nct_id"], {**r, "search": f"batch:{name}"})   # the captures the batch downloaded
        for r in vrows:
            if assigned.get(r["nct_id"]) == name:
                versions[r["nct_id"]].append(r)
    for label, rows in captures.items():
        for r in rows:
            cap.setdefault(r["nct_id"], {**r, "search": label})
    seen, out = set(), []
    for L in ledger:
        n = L["nct_id"]
        if n in seen:     # dedup: one record per trial (the ledger is unique per NCT; kept as a guard)
            continue
        seen.add(n)
        out.append(decide(n, L, G.get(n), D.get(n) or {}, cap, assigned, versions))
    return out


def summarize(recs: list[dict], batch_inputs: dict) -> dict:
    enter = collections.Counter()
    passed = collections.Counter()
    by_stage = collections.defaultdict(collections.Counter)
    by_batch = collections.defaultdict(collections.Counter)
    for r in recs:
        for s in r["steps"]:
            enter[s["step"]] += 1
            passed[s["step"]] += s["result"] == "pass"
        key = f"{r['stop_step']}:{r['decision']}"
        by_stage[r["ledger_stage"]][key] += 1
        by_batch[r.get("batch") or "none"][key] += 1
    funnel = [{"step": s, "entered": enter[s], "passed": passed[s], "stopped": enter[s] - passed[s]} for s in STEPS]
    reasons = collections.Counter((r["stop_step"], r["decision"], r["reason"]) for r in recs)
    overlap = {}
    names = list(batch_inputs)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            overlap[f"{a}&{b}"] = len(batch_inputs[a] & batch_inputs[b])
    return {"rule_version": RULE_VERSION, "trials": len(recs),
            "decision": dict(collections.Counter(r["decision"] for r in recs)), "funnel": funnel,
            "stops": [{"step": s, "decision": d, "reason": x, "trials": n} for (s, d, x), n in
                      sorted(reasons.items(), key=lambda kv: (STEPS.index(kv[0][0]), -kv[1]))],
            "by_ledger_stage": {k: dict(v) for k, v in sorted(by_stage.items())},
            "by_batch": {k: dict(v) for k, v in sorted(by_batch.items())},
            "batch_overlap": overlap,
            "targets_by_sub_reason": dict(collections.Counter(t["sub"] for r in recs for t in r.get("targets") or []))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--gate", required=True)
    ap.add_argument("--dates", required=True)
    ap.add_argument("--captures", action="append", default=[], help="label=path (archive index search output)")
    ap.add_argument("--batch", action="append", default=[], help="name=input.jsonl:versions.jsonl[.gz]")
    ap.add_argument("--meta", action="append", default=[], help="ctgov_record_meta rows of historical versions")
    ap.add_argument("--results", help="ctgov_record_meta results rows (current results groups)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary", required=True)
    a = ap.parse_args(argv)
    captures = {lab: read_jsonl(p) for lab, p in (x.split("=", 1) for x in a.captures)}
    batches = {}
    for x in a.batch:
        name, paths = x.split("=", 1)
        inp, ver = paths.split(":", 1)
        batches[name] = (read_jsonl(inp), read_jsonl(ver))
    global META, RESULTS
    if a.meta:
        META = {(r["nct_id"], r.get("final_timestamp") or r["timestamp"]): r for p in a.meta for r in read_jsonl(p)}
        META.update({(r["nct_id"], r["timestamp"]): r for p in a.meta for r in read_jsonl(p)})
    if a.results:
        RESULTS = {}
        for r in read_jsonl(a.results):
            if r["nct_id"] not in RESULTS or RESULTS[r["nct_id"]].get("error"):
                RESULTS[r["nct_id"]] = r
    recs = run(read_jsonl(a.ledger), read_jsonl(a.gate), read_jsonl(a.dates), captures, batches)
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    summ = summarize(recs, {k: {r["nct_id"] for r in v[0]} for k, v in batches.items()})
    Path(a.summary).write_text(json.dumps(summ, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: summ[k] for k in ("trials", "decision", "funnel")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
