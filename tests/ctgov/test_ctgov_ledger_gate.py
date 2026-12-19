"""CT.gov ledger and plan gate (specs/data/ctgov-ledger-2026-12-12.yaml), on synthetic rows only."""
import csv
import gzip
import json

from scripts.data import ctgov_ledger as L
from scripts.data import ctgov_plan_gate as G


# ---------- ledger ----------

def test_audit_verdict_follows_the_submission_audit_rule():
    q = "no_verbatim_result_quote_in_snapshot"
    assert L.audit_verdict({"issues": [q], "review": []}) == "verified"
    assert L.audit_verdict({"issues": [q], "review": ["dependent_or_complex_design"]}) == "method_review"
    assert L.audit_verdict({"issues": [q, "invalid_participant_denominators"], "review": []}) == "failed_numbers"


def test_stage_takes_the_furthest_condition():
    base = {"registry": {}, "recovery": {}, "queues": {}, "estimates": []}
    est = lambda pool: {"pool": pool}
    assert L.stage_of({**base, "registry": {"release_point": {"id": 1}}, "estimates": [est("registry_analysis")]}) == "released"
    assert L.stage_of({**base, "estimates": [est("missed_verified"), est("group_table")]}) == "candidate"
    assert L.stage_of({**base, "estimates": [est("group_table"), est("registry_analysis")]}) == "verified_draft"
    assert L.stage_of({**base, "estimates": [est("group_table")]}) == "draft"
    assert L.stage_of({**base, "recovery": {"bulk_audit": "blocked_critical"}, "estimates": [est("recheck_verified")]}) == "blocked"
    assert L.stage_of({**base, "recovery": {"queue": "02-groups"}}) == "recovery_open"
    assert L.stage_of({**base, "queues": {"external_sources": "find_eligible_comparator"}}) == "external_queue"
    assert L.stage_of(base) == "no_estimate"


