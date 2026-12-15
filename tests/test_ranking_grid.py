"""Tests for Stage 9 synthetic ASPID ranking pool-invariance grid (`scripts/validation/ranking_grid.py`)."""
from __future__ import annotations

from scripts.validation import ranking_grid as rg


def test_ranking_grid_deterministic_and_complete():
    g1 = rg.build_grid()
    g2 = rg.build_grid()
    assert g1 == g2
    assert g1["n_cases"] == 60
    fams = {c["family"] for c in g1["cases"]}
    assert fams == {
        "permutation",
        "dominated_distractors",
        "non_dominated_additions",
        "strict_dominance",
        "gate_and_missing",
    }


def test_ranking_grid_aspid_v5_passes_all_invariance_checks():
    g = rg.build_grid()
    preds = rg.evaluate_grid(g, K=1500, seed=42)
    sc = rg.score_grid(g, preds)
    assert sc["cases_passed"] == g["n_cases"], sc["failures"]
