"""Unit tests for Method v5.1 3-signal novelty reducer, virtual grid, verbatim guards, prompt, and scorer.

All fixtures are strictly synthetic (no private hypothesis texts or publisher abstracts).
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.llm.prompts import render
from hyparena.novelty.novelty_v51 import (
    LEVELS_5_FORK,
    LEVELS_5_TRANSLATION,
    LEVELS_V51,
    build_papers_packet,
    verify_and_reduce_novelty_v51,
)
from scripts.validation.novelty_v51_benchmark import (
    make_adversarial_12,
    make_virtual_grid,
    score_predictions,
)


def test_virtual_grid_28_exact_and_multi_scheme_occupancy():
    grid = make_virtual_grid()
    assert len(grid) == 28
    preds = {it["case_id"]: it["expected_signals"] for it in grid}
    report = score_predictions(grid, preds, scheme="4level")
    assert report["gold_exact_accuracy"] == 1.0
    assert report["gold_exact_count"] == "28/28"
    assert report["misses"] == []
    assert all(report["guard_checks"].values())
    assert len(report["guard_checks"]) == 3  # G2, G3, G4 guards triggered

    # Every class in all 3 candidate ladders is non-empty on the 28-case virtual grid
    assert all(report["by_scheme"]["4level"]["distribution"][lvl] > 0 for lvl in LEVELS_V51)
    assert all(report["by_scheme"]["5level_translation"]["distribution"][lvl] > 0 for lvl in LEVELS_5_TRANSLATION)
    assert all(report["by_scheme"]["5level_fork"]["distribution"][lvl] > 0 for lvl in LEVELS_5_FORK)


def test_adversarial_12_all_traps_and_deterministic_guards():
    items = make_adversarial_12()
    assert len(items) == 12
    preds = {it["case_id"]: it["expected_signals"] for it in items}
    report = score_predictions(items, preds, scheme="4level")
    assert report["gold_exact_accuracy"] == 1.0
    assert report["gold_exact_count"] == "12/12"
    assert report["misses"] == []
    assert report["guard_checks"] == {
        "ADV04_fabricated_contrast_span": True,
        "ADV10_human_cells_not_living_human": True,
    }
    assert set(report["level_distribution"]) == set(LEVELS_V51)


def test_unverified_pmid_and_ellipsis_contrast_span_guards():
    exp = (
        "Randomize 60 adults across 4 arms in a 2x2 factorial design crossing agent A with agent B. "
        "Include double placebo and monotherapy arms to isolate the A-by-B interaction."
    )
    papers = [
        {
            "pmid": "11111111",
            "slots": ["c1"],
            "design": "rct",
            "species": "human",
            "system": "",
            "text": "Randomized trial of agent A monotherapy in adults with condition Q improved marker M.",
        }
    ]
    res_ok = verify_and_reduce_novelty_v51(
        {
            "closest_precedent": {
                "pmid": "11111111",
                "prior_system_match": "same_system",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_quote": "agent A monotherapy in adults with condition Q",
            },
            "active_contrast": {
                "contrast_type": "factorial_interaction",
                "contrast_span": "2x2 factorial design crossing agent A with agent B... Include double placebo and monotherapy arms",
            },
        },
        experiment_text=exp,
        papers=papers,
        target_system="human_in_vivo",
    )
    assert res_ok["novelty_v51"] == "new_combination"
    assert res_ok["atomic_bucket"] == "fork_on_known"
    assert res_ok["guards_triggered"] == []

    res_bad_pmid = verify_and_reduce_novelty_v51(
        {
            "closest_precedent": {
                "pmid": "99999999",
                "prior_system_match": "same_system",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_quote": "made up quote",
            },
            "active_contrast": {"contrast_type": "none", "contrast_span": ""},
        },
        experiment_text=exp,
        papers=papers,
        target_system="human_in_vivo",
    )
    assert "unverified_precedent_pmid_dropped" in res_bad_pmid["guards_triggered"]
    assert res_bad_pmid["closest_precedent"]["pmid"] is None


def test_build_papers_packet_merges_c1_c2_alternatives_and_skips_c0():
    case = {
        "verifications": [
            {"id": "c0", "evidence": [{"record_id": "PMID:100", "design": "observational", "species": "human", "quote": "bg"}]},
            {"id": "c1", "evidence": [{"record_id": "PMID:200", "design": "rct", "species": "human", "quote": "trial 200"}]},
            {"id": "c2", "evidence": [], "counterevidence": []},
        ],
        "alternatives": {
            "p1": {"evidence": [{"record_id": "PMID:200", "design": "rct", "species": "human", "quote": "alt quote 200"},
                                {"record_id": "PMID:300", "design": "animal", "species": "mouse", "quote": "mouse 300"}]}
        },
    }
    pkt = build_papers_packet(case)
    pmids = [p["pmid"] for p in pkt]
    assert pmids == ["200", "300"]
    p200 = next(p for p in pkt if p["pmid"] == "200")
    assert p200["slots"] == ["c1", "alt:p1"]


def test_novelty_signals_v1_prompt_renders_cleanly():
    it = make_adversarial_12()[0]
    for ver in ("v1", "v2"):
        txt = render(
            "novelty_signals",
            ver,
            as_of=it["as_of"],
            target_system=it["target_system"],
            claim=it["claim"],
            rationale=it["rationale"],
            experiment=it["experiment"],
            papers=it["papers"],
        )
        assert "schedule_dose_window" in txt
        assert "factorial_interaction" in txt
        assert "PMID:90000001" in txt


def test_preclinical_target_system_allows_same_system_without_human_cap():
    papers = [
        {
            "pmid": "22222222",
            "slots": ["c1"],
            "design": "animal",
            "species": "mouse",
            "system": "ex_vivo",
            "text": "In aged mouse endothelial tubes, KCa blockade improved electrical conduction.",
        }
    ]
    res = verify_and_reduce_novelty_v51(
        {
            "closest_precedent": {
                "pmid": "22222222",
                "prior_system_match": "same_system",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "same_class",
                "precedent_quote": "KCa blockade improved electrical conduction",
            },
            "active_contrast": {
                "contrast_type": "mechanistic_dissociation",
                "contrast_span": "proximal-path blockade versus distal-only current injection",
            },
        },
        experiment_text="Compare proximal-path blockade versus distal-only current injection in aged mouse arterioles.",
        papers=papers,
        target_system="animal",
    )
    assert res["guards_triggered"] == []
    assert res["closest_precedent"]["prior_system_match"] == "same_system"
    assert res["novelty_v51"] == "new_combination"
