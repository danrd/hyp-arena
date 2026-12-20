from scripts.data.ctgov_benchmark_status import group_summary, status_of

G3 = {"gate": "G3_prospective", "disclosure": "2020-05-01"}


def dec(stop, reason, decision="queue", ev=None):
    return {"stop_step": stop, "reason": reason, "decision": decision,
            "steps": [{"step": stop, "result": decision, "reason": reason, **({"evidence": ev} if ev else {})}]}


def test_ready_and_gates():
    assert status_of(dec("final", "ok", "ready_for_model_acceptance"), G3, {}, None, None)["status"] == "ready"
    s = status_of(dec("estimate", "no_accepted_estimate:recovery_open"), {"gate": "G2_registered_after_completion"}, {}, None, None)
    assert s == {"status": "irrevocable", "class": "date_gate_g2", "use": "calibration_and_tests", "detail": "G2_registered_after_completion"}


def test_estimate_queue():
    one = [{"status": "groups_1"}, {"status": "groups_1"}]
    assert group_summary(one) == "single_group"
    assert status_of(dec("estimate", "x"), G3, {}, one, {"aact": True})["class"] == "single_group"
    many = [{"status": "groups_3_or_more"}]
    assert status_of(dec("estimate", "x"), G3, {}, many, {"aact": False})["next"] == "archive_search"
    assert status_of(dec("estimate", "x"), {**G3, "disclosure": "2015-01-01"}, {}, many, {"aact": False})["next"] == \
        "archive_search"
    assert status_of(dec("estimate", "x"), G3, {}, many, {"usable": True})["class"] == "no_unambiguous_comparison"
    geo = [{"status": "param_type_geometric_mean"}, {"status": "groups_3_or_more"}]
    assert status_of(dec("estimate", "x"), G3, {}, geo, {"usable": True})["next"] == "geometric_mean_ratio"
    cross = [{"status": "crossover_design"}]
    assert status_of(dec("estimate", "x"), G3, {}, cross, {"usable": True})["class"] == "crossover_no_paired_estimate"
    s = status_of(dec("snapshot", "no_saved_snapshot_before_disclosure", ev={"detail": "no snapshot before primary completion"}),
                  G3, {}, None, None)
    assert s["next"] == "archive_search_before_completion"
    changed = status_of(dec("estimate", "x"), G3, {}, many, {"aact": True, "usable": True}, ("real_mismatch", "mismatch_number"))
    assert changed["class"] == "outcome_changed"
    other = status_of(dec("estimate", "x"), G3, {}, many, {"aact": True, "usable": True}, ("real_mismatch", "discrepancy_other_outcomes_named"))
    assert other["class"] == "no_unambiguous_comparison"


def test_version_and_metadata():
    s = status_of(dec("version", "mismatch_number", ev={"category": "real_mismatch"}), G3, {}, None, None)
    assert s["class"] == "outcome_changed"
    s = status_of(dec("version", "discrepancy_other_outcomes_named", ev={"category": "real_mismatch"}), G3, {}, None, None)
    assert s["next"] == "meaning_check"
    s = status_of(dec("version", "data_gap_plan_time_frame_missing", ev={"category": "data_gap"}), G3, {}, None, None)
    assert s["class"] == "plan_without_time_frame"
    s = status_of(dec("metadata", "semantic:plan_has_fewer_than_two_arms", ev={"plan_arms": ["A"]}), G3, {}, None, None)
    assert s["class"] == "plan_single_arm"
    s = status_of(dec("metadata", "semantic:plan_has_fewer_than_two_arms", ev={"plan_arms": []}), G3, {}, None, None)
    assert s["status"] == "prospective"


def test_archive_copy_stops():
    s = status_of(dec("archive_copy", "archive_search_not_run"), G3, {}, None, None)
    assert s["next"] == "archive_search"
    s = status_of(dec("archive_copy", "no_copy_before_disclosure_in_index"), G3, {}, None,
                  {"aact": True, "usable": False, "why": "no_primary_outcomes"})
    assert s["class"] == "plan_without_primary_outcomes"
    s = status_of(dec("archive_copy", "no_copy_before_disclosure_in_index"), G3, {}, None, {"aact": False})
    assert s["class"] == "no_plan_copy_found"
    s = status_of(dec("archive_copy", "no_copy_before_disclosure_in_index"), G3, {}, None,
                  {"aact": True, "usable": False, "why": "record_not_in_snapshot"})
    assert s["class"] == "no_plan_copy_found" and "record_not_in_snapshot" in s["detail"]


