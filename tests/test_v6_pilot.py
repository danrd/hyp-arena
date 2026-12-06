from collections import Counter
from itertools import combinations

import pytest

from scripts.argon import generation_tasks as generation
from scripts.calibration import judge_components as judge
from scripts.evolution.generate_sol_pilot import request_body

T = "2026-11-27"


def test_v6_scope_and_literature_policy():
    scope = "Focus on human skeletal muscle.\nFrame claims at the tissue level."
    a = generation.build_v6("a6", T, scope=scope, write=False)
    bs = generation.build_v6("bs6", T, scope=scope, write=False)
    assert bs["instructions"][:4] == a["instructions"][:4]
    assert bs["instructions"][-1] == a["instructions"][-1]
    assert "human skeletal muscle. Frame claims" in a["instructions"][0]
    assert set(a["answer_format"]["hypotheses"][0]) == {"id", "claim", "rationale", "experiment"}
    assert "card" in bs["answer_format"]["hypotheses"][0]
    assert "tools" not in request_body(bs)
    assert "Cite only" not in request_body(bs)["input"]
    assert "tools" in request_body(generation.build_v5("bs5", T, write=False))


def test_v6_novelty_points_to_existing_claims():
    card = {
        "claim_scope": "tissue", "intervention": "loading",
        "claims": [
            {"id": "c1", "statement": "a mechanism", "role": "mechanism"},
            {"id": "c2", "statement": "an outcome", "role": "outcome"},
        ],
        "new_contribution": {"known_baseline": "an established finding", "claim_ids": ["c2"]},
        "decisive_experiment": {"system": "tissue", "comparison": "A vs B", "measurement": "force",
                                "strongest_alternative": ""},
    }
    row = {"id": "BS61", "claim": "example", "rationale": "example", "experiment": "example", "card": card}
    answer = {"hypotheses": [row]}
    assert not generation._v6_format_problems("bs6", answer, 1)
    card["new_contribution"]["claim_ids"] = ["c9"]
    assert "claim_ids" in generation._v6_format_problems("bs6", answer, 1)[0]


def test_raw_judge_v4_joins_and_reconciles_190_pairs():
    ids = [f"H{i:02}" for i in range(1, 21)]
    pairs, reversed_pairs, replies = [], [], []
    for i, (a, b) in enumerate(combinations(ids, 2), 1):
        pair_id = f"P{i:03}"
        pairs.append({"pair_id": pair_id, "hypothesis_ids": [a, b]})
        reversed_pairs.append({"pair_id": pair_id, "hypothesis_ids": [b, a]})
        replies.append({"pair_id": pair_id, "criteria": {
            name: {"preferred": a if j < 3 else b, "reason": "example"}
            for j, name in enumerate(judge.CRITERIA)
        }, "tiebreak": None})
    raw = {"judgements": replies}
    with pytest.raises(ValueError, match="supply --pairs"):
        judge.aggregate_judge(raw)
    with pytest.raises(ValueError, match="P190"):
        judge.bind_judgements({"judgements": replies[:-1]}, {"pairs": pairs})
    fwd = judge.bind_judgements(raw, {"pairs": pairs})
    rev = judge.bind_judgements(raw, {"pairs": reversed_pairs})
    with pytest.raises(ValueError, match="must swap"):
        judge.reconcile_judgements(fwd, fwd)
    summary = judge.aggregate_judge(judge.reconcile_judgements(fwd, rev))
    assert (summary["n_hypotheses"], summary["n_pairs"]) == (20, 190)
    assert Counter(row["resolved_criteria"] for row in summary["pairs"]) == {4: 190}
    first = summary["pairs"][0]
    assert (first["score_a"], first["score_b"], first["sum_winner"]) == (3.0, 1.0, "H01")


def test_v7_only_changes_experiment_guidance():
    for old_arm, new_arm in (("a6", "a7"), ("bs6", "bs7")):
        v6 = generation.build_v6(old_arm, T, scope="Use human skeletal muscle.", write=False)
        v7 = generation.build_v7(new_arm, T, scope="Use human skeletal muscle.", write=False)
        assert v6["instructions"][:2] == v7["instructions"][:2]
        assert v6["instructions"][3:] == v7["instructions"][3:]
        experiment = v7["instructions"][2]
        assert "independent experimental unit" in experiment
        assert "planned sample size" in experiment
        assert "failure of the test from evidence against the claim" in experiment
        old_fields = v6["answer_format"]["hypotheses"][0]
        new_fields = v7["answer_format"]["hypotheses"][0]
        assert {k: v for k, v in old_fields.items() if k != "id"} == {
            k: v for k, v in new_fields.items() if k != "id"
        }
        assert "tools" not in request_body(v7)


def test_v8_adds_in_vivo_rigor_diversity_and_v5_card_checks():
    scope = "Target age-related loss of function."
    a8 = generation.build_v8("a8", T, scope=scope, write=False)
    bs8 = generation.build_v8("bs8", T, scope=scope, write=False)
    assert bs8["instructions"][:4] == a8["instructions"][:4]
    assert bs8["instructions"][-1] == a8["instructions"][-1]
    assert "living organism" in a8["instructions"][1]
    assert "no two may share the same organ" in a8["instructions"][1]
    assert "randomization" in a8["instructions"][2] and "blinding" in a8["instructions"][2]
    assert "MDE" in a8["instructions"][2] and "specificity check" in a8["instructions"][2]
    assert "tools" not in request_body(a8) and "tools" not in request_body(bs8)

    card = {
        "claim_scope": "older adults in vivo", "intervention": "oral small-molecule channel modulator",
        "unresolved_problem": "Age-related gait decline lacks a targeted neuromuscular conduction therapy.",
        "claims": [
            {"id": "c1", "statement": "Channel hyperactivity limits motoneuron firing", "role": "premise"},
            {"id": "c2", "statement": "Modulator restores conduction velocity", "role": "mechanism"},
            {"id": "c3", "statement": "Modulator improves gait speed in older adults", "role": "outcome"},
        ],
        "new_contribution": {"known_baseline": "Channel expression rises with age", "claim_ids": ["c2", "c3"]},
        "decisive_experiment": {
            "system": "human in vivo", "comparison": "drug vs matched placebo", "measurement": "4-m gait speed",
            "independent_unit_and_n": "individual participants, n=60 per arm",
            "randomization_and_blinding": "central 1:1 randomization, double-blind",
            "mde_justification": "80% power for 0.10 m/s MCID",
            "specificity_and_engagement_check": "compound muscle action potential + inactive enantiomer check",
            "strongest_alternative": "nonspecific arousal/practice effect",
            "null_interpretation": "if engagement holds but gait unchanged, refutes causal link",
        },
    }
    row = {"id": "BS81", "claim": "example", "rationale": "example", "experiment": "example", "card": card}
    assert not generation._v6_format_problems("bs8", {"hypotheses": [row]}, 1)
    card["decisive_experiment"]["randomization_and_blinding"] = ""
    assert "randomization_and_blinding" in generation._v6_format_problems("bs8", {"hypotheses": [row]}, 1)[0]
