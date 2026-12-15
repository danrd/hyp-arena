"""Tests for Stage 7 synthetic experiment adequacy & threats grid (`scripts/validation/experiment_grid.py`)."""
from __future__ import annotations

from scripts.validation import experiment_grid as xg


def test_experiment_grid_deterministic_and_covers_all_adequacy_levels():
    g1 = xg.build_grid()
    g2 = xg.build_grid()
    assert g1 == g2
    assert g1["n_cases"] == 316
    levels = {c["expected"]["adequacy"] for c in g1["cases"]}
    assert levels == {"flawed", "indirect_animal", "indirect_human_proxy", "direct_partial", "direct_rigorous"}
    assert all(c["hypothesis_text"].strip() for c in g1["cases"])


def test_experiment_grid_rules_v5_passes_all_cases():
    g = xg.build_grid()
    preds = xg.evaluate_grid(g)
    sc = xg.score_grid(g, preds)
    assert sc["full_exact"] == g["n_cases"], sc["failures"]
