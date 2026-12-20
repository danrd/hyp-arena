"""Synthetic checks of the CT.gov screening funnel (no registry data)."""
from scripts.data.ctgov_funnel import run, summarize


def L(n, stage, est=None):
    return {"nct_id": n, "stage": stage, "estimates": est or [], "registry": {}, "next_action": "x"}


def G(n, gate="G3_prospective", targets=None):
    return {"nct_id": n, "gate": gate, "first_post": "2010-01-01", "primary_completion": "2012-01-01",
            "disclosure": "2013-01-01", "plan_lead_days": 1000,
            "targets": targets if targets is not None else [{"outcome": "Pain score", "timeframe": "12 weeks", "pool": "p"}]}


def cap(n, before=True):
    return {"nct_id": n, "look_before": "2013-01-01", "capture_before_disclosure": before,
            "captures": [{"timestamp": "20110101000000", "url": f"http://archive/{n}", "before_disclosure": before}]}


def ver(n, grade, **ev):
    return {"nct_id": n, "target_index": 0, "grade": grade, "target_outcome": "Pain score", "target_timeframe": "12 weeks",
            "evidence": ev, "version_date": "2011-01-01", "version_source": f"http://archive/{n}", "version_kind": "api_v2"}


EST = {"outcome": "Pain score", "timeframe": "12 weeks", "pool": "p", "metric": "mean_difference", "value": -1.0,
       "lower": -2.0, "upper": 0.0}


def test_funnel_stops_and_reasons():
    ledger = [L("R", "released"), L("B", "blocked"), L("Q", "recovery_open"), L("G2", "verified_draft", [EST]),
              L("NC", "verified_draft", [EST]), L("NA", "verified_draft", [EST]), L("NS", "verified_draft", [EST]),
              L("P", "verified_draft", [EST]), L("X", "draft", [EST]), L("H", "candidate", [{**EST, "hold": "h"}]),
              L("NT", "draft", [EST])]
    gate = [G(n) for n in ("R", "B", "Q", "NC", "NA", "NS", "P", "X", "H")] + [G("G2", "G2_registered_after_completion"),
                                                                            G("NT", targets=[])]
    captures = {"vd": [cap("NC", before=False), cap("NA")]}
    batch_in = [cap(n) for n in ("NS", "P", "X", "H")]
    versions = [ver("NS", "no_version", reason="no snapshot"), ver("P", "paraphrase", timeframe_checked=True),
                ver("X", "exact"), ver("H", "exact")]
    recs = {r["nct_id"]: r for r in run(ledger, gate, [], captures, {"b1": (batch_in, versions)})}
    got = {n: (r["stop_step"], r["decision"], r["reason"]) for n, r in recs.items()}
    assert got["R"] == ("ledger_state", "exclude", "already_released_point")
    assert got["B"] == ("ledger_state", "exclude", "critical_error_confirmed")
    assert got["Q"] == ("estimate", "queue", "no_accepted_estimate:recovery_open")
    assert got["G2"][:2] == ("date_gate", "exclude")
    assert got["NT"] == ("target", "queue", "no_target_outcome")
    assert got["NC"] == ("archive_copy", "queue", "no_copy_before_disclosure_in_index")
    assert got["NA"] == ("snapshot", "queue", "not_assigned_to_download_batch")
    assert got["NS"] == ("snapshot", "queue", "no_saved_snapshot_before_disclosure")
    assert got["P"] == ("version", "queue", "paraphrase_time_checked")     # a paraphrase is never a negative label
    assert got["H"] == ("estimate_data", "queue", "hold")
    assert got["X"] == ("metadata", "wait", "population_and_groups_not_in_stored_snapshots")
    # every record keeps its evidence trail and the rule version
    x = recs["X"]
    assert [s["step"] for s in x["steps"]][-3:] == ["version", "estimate_data", "metadata"]
    assert x["steps"][4]["evidence"]["url"] == "http://archive/X" and x["rule_version"]
    s = summarize(list(recs.values()), {"b1": {"NS", "P", "X", "H"}})
    assert s["decision"] == {"exclude": 3, "queue": 7, "wait": 1}
    assert s["funnel"][0] == {"step": "ledger_state", "entered": 11, "passed": 9, "stopped": 2}


def test_discrepancy_sub_reasons():
    ledger = [L(n, "verified_draft", [EST]) for n in ("T", "O")]
    gate = [G("T"), G("O")]
    vs = [ver("T", "discrepancy", reason="near-identical outcome, other time point"),
          ver("O", "discrepancy", reason="plan names other outcomes")]
    dates = [{"nct_id": "O", "primary_outcomes": [{"measure": "Pain score", "timeFrame": "12 weeks"}]}]
    recs = {r["nct_id"]: r for r in run(ledger, gate, dates, {}, {"b": ([cap("T"), cap("O")], vs)})}
    assert recs["T"]["reason"] == "discrepancy_time_point_only"
    assert recs["O"]["reason"] == "discrepancy_other_outcomes_named"


