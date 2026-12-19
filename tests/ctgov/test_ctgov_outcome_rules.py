"""Deterministic outcome rules (synthetic titles only)."""
from scripts.data.ctgov_outcome_rules import anchor_conflict, compare, time_points, timeframe_relation
from scripts.data.ctgov_version_match import grade_version


def verdict(t, tf, p, ptf, missing=False):
    r = compare({"outcome": t, "timeframe": tf}, {"measure": p, "timeFrame": ptf, "time_frame_missing": missing})
    return r["verdict"], r["reason"]


def test_same_words_after_documented_rewrites_are_accepted():
    assert verdict("Change From Baseline in Score Q (SQ) at Week 12", "Baseline through Week 12",
                   "Absolute change in SQ", "From Baseline to Week 12")[0] == "accept"
    assert verdict("Haemoglobin Q", "Week 24", "Hemoglobin Q", "24 weeks")[0] == "accept"
    assert verdict("Number of Participants Who Achieved Remission Q", "Week 8",
                   "Proportion of patients achieving remission Q", "8 weeks")[0] == "accept"
    assert verdict("6-Minute Walk Distance", "Week 12", "Six-minute walk distance", "12 weeks")[0] == "accept"
    assert verdict("Number of Participants With 4-week Continuous Abstinence", "Weeks 9 through 12",
                   "The primary endpoint is the 4-week continuous abstinence rate for Weeks 9-12.", "9-12 weeks")[0] == \
        "accept"


def test_stated_differences_are_mismatches():
    assert verdict("Number of Participants With ACR20 Response", "Week 24", "ACR50 response", "Week 24") == \
        ("mismatch", "numbered_identifier")
    # a duration that defines the measure (point prevalence window) is part of it, not a time point
    assert verdict("7-day point prevalence of Q", "6 months", "30-day point prevalence of Q", "6 months") == \
        ("mismatch", "number")
    assert verdict("Responders Q", "Week 12", "Change in score Q", "Baseline, Week 12") == ("mismatch", "kind_of_measure")
    assert verdict("Participants with >= 50% reduction in Q", "Week 12", "Participants with >= 30% reduction in Q",
                   "Week 12")[0] == "mismatch"
    assert verdict("Increase in Q", "Week 4", "Decrease in Q", "Week 4") == ("mismatch", "direction")
    assert verdict("Score Q", "Week 12", "Score Q", "Week 24") == ("mismatch", "time_point")


def test_details_on_one_side_need_a_semantic_check():
    assert verdict("Percent Change From Baseline in Q at Week 12", "Baseline and Week 12", "Change in Q",
                   "12 weeks") == ("semantic_check", "percent_vs_change_one_side")
    assert verdict("Change in Score Q", "Week 26", "Score Q", "Weeks 1, 2, 4, 13 and 26")[1] == \
        "change_without_baseline_in_plan_one_side"
    assert verdict("Number of Participants With Pain Q", "Week 12", "Pain score Q", "12 weeks")[0] == "semantic_check"
    assert verdict("Median Score Q", "Week 8", "Mean score Q", "Week 8")[0] == "semantic_check"
    assert verdict("Score Q in Adults", "Week 8", "Score Q", "Week 8")[1] == "target_adds_words"


def test_missing_planned_time_frame_is_a_data_gap_never_a_match():
    assert verdict("Score Q", "Week 8", "Score Q", None, missing=True) == ("data_gap", "plan_time_frame_missing")


def test_time_frame_ranges_baseline_and_bracket_detail():
    assert time_points("Weeks 9 through 12") == time_points("9-12 weeks") == {63.0, 84.0}
    assert timeframe_relation("Baseline and Week 12", "12 weeks")[0] == "equivalent"
    assert timeframe_relation("Through study completion.", "through study completion (one year)")[0] == "same"
    assert timeframe_relation("Through completion (two years)", "through completion (one year)")[0] != "same"


def test_rules_only_with_the_flag_and_meaning_check_downgrades_exact_normalized():
    t = {"outcome": "Percent Change in Q Level", "timeframe": "Week 12"}
    plan = [{"measure": "Change in Q", "timeFrame": "Week 12"}]
    assert grade_version(t, plan)[0] == "exact_normalized"          # canonical titles drop percent/change/level
    g, ev = grade_version(t, plan, rules=True)
    assert g == "unclear" and ev["reason"].startswith("meaning check")
    t2 = {"outcome": "Number of Participants Who Achieved Remission Q", "timeframe": "Week 8"}
    plan2 = [{"measure": "Proportion of patients achieving remission Q and stable dose", "timeFrame": "8 weeks"},
             {"measure": "Remission Q", "timeFrame": "Week 8"}]
    assert grade_version(t2, plan2, rules=True)[0] in ("exact_normalized", "exact_rule")


