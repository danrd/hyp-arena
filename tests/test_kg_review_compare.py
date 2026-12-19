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


def test_a_coarse_row_merges_only_rows_with_its_comparator_and_direction():
    text = ("Combination with 0.5 mM gave a significant decline across all durations in comparison with the control. "
            "Relative to the drug alone, there was a slight improvement under the combined treatment.")
    arms = [{"id": "a1", "study_id": "s1", "intervention": {"label": "control"}},
            {"id": "a2", "study_id": "s1", "intervention": {"label": "drug Z"}, "dose": "0.5 mM"},
            {"id": "a3", "study_id": "s1", "intervention": {"label": "drug Z + field 10 min"}, "dose": "0.5 mM"},
            {"id": "a4", "study_id": "s1", "intervention": {"label": "drug Z + field 20 min"}, "dose": "0.5 mM"}]
    q1, q2 = text.split(". ")[0] + ".", text.split(". ")[1]
    ref = reading([row("r1", "o2", q1, "decrease", "significant", arms=("a3", "a1"), index="a3"),
                   row("r2", "o2", q1, "decrease", "significant", arms=("a4", "a1"), index="a4"),
                   row("r3", "o2", q2, "increase", "not_tested", arms=("a3", "a2"), index="a3")], arms)
    cand = reading([row("c1", "o2", q1, "decrease", "significant", arms=("a3", "a1"), index="a3")], arms)
    rep = k.score(text, k.Reading(ref, text, "ref"), k.Reading(cand, text, "cand"))
    assert rep["paired"] == 1 and rep["merged"] == 1
    assert [m["ref"] for m in rep["merged_detail"]] == ["r2"]
    assert [m["id"] for m in rep["missed_reference_rows"]] == ["r3"]


def test_a_dose_below_one_is_a_dose_not_a_zero_control():
    rd = {"skeleton": {"arms": [{"id": "z", "study_id": "s1", "intervention": {"label": "drug"}, "dose": "0 mM"},
                                {"id": "h", "study_id": "s1", "intervention": {"label": "drug"}, "dose": "0.5 mM"}],
                       "outcomes": [], "results": []}}
    r = k.Reading(rd, TEXT, "r")
    assert r.arm_text("z") == "drug" and r.arm_text("h") == "drug 0.5 mM"


def _multi(arms, rows):
    return {"skeleton": {"studies": [{"id": "s1", "design": "animal"}], "arms": arms,
                         "outcomes": [{"id": "o1", "study_id": "s1", "name": "lifespan"}], "results": rows}}


T2 = ("In control worms, PM extended the lifespan by 10%. In contrast, this effect was not found in knockdown worms. "
      "The lifespan of mutant worms fed PM was comparable to that of mutant worms fed OP50 alone.")
S1, S2, S3 = T2.split(". ")[0] + ".", T2.split(". ")[1] + ".", T2.split(". ")[2]


def test_weak_labels_are_mapped_by_rows_quoting_the_same_passage_and_controls_onto_controls():
    ref = _multi([{"id": "a1", "study_id": "s1", "intervention": {"label": "NL2099, control RNAi (empty vector)"}},
                  {"id": "a2", "study_id": "s1", "intervention": {"label": "NL2099, control RNAi + paramylon"}, "dose": "30 mg/mL"},
                  {"id": "a3", "study_id": "s1", "intervention": {"label": "NL2099, clec-196 RNAi"}},
                  {"id": "a4", "study_id": "s1", "intervention": {"label": "NL2099, clec-196 RNAi + paramylon"}, "dose": "30 mg/mL"},
                  {"id": "a5", "study_id": "s1", "intervention": {"label": "CF1038 daf-16(mu86), OP50 alone"}},
                  {"id": "a6", "study_id": "s1", "intervention": {"label": "CF1038 daf-16(mu86), OP50 plus paramylon"}},
                  {"id": "a7", "study_id": "s1", "intervention": {"label": "TJ356 DAF-16::GFP, OP50 alone"}}],
                 [row("r1", "o1", S1, "increase", "not_tested", arms=("a2", "a1"), index="a2"),
                  row("r2", "o1", S2, "no_effect", "not_tested", arms=("a4", "a3"), index="a4"),
                  row("r3", "o1", S3, "no_effect", "not_tested", arms=("a6", "a5"), index="a6")])
    cand = _multi([{"id": "x1", "study_id": "s1", "intervention": {"label": "Control RNAi"}},
                   {"id": "x2", "study_id": "s1", "intervention": {"label": "Control RNAi + PM"}},
                   {"id": "x3", "study_id": "s1", "intervention": {"label": "clec-196 RNAi"}},
                   {"id": "x4", "study_id": "s1", "intervention": {"label": "clec-196 RNAi + PM"}},
                   {"id": "x5", "study_id": "s1", "intervention": {"label": "Δdaf-16"}},
                   {"id": "x6", "study_id": "s1", "intervention": {"label": "Δdaf-16 + PM"}}],
                  [row("c1", "o1", S1, "increase", "not_tested", arms=("x2", "x1"), index="x2"),
                   row("c2", "o1", S2, "no_effect", "not_tested", arms=("x4", "x3"), index="x4"),
                   row("c3", "o1", S3, "no_effect", "not_tested", arms=("x6", "x5"), index="x6")])
    amap = k.arm_map(k.Reading(ref, T2, "r"), k.Reading(cand, T2, "c"))
    assert {c: r for c, (r, _) in amap.items()} == {"x1": "a1", "x2": "a2", "x3": "a3", "x4": "a4", "x5": "a5", "x6": "a6"}