def _write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _write_jsonl(path, rows, gz=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    op = gzip.open if gz else open
    with op(path, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_build_on_a_minimal_delivery(tmp_path):
    S = {k: tmp_path / v for k, v in L.SOURCES.items()}
    analysis = {"fit_for_numeric_screen": True, "estimate": 0.9, "interval_lower": 0.8, "interval_upper": 1.1,
                "locator": "/x", "reported": {"paramType": "Hazard Ratio (HR)"}}
    _write_jsonl(S["roster"], [
        {"nct_id": "NCT1", "status": "mechanical_pass", "registration_first_post": "2010-01-01",
         "registry_result_first_post": "2015-01-01", "primary_results": [{"title": "Death", "timeframe": "1 year",
                                                                           "analyses": [analysis]}]},
        {"nct_id": "NCT2", "status": "missing_data", "primary_results": []},
        {"nct_id": "NCT3", "status": "missing_data", "primary_results": []}], gz=True)
    comp = {"nct_id": "NCT2", "primary_outcome": "Pain", "timeframe": "6 weeks", "metric": "mean_difference",
            "value": "1", "ci_lower": "0", "ci_upper": "2", "source_locator": "/y"}
    _write_csv(S["group_derived"], [comp])
    _write_csv(S["group_additional"], [comp | {"nct_id": "NCT2"}])
    _write_csv(S["group_review"], [{"nct_id": "NCT2", "outcome": "Pain", "horizon": "6 weeks", "metric": "mean_difference",
                                    "value": "1", "ci_lower": "0", "ci_upper": "2", "outcome_locator": "/y"}])
    _write_csv(S["group_queue"], [{"nct_id": "NCT3", "status": "separate_review"}])
    _write_csv(S["outstanding_registry"], [{"nct_id": "NCT3", "status": "separate_review", "next_action": "reconcile"}])
    _write_csv(S["outstanding_external"], [{"nct_id": "NCT9", "status": "single", "next_action": "find_eligible_comparator"}])
    _write_csv(S["recovery_index"], [{"nct_id": "NCT3", "queue": "02-groups", "job": "ctgov-02-groups-01", "triage_reason": "x"}])
    _write_jsonl(S["recovery_submission"] / "ctgov-02-groups-01" / "cp-01.results.jsonl",
                 [{"nct_id": "NCT3", "state": "recovered", "comparison": {"outcome": "Pain", "time_frame": "6 weeks"},
                   "numeric_inputs": {"metric": "mean_difference", "estimate": 1, "ci_lower": 0, "ci_upper": 2}}])
    _write_jsonl(S["recovery_flags"], [{"nct_id": "NCT3", "issues": ["no_verbatim_result_quote_in_snapshot"], "review": []}])
    _write_csv(S["event_routing"], [{"nct_id": "NCT3", "queue": "02-groups", "status": "held", "reason": "r"}])
    _write_jsonl(S["event_corrected"], [])
    _write_csv(S["route05"], [{"nct_id": "NCT3", "status": "retained_verified_draft", "queue": ""}])
    _write_jsonl(S["script_draft"], [])
    _write_jsonl(S["hydrogen_submission"] / "p" / "cp-01.results.jsonl", [])
    _write_csv(S["recheck_routing"], [{"nct_id": "NCT3", "route": "registry_context"}])
    _write_csv(S["recheck_index"], [{"nct_id": "NCT3", "package": "recheck-01-registry"}])
    _write_jsonl(S["recheck_submission"] / "recheck-01-registry" / "cp-01.results.jsonl", [{"nct_id": "NCT3", "status": "reject"}])
    _write_jsonl(S["recheck_negative"] / "cp-01.results.jsonl", [{"nct_id": "NCT3", "status": "unresolved"}])
    _write_jsonl(S["recheck_clarification"] / "cp-01.results.jsonl", [])
    _write_csv(S["first100_routing"], [{"nct_id": "NCT3", "screen_decision": "s"}])
    _write_csv(S["bulk_audit"], [{"nct_id": "NCT3", "metric": "hazard_ratio", "submitted_estimate": "0.5",
                                  "disposition": "source_numbers_retained_for_eligibility_review"}])
    _write_jsonl(S["alternatives"], [])
    _write_csv(S["eligibility"], [{"nct_id": "NCT3", "origin": "hydrogen_retained", "decision": "hold_historical_plan",
                                   "target_outcome": "Pain", "planned_time": "6 weeks"}])
    _write_csv(S["misses_routing"], [{"nct_id": "NCT3", "routing": "registry"}])
    _write_jsonl(S["missed_submission"] / "missed-registry" / "cp-01.results.jsonl", [])
    _write_csv(S["missed_decisions"], [{"nct_id": "NCT3", "disposition": "candidate_for_eligibility"}])

    led = L.load(tmp_path)
    rows = led.rows
    assert rows["NCT1"]["stage"] == "verified_draft" and rows["NCT1"]["estimates"][0]["value"] == 0.9
    assert rows["NCT2"]["stage"] == "draft" and len(rows["NCT2"]["estimates"]) == 3
    r3 = rows["NCT3"]
    assert r3["stage"] == "candidate"
    assert r3["recovery"]["audit"] == "verified" and r3["recovery"]["recheck_status"] == "unresolved"
    assert r3["recovery"]["eligibility"] == ["hold_historical_plan"]
    assert {e["pool"] for e in r3["estimates"]} == {"recovery_verified", "recheck_verified"}
    assert rows["NCT9"]["stage"] == "external_queue"
    s = L.summarize(led)
    assert s["trials"] == 4 and s["stages"]["candidate"] == 1


# ---------- plan gate ----------

def _row(**reg):
    return {"nct_id": "NCT1", "stage": "draft", "registry": reg, "estimates": [{"pool": "group_table", "outcome": "Pain",
                                                                                 "timeframe": "Week 6"}]}


def test_month_precision_dates_are_read_as_month_end():
    assert G.day("2020-02") == G.day("2020-02-29")
    assert G.day("2020-12") == G.day("2020-12-31")
    assert G.day("bad") is None and G.day(None) is None


def test_gate_rules():
    d = {"first_post": "2010-01-05", "primary_completion": "2012-06", "results_first_post": "2013-01-10"}
    g = G.screen_one(_row(), d)
    assert g["gate"] == "G3_prospective" and g["plan_lead_days"] == (G.day("2013-01-10") - G.day("2010-01-05")).days
    assert G.screen_one(_row(), d | {"first_post": "2012-08-01"})["gate"] == "G2_registered_after_completion"
    assert G.screen_one(_row(), d | {"first_post": "2013-01-10"})["gate"] == "G1_plan_not_before_disclosure"
    assert G.screen_one(_row(), {"missing_from_api": True})["gate"] == "G0_no_dates"
    assert G.screen_one(_row(), {"first_post": "2010-01-05"})["gate"] == "G0_no_dates"


def test_verified_earlier_disclosure_moves_the_cutoff():
    d = {"first_post": "2010-01-05", "primary_completion": "2011-01", "results_first_post": "2013-01-10"}
    g = G.screen_one(_row(first_disclosure_verified="2009-12-01"), d)
    assert g["disclosure_basis"] == "verified_disclosure" and g["gate"] == "G1_plan_not_before_disclosure"


def test_targets_resolve_an_index_through_current_outcomes():
    row = {"estimates": [{"pool": "missed_verified", "primary_index": 1}, {"pool": "group_table", "outcome": "Pain",
                                                                            "timeframe": "Week 6"}]}
    d = {"primary_outcomes": [{"measure": "Pain", "timeFrame": "Week 6"}, {"measure": "Death", "timeFrame": "1 year"}]}
    t = G.targets(row, d)
    assert [x["outcome"] for x in t] == ["Death", "Pain"]
    bare = G.targets({"estimates": [{"pool": "recheck_verified"}]}, d)
    assert [x["pool"] for x in bare] == ["current_primary", "current_primary"]
    assert G.targets({"estimates": []}, d) == []


def test_outcome_match_levels():
    plan = [{"measure": "Change in Pain (VAS)", "timeFrame": "Week 6"}]
    assert G.outcome_match({"outcome": "change in pain  VAS", "timeframe": "week 6"}, plan) == "exact"
    assert G.outcome_match({"outcome": "Change in Pain (VAS)", "timeframe": "Week 12"}, plan) == "title_only"
    assert G.outcome_match({"outcome": "Death", "timeframe": "Week 6"}, plan) == "none"


def test_version_check_uses_the_last_version_before_disclosure(tmp_path):
    def snap(date, measure):
        return {"nct_id": "NCT1", "public_date": date, "source": f"s-{date}", "study": {"protocolSection": {
            "identificationModule": {"nctId": "NCT1"},
            "outcomesModule": {"primaryOutcomes": [{"measure": measure, "timeFrame": "Week 6"}]}}}}
    for i, (date, m) in enumerate([("2010-02-01", "Old"), ("2012-01-01", "Pain"), ("2014-01-01", "Later")]):
        (tmp_path / f"{i}.json").write_text(json.dumps(snap(date, m)))
    gate = [{"nct_id": "NCT1", "gate": "G3_prospective", "disclosure": "2013-01-10",
             "targets": [{"outcome": "Pain", "timeframe": "Week 6", "pool": "group_table"}]},
            {"nct_id": "NCT2", "gate": "G3_prospective", "disclosure": "2013-01-10", "targets": []},
            {"nct_id": "NCT3", "gate": "G1_plan_not_before_disclosure", "disclosure": "2013-01-10", "targets": []}]
    out = list(G.check_versions(gate, G.load_snapshots(tmp_path)))
    assert len(out) == 1   # NCT2 has no dated version at all, NCT3 failed the date rules
    assert out[0]["version_check"] == "plan_names_target" and out[0]["version_date"] == "2012-01-01"
    early = gate[0] | {"disclosure": "2010-01-10"}
    assert list(G.check_versions([early], G.load_snapshots(tmp_path)))[0]["version_check"] == "no_version_before_disclosure"
    bare = gate[0] | {"targets": []}
    assert list(G.check_versions([bare], G.load_snapshots(tmp_path)))[0]["version_check"] == "no_target"


def test_parse_study_reads_the_api_fields():
    s = {"protocolSection": {"identificationModule": {"nctId": "NCT1"}, "statusModule": {
        "studyFirstPostDateStruct": {"date": "2018-05-30"}, "primaryCompletionDateStruct": {"date": "2020-08-19", "type": "ACTUAL"},
        "resultsFirstPostDateStruct": {"date": "2023-04-20"}}, "outcomesModule": {"primaryOutcomes": [
            {"measure": "Serum NCC", "timeFrame": "Week 36", "description": "long"}]}}}
    d = G.parse_study(s)
    assert d["first_post"] == "2018-05-30" and d["primary_completion_type"] == "ACTUAL"
    assert d["primary_outcomes"] == [{"measure": "Serum NCC", "timeFrame": "Week 36"}]


LEGACY = """<html><body><table><tr><th>Primary Outcome Measures:</th><td><ol>
<li>Disease-free survival [ Time Frame: 10 years after randomization ] [ Designated as safety issue: No ]</li>
<li>Overall survival &amp; recurrence [ Time Frame: 5 years ]</li></ol></td></tr>
<tr><th>Secondary Outcome Measures:</th><td><ul><li>Toxicity [ Time Frame: 1 year ]</li></ul></td></tr></table></body></html>"""


def test_legacy_page_gives_its_primary_outcomes_only():
    assert G.legacy_primary_outcomes(LEGACY) == [
        {"measure": "Disease-free survival", "timeFrame": "10 years after randomization"},
        {"measure": "Overall survival & recurrence", "timeFrame": "5 years"}]
    assert G.legacy_primary_outcomes("<html>no outcomes here</html>") == []


def test_snapshot_from_capture_keeps_the_capture_day_as_public_date():
    cap = {"timestamp": "20131105134853", "url": "http://web.archive.org/web/20131105134853/http://clinicaltrials.gov/ct2/show/NCT1"}
    s = G.snapshot_from_capture("NCT1", cap, LEGACY.encode())
    assert s["public_date"] == "2013-11-05" and s["kind"] == "legacy_html"
    assert G.parse_study(s["study"])["primary_outcomes"][0]["measure"] == "Disease-free survival"
    api = json.dumps({"protocolSection": {"identificationModule": {"nctId": "NCT1"}}}).encode()
    assert G.snapshot_from_capture("NCT1", cap, api)["kind"] == "api_v2"
    assert G.snapshot_from_capture("NCT1", cap, b"<html></html>") is None
    assert G.raw_capture_url(cap["url"]) == "https://web.archive.org/web/20131105134853id_/http://clinicaltrials.gov/ct2/show/NCT1"


def test_wayback_targets_skip_pages_that_did_not_exist_yet():
    assert G.wayback_targets("NCT1", G.day("2015-01-01")) == ["https://clinicaltrials.gov/ct2/show/NCT1"]
    assert len(G.wayback_targets("NCT1", G.day("2024-01-01"))) == 3


def test_wayback_lookup_waits_out_a_long_block_instead_of_recording_errors(monkeypatch):
    import io
    import urllib.error
    calls, slept = [], []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if len(calls) <= 8:   # two full rounds of 429
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
        return io.BytesIO(json.dumps({"archived_snapshots": {"closest": {
            "available": True, "status": "200", "timestamp": "20140101000000", "url": "http://x"}}}).encode())

    monkeypatch.setattr(G.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(G.time, "sleep", slept.append)
    res = G.wayback_lookup("NCT1", G.day("2015-01-01"), pause=0)
    assert res["capture_before_disclosure"] and not any("error" in c for c in res["captures"])
    assert slept.count(G.COOLDOWN) == 2


def test_wayback_lookup_gives_up_at_once_on_a_client_error(monkeypatch):
    import urllib.error

    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(G.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(G.time, "sleep", lambda s: None)
    res = G.wayback_lookup("NCT1", G.day("2015-01-01"), pause=0)
    assert res["captures"] == [{"target": "https://clinicaltrials.gov/ct2/show/NCT1", "error": "HTTP404"}]


def test_wayback_lookup_before_completion():
    import datetime as dt
    from scripts.data.ctgov_plan_gate import lookup_before
    g = {"disclosure": "2015-06-01", "primary_completion": "2014-12-31", "primary_completion_type": "ACTUAL"}
    assert lookup_before(g) == dt.date(2015, 6, 1)
    assert lookup_before(g, "completion") == dt.date(2015, 1, 1)
    assert lookup_before({**g, "primary_completion_type": "ESTIMATED"}, "completion") == dt.date(2015, 6, 1)
