"""Graded version check (scripts/data/ctgov_version_match.py) on synthetic outcomes."""
from scripts.data.ctgov_version_match import check, grade_version, time_points, timeframe_relation


def g(t, tf, plan):
    return grade_version({"outcome": t, "timeframe": tf}, plan)[0]


def test_time_points():
    assert time_points("12 weeks") == {84.0}
    assert time_points("Baseline, Week 4, Week 8") == {0.0, 28.0, 56.0}
    assert time_points("week 4, 8 and 12") == {28.0, 56.0, 84.0}
    assert time_points("as needed") == set()


def test_timeframe_relation():
    assert timeframe_relation("12 weeks", "Week 12") == "equivalent"
    assert timeframe_relation("3 months", "13 weeks") == "equivalent"
    assert timeframe_relation("Week 12", "Baseline, week 4, week 12") == "covered"
    assert timeframe_relation("52 weeks", "12 weeks") == "differs"
    assert timeframe_relation("end of study", "12 weeks") == "unknown"


def test_grades():
    plan = [{"measure": "HbA1c", "timeFrame": "12 weeks"}]
    assert g("HbA1c", "12 weeks", plan) == "exact"
    assert g("HbA1c", "Week 12", plan) == "exact_normalized"
    assert g("Change From Baseline in HbA1c", "12 weeks", plan) == "exact_normalized"
    assert g("HbA1c", "52 weeks", plan) == "discrepancy"
    assert g("Six-minute walk distance", "12 weeks", plan) == "discrepancy"
    assert g("HbA1c", "12 weeks", []) == "unclear"
    assert g("Overall survival", "Baseline up to 25 months",
             [{"measure": "Overall survival", "timeFrame": "5 years after last subject randomized"}]) == "unclear"
    assert g("Maximum Plasma Concentration (Cmax)", "2 days",
             [{"measure": "AUC of paracetamol by the trapezoidal rule; blood samples before dosing and at intervals for "
                          "maximum plasma concentration and elimination half life", "timeFrame": "2 days"}]) == "unclear"
    sans = [{"measure": "Scale for the Assessment of Negative Symptoms", "timeFrame": "Baseline, Week 4, Week 8"}]
    assert g("Scale for the Assessment of Negative Symptoms (SANS)", "Baseline, Week 4, Week 8", sans) == "exact_normalized"
    assert g("HbA1c", "Week 12", [{"measure": "Fasting glucose and HbA1c", "timeFrame": "12 weeks"}]) != "exact_normalized"


def test_normalisation_entities_synonyms_and_secondary():
    from scripts.data.ctgov_version_match import grade_version
    assert g("Number of Participants With Grade &#8805;3 Adverse Events", "12 weeks",
             [{"measure": "Grade ≥ 3 adverse events", "timeFrame": "12 weeks"}]) == "exact_normalized"
    assert g("Percentage of Participants Achieving Remission", "Week 52",
             [{"measure": "Proportion of patients achieving remission", "timeFrame": "52 weeks"}]) == "exact_normalized"
    assert g("Overall Survival", "5 years", [{"measure": "Progression-free survival", "timeFrame": "5 years"}]) != "exact_normalized"
    grade, ev = grade_version({"outcome": "Body weight", "timeframe": "12 weeks"},
                              [{"measure": "HbA1c", "timeFrame": "12 weeks"}],
                              [{"measure": "Body weight", "timeFrame": "12 weeks"}])
    assert (grade, ev["planned_as"]) == ("exact", "secondary")


def test_legacy_prefix_is_ignored_in_comparison():
    plan = [{"measure": ") Current Primary Outcome Measures ICMJE (submitted: December 7, 2010) Proportion of Days "
                        "Abstinent", "timeFrame": "24 weeks"}]
    assert g("Proportion of Days Abstinent", "24 weeks", plan) == "exact"