def test_rate_of_participants_and_comparisons_written_out():
    assert verdict("Proportion of Patients Alive and Progression-free at 6 Months", "6 months",
                   "Rate of patients alive and progression free at 6 months", "6 months")[0] == "accept"
    assert verdict("Participants With At-least a 2-Point Improvement in Q", "Day 14",
                   "Participants with at least a 2 point improvement in Q", "Day 14")[0] == "accept"
    assert verdict("Participants with titer >= 4-fold rise", "Week 16",
                   "Participants with titer greater than or equal to 4-fold rise", "Week 16")[0] == "accept"


def test_hours_and_days_are_not_merged_by_an_absolute_tolerance():
    assert verdict("PONV During the First 24 Hours", "24 hours", "PONV during the first 48 hours", "48 hours")[0] == \
        "mismatch"
    assert timeframe_relation("Day 1", "Day 2")[0] != "equivalent"
    assert timeframe_relation("Day 1", "24 hours")[0] == "equivalent"
    t = {"outcome": "Score Q", "timeframe": "24 hours"}
    assert grade_version(t, [{"measure": "Score Q", "timeFrame": "48 hours"}])[0] in ("exact_normalized", "paraphrase")
    assert grade_version(t, [{"measure": "Score Q", "timeFrame": "48 hours"}], rules=True)[0] not in \
        ("exact", "exact_normalized", "exact_rule", "paraphrase")


def test_before_and_after_the_same_event_are_not_the_same_time_frame():
    r = compare({"outcome": "Insomnia Severity Index (ISI)", "timeframe": "Change from Baseline to 7-14 days after surgery"},
                      {"measure": "Insomnia Severity Index (ISI)", "timeFrame": "7-14 days before scheduled surgery"})
    assert r["timeframe_relation"] == "differs" and r["verdict"] != "accept"
    assert anchor_conflict("2 hours post-dose", "2 hours pre-dose")
    assert not anchor_conflict("Baseline to 12 weeks after randomization", "12 weeks post randomization")
    assert not anchor_conflict("Up to 3 months after hospital discharge", "Up to 3 months after hospital discharge")


def test_time_frames_counted_from_different_events_differ():
    assert anchor_conflict("Change from Baseline to 7-14 days after surgery", "7-14 days after hospital discharge")
    assert not anchor_conflict("Day 1 to Day 14 after each vaccination", "Day 1 to Day 14 post vaccination")
    assert not anchor_conflict("12 weeks after the last dose of study drug", "12 weeks after the last actual dose")
    assert not anchor_conflict("6 months post-randomization", "6 months after randomisation")


def test_baseline_reference_and_score_word():
    r = compare({"outcome": "Change in HbA1c From Baseline", "timeframe": "Week 24"},
                {"measure": "Change in glycosylated hemoglobin (HbA1c)", "timeFrame": "Week 24"})
    assert r["verdict"] == "accept" and "change_reference_baseline" in r["rules"]
    r = compare({"outcome": "Change From Baseline (BL) in Glycosylated Hemoglobin (HbA1c) at Week 52", "timeframe": "Baseline, Week 52"},
                {"measure": "HbA1c change from baseline", "timeFrame": "52 weeks"})
    assert r["verdict"] == "accept"
    r = compare({"outcome": "Short Physical Performance Battery (SPPB) Score", "timeframe": "12 months"},
                {"measure": "SPPB", "timeFrame": "12 months"})
    assert r["verdict"] == "accept" and "score_word" in r["rules"]
    # a value at baseline is not a change, and not the outcome
    r = compare({"outcome": "Depression at Baseline", "timeframe": "Baseline"}, {"measure": "Depression", "timeFrame": "12 weeks"})
    assert r["verdict"] != "accept"
    # a change on one side only stays a meaning check
    r = compare({"outcome": "Change in Flow Mediated Dilation From Baseline", "timeframe": "12 weeks"},
                {"measure": "Flow mediated dilation", "timeFrame": "12 weeks"})
    assert r["verdict"] != "accept"


def test_numbered_instrument_versions_and_planned_change_reported_as_level():
    r = compare({"outcome": "Average Contact Lens Dry Eye Questionnaire (CLDEQ-8) Score", "timeframe": "6 months"},
                {"measure": "Contact Lens Dry Eye Questionnaire (CLDEQ-4)", "timeFrame": "6 months"})
    assert r["verdict"] != "accept"
    r = compare({"outcome": "Fatigue Score at 6 Months", "timeframe": "6 months"},
                {"measure": "Changes in fatigue", "timeFrame": "Baseline and 6 months"})
    assert r["verdict"] != "accept" and "change_in_plan_value_in_results_one_side" in r["flags"]
    r = compare({"outcome": "Patient Health Questionnaire (PHQ-9) Score", "timeframe": "12 weeks"},
                {"measure": "PHQ-9", "timeFrame": "12 weeks"})
    assert r["verdict"] == "accept"