def test_metadata_step_maps_groups_from_the_historical_version():
    import scripts.data.ctgov_funnel as F
    ledger = [L(n, "verified_draft", [{**EST, "locator": "/studies/1/resultsSection/outcomeMeasuresModule/outcomeMeasures/0/analyses/0"}])
              for n in ("OK", "AMB", "RAW")]
    gate = [G(n) for n in ("OK", "AMB", "RAW")]
    vs = [ver(n, "exact") for n in ("OK", "AMB")] + [{**ver("RAW", "exact"), "version_kind": "legacy_html"}]
    for v in vs:
        v["version_source"] = "http://web.archive.org/web/20110101000000/x"
    res = {"outcome_measures": [{"groups": [{"id": "OG000", "title": "Drug A"}, {"id": "OG001", "title": "Placebo"}],
                                 "analyses": [{"groupIds": ["OG000", "OG001"]}]}]}
    meta = {"arms": [{"label": "Drug A", "interventions": []}, {"label": "Placebo", "interventions": []}],
            "eligibility": {"criteria": "Adults"}, "design": {"allocation": "RANDOMIZED"}}
    F.META = {("OK", "20110101000000"): meta,
              ("AMB", "20110101000000"): {**meta, "arms": [{"label": "Low dose"}, {"label": "High dose"}]}}
    F.RESULTS = {n: res for n in ("OK", "AMB", "RAW")}
    try:
        recs = {r["nct_id"]: r for r in run(ledger, gate, [], {}, {"b": ([cap(n) for n in ("OK", "AMB", "RAW")], vs)})}
    finally:
        F.META = F.RESULTS = None
    assert recs["OK"]["decision"] == "ready_for_model_acceptance"
    assert recs["OK"]["steps"][-1]["reason"] == "groups_mapped_equal"
    assert recs["AMB"]["reason"] == "semantic:groups_not_mapped_by_label"
    assert recs["RAW"]["reason"] == "legacy_version_metadata_pending_raw"


def test_groups_are_mapped_by_an_exact_copy_of_the_arm_description_only_when_unique():
    from scripts.data.ctgov_funnel import map_groups
    arms = [{"label": "1", "description": "Oral agent Q followed by injections of agent Q", "interventions": []},
            {"label": "2", "description": "Oral agents other than Q", "interventions": []}]
    groups = [{"title": "Q LAI", "description": "Oral agent Q followed by injections of agent Q\n\nAgent Q: 12.5 mg"},
              {"title": "Oral", "description": "Oral agents other than Q"}]
    assert [(m["arm"], m["how"]) for m in map_groups(groups, arms)] == [("1", "description"), ("2", "description")]
    same = [{"label": "1", "description": "Agent Q daily", "interventions": []},
            {"label": "2", "description": "Agent Q daily", "interventions": []}]
    assert [m["how"] for m in map_groups([{"title": "A", "description": "Agent Q daily"}], same)] == ["ambiguous"]
    assert [m["how"] for m in map_groups([{"title": "A", "description": "Agent Q daily in the morning"}],
                                         arms)] == ["none"]   # a longer or partial text is not a copy


def test_estimate_pair_is_taken_only_when_one_pair_of_groups_gives_its_value():
    from scripts.data.ctgov_funnel import pair_by_value
    om = {"paramType": "MEAN", "unit": "points", "denoms": {"A": 10, "B": 10, "C": 10},
          "classes": [{"categories": [{"measurements": [{"groupId": "A", "value": "50.2"}, {"groupId": "B", "value": "42.1"},
                                                         {"groupId": "C", "value": "49.8"}]}]}]}
    assert pair_by_value({"metric": "mean_difference", "value": 50.2 - 42.1}, om) == (["A", "B"], "value_unique_pair")
    assert pair_by_value({"metric": "mean_difference", "value": 3.0}, om)[0] is None
    tie = {"paramType": "MEAN", "classes": [{"categories": [{"measurements": [
        {"groupId": "A", "value": "5"}, {"groupId": "B", "value": "3"}, {"groupId": "C", "value": "1"}]}]}]}
    assert pair_by_value({"metric": "mean_difference", "value": 2.0}, tie) == (None, "value_pair_whole_numbers_only")
    cnt = {"paramType": "COUNT_OF_PARTICIPANTS", "denoms": {"A": 20, "B": 25, "C": 10}, "classes": [{"categories": [
        {"measurements": [{"groupId": "A", "value": "10"}, {"groupId": "B", "value": "5"}, {"groupId": "C", "value": "4"}]}]}]}
    assert pair_by_value({"metric": "risk_difference", "value": 10 / 20 - 5 / 25}, cnt) == (["A", "B"], "value_unique_pair")