def test_another_comparator_for_the_same_index_arm_is_a_minor_error():
    arms = [{"id": "a1", "study_id": "s1", "intervention": {"label": "untreated control"}},
            {"id": "a2", "study_id": "s1", "intervention": {"label": "drug X"}, "dose": "50 mM"},
            {"id": "a3", "study_id": "s1", "intervention": {"label": "drug Y"}, "dose": "5 mM"}]
    ref = reading([row("r1", "o1", Q1, "increase", "significant")], arms)
    cand = reading([row("c1", "o1", Q1, "increase", "significant", arms=("a2", "a3"))], arms)
    rep = k.score(TEXT, k.Reading(ref, TEXT, "ref"), k.Reading(cand, TEXT, "cand"))
    assert rep["paired"] == 1 and rep["errors"] == {"minor:comparator_other": 1}


T3 = ("FUdR moved faster at day 2 (p = 0.02), whereas aged FUdR worms slowed down (p < 0.001). "
      "Drug X did not change Akt phosphorylation. Drug X did not stimulate LKB1 phosphorylation.")
F1, A1, L1 = T3.split(". ")[0] + ".", T3.split(". ")[1] + ".", T3.split(". ")[2]


def test_an_arm_split_by_age_maps_onto_one_arm_and_its_age_contrast_is_within_group():
    ref = _multi([{"id": "a1", "study_id": "s1", "intervention": {"label": "N2, untreated (M9 control)"}},
                  {"id": "a2", "study_id": "s1", "intervention": {"label": "N2, FUdR"}, "dose": "100 μM"}],
                 [row("r1", "o1", F1, "increase", "significant", "day 2", arms=("a2", "a1"), index="a2"),
                  dict(row("r2", "o1", F1, "decrease", "significant", "day 10 vs day 2", arms=("a2",), index="a2"),
                       comparison="within_group")])
    cand = _multi([{"id": "x1", "study_id": "s1", "intervention": {"label": "untreated N2"}},
                   {"id": "x2", "study_id": "s1", "intervention": {"label": "FUdR"}, "dose": "100 μM", "regimen": "2-day"},
                   {"id": "x3", "study_id": "s1", "intervention": {"label": "FUdR"}, "dose": "100 μM", "regimen": "10-day"}],
                  [row("c1", "o1", F1, "decrease", "significant", arms=("x3", "x2"), index="x3"),
                   row("c2", "o1", F1, "increase", "significant", arms=("x2", "x1"), index="x2")])
    rep = k.score(T3, k.Reading(ref, T3, "r"), k.Reading(cand, T3, "c"))
    assert rep["paired"] == 2 and rep["rows_with_critical_error"] == 0
    assert not any(e.startswith(("critical", "minor:comparison_type")) for e in rep["errors"])


def test_a_row_about_another_outcome_in_another_passage_does_not_cover_a_reference_row():
    arms = [{"id": "a1", "study_id": "s1", "intervention": {"label": "untreated control"}},
            {"id": "a2", "study_id": "s1", "intervention": {"label": "drug X"}}]
    outs = [{"id": "o1", "study_id": "s1", "name": "Akt phosphorylation"},
            {"id": "o2", "study_id": "s1", "name": "LKB1 phosphorylation"}]
    ref = reading([row("r1", "o1", A1, "no_effect", "not_tested"), row("r2", "o2", L1, "no_effect", "not_tested")], arms, outs)
    cand = reading([row("c1", "o1", A1, "no_effect", "not_tested")], arms, outs)
    rep = k.score(T3, k.Reading(ref, T3, "r"), k.Reading(cand, T3, "c"))
    assert rep["paired"] == 1 and rep["merged"] == 0