def test_no_version_is_not_negative_and_switch_is_kept():
    gate = [{"nct_id": "NCT1", "gate": "G3_prospective", "disclosure": "2020-01-01",
             "targets": [{"outcome": "HbA1c", "timeframe": "12 weeks"}]},
            {"nct_id": "NCT2", "gate": "G3_prospective", "disclosure": "2020-01-01", "targets": []}]
    vs = {"NCT1": [{"public_date": "2018-01-01", "source": "a", "kind": "api_v2",
                    "primary_outcomes": [{"measure": "HbA1c", "timeFrame": "12 weeks"}]},
                   {"public_date": "2019-01-01", "source": "b", "kind": "api_v2",
                    "primary_outcomes": [{"measure": "Body weight", "timeFrame": "12 weeks"}]},
                   {"public_date": "2021-01-01", "source": "c", "kind": "api_v2", "primary_outcomes": []}]}
    rows = list(check(gate, vs, {"NCT1", "NCT2"}))
    r1 = rows[0]
    assert r1["grade"] == "exact" and r1["version_date"] == "2018-01-01" and r1["latest_grade"] == "discrepancy"
    assert r1["n_versions_before"] == 2
    assert rows[1]["grade"] == "no_version"


def test_missing_planned_time_frame_is_never_a_match():
    from scripts.data.ctgov_version_match import grade_pair, timeframe_relation
    missing = {"measure": "Hemoglobin change", "timeFrame": None, "time_frame_missing": True}
    assert timeframe_relation("12 weeks", "") == "missing_in_plan"
    assert timeframe_relation("", "") == "missing_in_plan"
    g, ev = grade_pair({"outcome": "Hemoglobin change", "timeframe": "12 weeks"}, missing)
    assert g == "unclear" and "missing in plan" in ev["reason"] and not ev["timeframe_checked"]
    g, ev = grade_pair({"outcome": "Hemoglobin change", "timeframe": ""}, missing)       # both empty: not exact
    assert g == "unclear" and ev["planned_time_frame_missing"]
    g, ev = grade_pair({"outcome": "Change in hemoglobin concentration", "timeframe": "Week 12"},
                       {"measure": "Change in hemoglobin concentration level", "timeFrame": None, "time_frame_missing": True})
    assert g == "paraphrase" and not ev["timeframe_checked"] and ev["planned_time_frame_missing"]
    # an empty string time frame counts as missing too (API rows without the field)
    g, _ = grade_pair({"outcome": "Hemoglobin change", "timeframe": ""}, {"measure": "Hemoglobin change", "timeFrame": ""})
    assert g != "exact"


def test_funnel_sub_reasons_for_missing_time_frame():
    from scripts.data.ctgov_funnel import version_subreason
    assert version_subreason({"grade": "unclear", "evidence": {"reason": "same outcome, time frame missing in plan"}}, []) \
        == "unclear_time_missing_in_plan"
    assert version_subreason({"grade": "paraphrase", "evidence": {"timeframe_checked": False,
                                                                  "planned_time_frame_missing": True}}, []) \
        == "paraphrase_time_missing_in_plan"


def test_old_outcome_match_needs_a_planned_time_frame():
    from scripts.data.ctgov_plan_gate import outcome_match
    plan = [{"measure": "Death", "timeFrame": None, "time_frame_missing": True}]
    assert outcome_match({"outcome": "Death", "timeframe": ""}, plan) == "title_only"


def test_strict_completion_cutoff():
    from scripts.data.ctgov_plan_gate import day
    from scripts.data.ctgov_version_match import plan_cutoff
    g = {"disclosure": "2020-06-01", "primary_completion": "2019-12-31", "primary_completion_type": "ACTUAL"}
    ok, kind = plan_cutoff(g, strict=True)
    assert kind == "primary_completion" and ok(day("2019-12-31")) and not ok(day("2020-01-15"))
    ok, kind = plan_cutoff(g)
    assert kind == "disclosure" and ok(day("2020-01-15")) and not ok(day("2020-06-01"))
    ok, kind = plan_cutoff({**g, "primary_completion_type": "ESTIMATED"}, strict=True)
    assert kind == "disclosure_no_actual_completion" and ok(day("2020-01-15"))