def test_acronym_numbers_the_long_form_already_spells():
    for t, p in [("First Progression Free Survival (PFS1)", "First Progression free survival"),
                 ("Change From Baseline in Serum Androstenedione at Week 4", "Change from Baseline in Serum Androstenedione (A4) at Week 4"),
                 ("Depressive Symptoms (CES-D Score)", "Depressive Symptoms (CES-D-Score)")]:
        r = compare({"outcome": t, "timeframe": "Week 4"}, {"measure": p, "timeFrame": "Week 4"})
        assert r["verdict"] == "accept", (t, r)


def test_defining_durations_and_baseline_anchor():
    r = compare({"outcome": "Time to 12 Weeks Stable Response Q", "timeframe": "From Entry through Week 12"},
                {"measure": "Time to stable response Q", "timeFrame": "Measured through Week 12"})
    assert r["verdict"] != "accept"
    assert title_times_points("Abstinence sustained for 8 weeks") == []
    assert anchor_conflict("12 weeks after baseline", "12 weeks after last injection")
    assert not anchor_conflict("12 weeks after baseline", "12 weeks after baseline visit")


def title_times_points(s):
    from scripts.data.ctgov_outcome_rules import title_times
    return title_times(s)[0]


def test_results_description_settles_a_planned_change_reported_by_name():
    t = {"outcome": "Score Q at Week 12", "timeframe": "Week 12"}
    p = {"measure": "Change in Score Q", "timeFrame": "Baseline and Week 12"}
    assert compare(t, p)["verdict"] != "accept"
    said = {**t, "results_description": "Change from baseline in Score Q was calculated as the Week 12 value minus baseline."}
    r = compare(said, p)
    assert r["verdict"] == "accept" and "results_description_change" in r["rules"]
    pct = {**t, "results_description": "Percent change from baseline in Score Q."}
    assert compare(pct, p)["verdict"] != "accept"
    level = {**t, "results_description": "Score Q measured at Week 12; higher scores mean worse outcome."}
    assert compare(level, p)["verdict"] != "accept"


def test_target_description_is_taken_only_from_a_unique_results_measure():
    from scripts.data.ctgov_version_match import with_description
    t = {"outcome": "Score Q", "timeframe": "Week 12"}
    ms = [{"title": "Score Q", "timeFrame": "Week 12", "description": "change from baseline"},
          {"title": "Score Q", "timeFrame": "Week 24", "description": "value"}]
    assert with_description(t, ms)["results_description"] == "change from baseline"
    assert "results_description" not in with_description(t, ms + [{"title": "score q", "timeFrame": "week 12", "description": "x"}])


def test_results_description_by_subtraction_and_explicit_value():
    t = {"outcome": "Score Q", "timeframe": "Week 4"}
    p = {"measure": "Change in Score Q", "timeFrame": "Baseline and Week 4"}
    for d in ("The change in Q total score is the score at week 4 minus the score at baseline.",
              "The change was determined by subtracting the total score at baseline from the score at week 4."):
        assert compare({**t, "results_description": d}, p)["verdict"] == "accept", d
    r = compare({**t, "results_description": "Absolute values, not change scores."}, p)
    assert r["verdict"] == "mismatch" and r["reason"] == "results_description_value_not_change"


def test_visit_audit_preserves_window_verdict_and_missingness():
    from scripts.data.ctgov_outcome_rules import audit_visit

    target = {"outcome": "Score Q", "timeframe": "Week 12"}
    planned = {"measure": "Score Q", "timeFrame": "Week 11"}
    report = audit_visit(target, planned)
    assert report["window"] == compare(target, planned)
    assert not report["scoring_eligible"] and report["visit"] == "different_number"
    planned["timeFrame"] = "Неделя 12"
    assert audit_visit(target, planned)["visit"] == "same_visit"
    planned["time_frame_missing"] = True
    assert audit_visit(target, planned)["visit"] == "review"
    planned.update(timeFrame="Day 84", time_frame_missing=False)
    assert audit_visit(target, planned)["visit"] == "review"
    planned.update(timeFrame="Week 12", measure="Different endpoint")
    report = audit_visit(target, planned)
    assert report["visit"] == "same_visit" and report["window"]["verdict"] != "accept"