def test_empty_vector_spellings_share_a_token():
    assert k.arm_tokens("wild-type N2; empty-vector RNAi") & k.arm_tokens("Wild-type; empty vector RNAi L4440 control")
    assert "emptyvector" in k.arm_tokens("empty  vector") and "emptyvector" in k.arm_tokens("Empty-Vector")
    assert "daf-16" in k.arm_tokens("daf-16 mutant; empty-vector RNAi")   # gene tokens keep their hyphen


def test_empty_vector_rnai_is_a_control_label():
    for label in ("wild-type N2; empty-vector RNAi", "empty vector L4440 RNAi control", "L4440"):
        assert k.CONTROL.search(k.norm(label))
    assert not k.CONTROL.search(k.norm("daf-16 mutant; dve-1 RNAi"))


def _task_reply(text, rows):
    from hyparena.normalization.reading_evidence import fingerprint, digest
    task = dict(format="paper-task/1", paper=dict(title="Title", text_used="full_text"),
                text=text, text_hash=digest(text))
    task["task_id"] = fingerprint(task)
    return task, dict(reading(rows), task_id=task["task_id"], coverage="complete")


def test_evidence_mode_scores_whole_tokens_and_records_otherwise_unscored_rows(tmp_path):
    import json
    text = "Title\nSummary.\n\nFull text:\n" + Q1 + " Values 1 2."
    ref = REF["skeleton"]["results"][0]
    task, answer = _task_reply(text, [dict(ref, effect_reported="5% and 12"),
                                      dict(ref, id="other", quote_role="background", effect_reported="0.010")])
    _, baseline = _task_reply(text, [ref])
    for key, data in [("t", task), ("a", answer), ("b", baseline)]:
        (tmp_path / key).write_text(json.dumps(data))
    args = ["score", "--task", str(tmp_path / "t"), "--reference", str(tmp_path / "b"),
            "--candidate", str(tmp_path / "a"), "--out", str(tmp_path / "out")]
    k.main(args)
    legacy = k.load(tmp_path / "out")
    assert "evidence" not in legacy and not legacy["errors"]
    k.main(args + ["--evidence", "--md", str(tmp_path / "md")])
    rep = k.load(tmp_path / "out")
    assert rep["errors"] == {"critical:number_not_in_source": 1}
    audit = rep["evidence"]["candidate"]
    assert audit["summary"]["quotes"] == {"local": 2} and rep["candidate_rows"] == 1
    assert audit["version"] in (tmp_path / "md").read_text()
    assert Q1 not in json.dumps(audit)
    assert next(e for e in audit["entries"] if e["id"] == "other" and e["field"] == "effect_reported")[
        "status"] == "in_quote"


def test_duplicate_fragment_and_wrong_section_do_not_supply_overlap():
    text = "Title\nOnly here.\n\nFull text:\n" + Q1 + " " + Q1
    ref = REF["skeleton"]["results"][0]
    task, answer = _task_reply(text, [ref, dict(ref, id="other", quote="Only here.")])
    r = k.Reading(answer, text, "r", task=task)
    assert [row["span"] for row in r.rows] == [None, None]
    assert r.evidence["summary"]["quotes"] == {"ambiguous": 1, "outside_section": 1}
    text = "Title\nSummary.\n\nFull text:\nDrug X at 15 mM."
    task, answer = _task_reply(text, [dict(ref, quote="5 mM.", effect_reported="5")])
    cropped = k.Reading(answer, text, "r", task=task)
    assert cropped.rows[0]["span"] is None and cropped.rows[0]["absent_token"]
    assert cropped.evidence["summary"]["quotes"] == {"fragment": 1}


def test_pinned_inputs_and_no_unearned_locations():
    import pytest
    text = "Title\nSummary.\n\nFull text:\n" + Q1
    ref = REF["skeleton"]["results"][0]
    task, answer = _task_reply(text, [dict(ref, effect_reported="50 and 50")])
    r = k.Reading(answer, text, "r", task=task)
    assert "critical:number_not_in_source" not in k.score(text, r, r)["errors"]
    assert k.agree(text, r, r)["evidence"]["a"] == r.evidence
    assert next(e for e in r.evidence["entries"] if e["field"] == "dose")["status"] == "unbound"
    for bad in (dict(answer, coverage="partial"), dict(answer, task_id="other"), dict(answer, **reading([ref, ref]))):
        with pytest.raises(ValueError):
            k.Reading(bad, text, "bad", task=task)
    with pytest.raises(ValueError):
        k.Reading(answer, text, "bad", task=dict(task, text_hash="wrong"))
    with pytest.raises(ValueError):
        k.score(text, r, k.Reading(answer, text, "legacy"))