def test_strict_flag_plan_before_completion():
    from scripts.data.ctgov_benchmark_status import before_completion
    g = {"primary_completion": "2020-01-31", "primary_completion_type": "ACTUAL"}
    early = [{"grades_by_version": [{"date": "2019-05-01", "grade": "exact"}, {"date": "2020-06-01", "grade": "exact"}]}]
    late = [{"grades_by_version": [{"date": "2019-05-01", "grade": "discrepancy"}, {"date": "2020-06-01", "grade": "exact"}]}]
    assert before_completion(early, g) is True and before_completion(late, g) is False
    assert before_completion(early, {**g, "primary_completion_type": "ESTIMATED"}) is None
    s = status_of({"decision": "ready_for_model_acceptance", "steps": []}, G3, {}, None, None, None, False)
    assert s["status"] == "ready" and s["plan_before_completion"] is False


def test_strict_archive_search_result():
    many = [{"status": "groups_3_or_more"}]
    snap = dec("snapshot", "no_saved_snapshot_before_disclosure", ev={"detail": "no snapshot before primary completion"})
    assert status_of(snap, G3, {}, None, None, searched=False)["class"] == "no_plan_copy_found"
    assert status_of(snap, G3, {}, None, None, searched=True)["next"] == "archived_copy_unparsed"
    assert status_of(snap, G3, {}, None, None)["next"] == "archive_search_before_completion"
    est = dec("estimate", "x")
    assert status_of(est, G3, {}, many, {"aact": False}, searched=False)["class"] == "no_plan_copy_found"
    assert status_of(est, G3, {}, many, {"aact": False}, searched=True)["next"] == "archived_copy_unparsed"
    assert status_of(est, G3, {}, many, {"aact": False}, ("named", "exact"), searched=True)["class"] == \
        "no_unambiguous_comparison"
    assert status_of(est, G3, {}, many, {"aact": False}, ("real_mismatch", "mismatch_number"), searched=True)["class"] == \
        "outcome_changed"


def test_borderline_ready_goes_to_reserve():
    def ready(lo, hi, metric="mean_difference", **kw):
        d = dec("final", "ok", "ready_for_model_acceptance")
        d["steps"] = [{"step": "estimate_data", "result": "pass",
                       "evidence": {"lower": lo, "upper": hi, "metric": metric}}] + d["steps"]
        return status_of(d, G3, {}, None, None, **kw)
    assert ready(0.5, 2.0)["status"] == "ready"
    assert ready(-1.0, -0.1)["status"] == "ready"
    s = ready(0.01, 1.01)                     # 1% of the width from zero
    assert s["status"] == "prospective" and s["next"] == "borderline_significance"
    assert ready(-1.0, 0.015)["next"] == "borderline_significance"
    assert ready(0.03, 1.03)["status"] == "ready"   # 3%: kept
    # ratios: the no-effect value is 1 on the log scale
    assert ready(0.01, 0.8, "Hazard Ratio (HR)")["status"] == "ready"
    assert ready(1.005, 2.0, "Odds Ratio (OR)")["next"] == "borderline_significance"
    assert ready(0.0, 0.8, "Risk Ratio (RR)")["next"] == "borderline_significance"
    assert ready(1.005, 2.0, "GMR")["next"] == "borderline_significance"
    # metric family
    assert ready(0.5, 2.0, "Treatment difference")["status"] == "ready"
    assert ready(0.5, 2.0, "Slope")["next"] == "metric_family_unknown"
    # analysis type of the registry analysis
    assert ready(0.5, 2.0, analysis_types=["SUPERIORITY"])["status"] == "ready"
    assert ready(0.5, 2.0, analysis_types=["NON_INFERIORITY"])["next"] == "non_inferiority_analysis"
    assert ready(0.5, 2.0, analysis_types=["EQUIVALENCE", "SUPERIORITY"])["next"] == "non_inferiority_analysis"


def test_exhausted_archive_is_irrevocable():
    snap = dec("snapshot", "no_saved_snapshot_before_disclosure")
    assert status_of(snap, G3, {}, None, None)["next"] == "download_archived_copy"
    assert status_of(snap, G3, {}, None, None, exhausted=True)["class"] == "no_parsable_plan_copy"
    strict = dec("snapshot", "no_saved_snapshot_before_disclosure", ev={"detail": "no snapshot before primary completion"})
    assert status_of(strict, G3, {}, None, None, searched=True)["next"] == "archived_copy_unparsed"
    assert status_of(strict, G3, {}, None, None, searched=True, exhausted=True)["class"] == "no_parsable_plan_copy"
    many = [{"status": "groups_3_or_more"}]
    est = dec("estimate", "x")
    assert status_of(est, G3, {}, many, {"usable": False}, None, None, True)["next"] == "archived_copy_unparsed"
    assert status_of(est, G3, {}, many, {"usable": False}, None, None, True, exhausted=True)["class"] == \
        "no_parsable_plan_copy"