def test_value_pair_needs_an_informative_value():
    from scripts.data.ctgov_funnel import pair_by_value
    om = {"classes": [{"categories": [{"measurements": [{"groupId": "A", "value": "3"}, {"groupId": "B", "value": "3"},
                                                        {"groupId": "C", "value": "5"}]}]}]}
    assert pair_by_value({"metric": "mean_difference", "value": 0}, om) == (None, "value_zero_not_informative")
    assert pair_by_value({"metric": "mean_difference", "value": 2}, om)[0] is None


def test_description_copy_does_not_map_names_with_other_numbers():
    from scripts.data import ctgov_funnel as F
    F.GROUP_RULES = True
    groups = [{"title": "Compound 2046", "description": "Subcutaneous injection every 2 weeks"}]
    arms = [{"label": "Compound 2045", "description": "Subcutaneous injection every 2 weeks"}, {"label": "Placebo"}]
    assert F.map_groups(groups, arms)[0]["arm"] is None


def test_value_pair_tie_is_not_resolved():
    from scripts.data.ctgov_funnel import pair_by_value
    tie = {"classes": [{"categories": [{"measurements": [
        {"groupId": "A", "value": "5.5"}, {"groupId": "B", "value": "3.5"}, {"groupId": "C", "value": "1.5"}]}]}]}
    assert pair_by_value({"metric": "mean_difference", "value": 2.0}, tie) == (None, "value_pairs_2")


def test_orientation_of_group_table_draft():
    from scripts.data.ctgov_funnel import orientation
    arms = [{"label": "Placebo", "type": "PLACEBO_COMPARATOR"}, {"label": "Compound A", "type": "EXPERIMENTAL"}]
    e = {"value": -2.0, "lower": -3.0, "upper": -1.0}
    o = orientation(e, ["Placebo", "Compound A"], arms)
    assert o == {"how": "experimental_minus_comparator", "value": 2.0, "lower": 1.0, "upper": 3.0}
    assert orientation(e, ["Compound A", "Placebo"], arms)["value"] == -2.0
    both = [{"label": "A", "type": "EXPERIMENTAL"}, {"label": "B", "type": "EXPERIMENTAL"}]
    assert orientation(e, ["A", "B"], both)["how"] == "registry_order_first_minus_second"


def test_other_passing_version_used_for_group_mapping(monkeypatch):
    from scripts.data import ctgov_funnel as F
    early = {"nct_id": "NCT90000003", "public_date": "2017-02-18", "primary_outcomes": [{"measure": "Walking distance", "timeFrame": "Week 12"}],
             "arms": [{"label": "CPD-101"}, {"label": "Sham procedure"}]}
    later = {**early, "public_date": "2017-08-15", "arms": [{"label": "Compound A"}, {"label": "Sham procedure"}]}
    other = {**early, "public_date": "2017-09-01", "primary_outcomes": [{"measure": "Pain", "timeFrame": "Week 2"}]}
    after = {**later, "public_date": "2019-01-01"}
    monkeypatch.setattr(F, "META_BY_DATE", {"NCT90000003": [early, later, other, after]})
    best = {"target_outcome": "Walking distance", "target_timeframe": "Week 12"}
    got = list(F.other_passing_versions("NCT90000003", best, early, {"disclosure": "2018-06-01"}))
    assert got == [later]
    monkeypatch.setattr(F, "STRICT", True)
    g = {"disclosure": "2018-06-01", "primary_completion": "2017-06-30", "primary_completion_type": "ACTUAL"}
    assert list(F.other_passing_versions("NCT90000003", best, early, g)) == []     # later version: after completion


def test_meaning_preview_records_later_steps_without_changing_the_decision(monkeypatch):
    import scripts.data.ctgov_funnel as F
    ledger = [L("P", "verified_draft", [EST])]
    batch_in = [cap("P")]
    versions = [ver("P", "paraphrase", timeframe_checked=True)]
    monkeypatch.setattr(F, "PREVIEW", False)
    plain = run(ledger, [G("P")], [], {}, {"b1": (batch_in, versions)})[0]
    assert "preview_if_meaning_confirmed" not in plain
    monkeypatch.setattr(F, "PREVIEW", True)
    r = run(ledger, [G("P")], [], {}, {"b1": (batch_in, versions)})[0]
    assert (r["stop_step"], r["decision"], r["reason"]) == ("version", "queue", "paraphrase_time_checked")
    p = r["preview_if_meaning_confirmed"]
    assert [s["step"] for s in p["steps"]] == ["version", "estimate_data", "metadata"]
    assert p["steps"][0]["reason"].startswith("assumed_for_preview:")
    assert p["steps"][1]["evidence"]["value"] == -1.0
    assert (p["stop_step"], p["decision"]) == ("metadata", "wait")
