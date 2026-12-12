"""Row-level comparison of full-text readings (scripts/validation/kg_review_compare.py)."""
from scripts.validation import kg_review_compare as k

TEXT = ("Drug X at 50 mM significantly extended lifespan compared with untreated worms (p < 0.01). "
        "Drug X did not change thrashing at Day 3. Thrashing fell at Day 9 in treated worms (p < 0.05). "
        "Table 1 | Day 3 | 0.04 | 0.20 | 610 vs 520 |")


def reading(rows, arms=None, outcomes=None):
    arms = arms or [{"id": "a1", "study_id": "s1", "intervention": {"label": "untreated control"}},
                    {"id": "a2", "study_id": "s1", "intervention": {"label": "drug X"}, "dose": "50 mM"}]
    outcomes = outcomes or [{"id": "o1", "study_id": "s1", "name": "lifespan"},
                            {"id": "o2", "study_id": "s1", "name": "thrashing rate"},
                            {"id": "o3", "study_id": "s1", "name": "mean survival"}]
    return {"skeleton": {"arms": arms, "outcomes": outcomes, "results": rows}}


def row(i, o, quote, direction, sig, time=None, arms=("a2", "a1"), index="a2"):
    r = {"id": i, "study_id": "s1", "outcome_id": o, "arm_ids": list(arms), "index_arm_id": index,
         "comparison": "between_groups", "direction": direction, "significance": sig, "quote": quote,
         "location": "results", "quote_role": "finding"}
    if time:
        r["time_point"] = time
    return r


Q1 = "Drug X at 50 mM significantly extended lifespan compared with untreated worms (p < 0.01)."
Q2 = "Drug X did not change thrashing at Day 3."
Q3 = "Thrashing fell at Day 9 in treated worms (p < 0.05)."
REF = reading([row("r1", "o1", Q1, "increase", "significant"),
               row("r2", "o2", Q2, "no_effect", "not_tested", "Day 3"),
               row("r3", "o2", Q3, "decrease", "significant", "Day 9")])


def run(cand_rows, cand_arms=None):
    return k.score(TEXT, k.Reading(REF, TEXT, "ref"), k.Reading(reading(cand_rows, cand_arms), TEXT, "cand"))


def test_identical_reading_is_perfect():
    rep = run(REF["skeleton"]["results"])
    assert rep["recall"] == 1.0 and rep["precision_upper"] == 1.0 and rep["rows_with_critical_error"] == 0


def test_arms_are_matched_by_label_not_by_id():
    arms = [{"id": "x9", "study_id": "s1", "intervention": {"label": "drug X"}, "dose": "50 mM"},
            {"id": "x1", "study_id": "s1", "intervention": {"label": "control"}, "dose": "0 mM"}]
    rep = run([row("c1", "o1", Q1, "increase", "significant", arms=("x9", "x1"), index="x9")], arms)
    assert rep["paired"] == 1 and rep["errors"] == {}


def test_critical_errors_are_classified():
    rep = run([row("c1", "o1", Q1, "decrease", "significant"),
               row("c2", "o2", Q3, "decrease", "not_significant", "Day 9")])
    assert rep["errors"]["critical:direction_opposite"] == 1
    assert rep["errors"]["critical:significance_flip"] == 1
    assert rep["rows_with_critical_error"] == 2


def test_reversed_contrast_is_an_error_only_when_the_direction_does_not_flip_with_it():
    wrong = run([row("c1", "o1", Q1, "increase", "significant", arms=("a1", "a2"), index="a1")])
    assert wrong["errors"] == {"critical:arms_swapped": 1}
    consistent = run([row("c1", "o1", Q1, "decrease", "significant", arms=("a1", "a2"), index="a1")])
    assert consistent["errors"] == {"minor:contrast_reversed": 1}
    null = run([row("c1", "o2", Q2, "no_effect", "not_tested", "Day 3", arms=("a1", "a2"), index="a1")])
    assert null["rows_with_critical_error"] == 0


def test_arms_are_matched_within_the_same_study():
    two = {"skeleton": {
        "studies": [{"id": "s1", "design": "cells"}, {"id": "s2", "design": "animal"}],
        "arms": [{"id": "c0", "study_id": "s1", "intervention": {"label": "control"}},
                 {"id": "c5", "study_id": "s1", "intervention": {"label": "drug X"}, "dose": "5 uM"},
                 {"id": "w0", "study_id": "s2", "intervention": {"label": "control"}},
                 {"id": "w5", "study_id": "s2", "intervention": {"label": "drug X"}, "dose": "5 uM"}],
        "outcomes": [], "results": []}}
    cand = {"skeleton": {
        "studies": [{"id": "x", "design": "animal"}, {"id": "y", "design": "cells"}],
        "arms": [{"id": "k5", "study_id": "x", "intervention": {"label": "drug X 5 uM"}},
                 {"id": "m5", "study_id": "y", "intervention": {"label": "drug X 5 uM"}}],
        "outcomes": [], "results": []}}
    amap = k.arm_map(k.Reading(two, TEXT, "r"), k.Reading(cand, TEXT, "c"))
    assert amap["k5"][0] == "w5" and amap["m5"][0] == "c5"


def test_number_absent_from_source_is_critical():
    r = row("c1", "o1", Q1, "increase", "significant")
    r["effect_reported"] = "median 17 vs 15 days"
    rep = run([r])
    assert rep["errors"]["critical:number_not_in_source"] == 1


def test_minor_conventions():
    rep = run([row("c1", "o1", Q1, "increase", None),
               row("c2", "o2", Q2, "decrease", "not_tested", "Day 3"),
               row("c3", "o2", Q3, None, "significant", "Day 9")])
    assert rep["errors"] == {"minor:direction_given_for_null": 1, "minor:direction_missing": 1,
                             "minor:significance_missing": 1}
    assert rep["rows_with_critical_error"] == 0


def test_time_point_separates_rows_and_misses_are_listed():
    rep = run([row("c1", "o2", Q3, "decrease", "significant", "Day 9")])
    assert rep["paired"] == 1 and rep["recall"] == round(1 / 3, 4)
    assert {m["id"] for m in rep["missed_reference_rows"]} == {"r1", "r2"}


def test_duplicates_and_descriptive_rows_are_not_false_positives():
    single = {"id": "c9", "study_id": "s1", "outcome_id": "o3", "arm_ids": ["a2"], "index_arm_id": "a2",
              "quote": "610 vs 520", "location": "table", "effect_reported": "610"}
    rep = run([row("c1", "o1", Q1, "increase", "significant"),
               row("c2", "o1", "Drug X at 50 mM significantly extended lifespan", "increase", "significant"),
               single])
    assert rep["duplicates"] == 1 and rep["candidate_descriptive_rows"] == 1
    assert rep["precision_upper"] == 1.0 and rep["unpaired_candidate_rows"] == []


def test_agreement_is_symmetric_and_gives_kappa():
    a = k.Reading(REF, TEXT, "a")
    rep = k.agree(TEXT, a, k.Reading(REF, TEXT, "b"))
    assert rep["share_of_a_found_by_b"] == rep["share_of_b_found_by_a"] == 1.0
    assert rep["kappa_direction"] == 1.0 and rep["critical_disagreements"] == []


def test_quotes_with_thin_spaces_are_located():
    text = "mean 14.89 ± 0.27 days"
    assert k.span(text, "mean 14.89 ± 0.27 days") == (0, len(text))
