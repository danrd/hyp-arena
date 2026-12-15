"""Tests for Stage 5 synthetic evidence-synthesis grid (`scripts/validation/evidence_grid.py`)."""
from __future__ import annotations

from scripts.validation import evidence_grid as eg


def test_evidence_grid_deterministic_and_complete():
    g1 = eg.build_grid()
    g2 = eg.build_grid()
    assert g1 == g2
    assert g1["n_cases"] == 292
    subgrids = {c["subgrid"] for c in g1["cases"]}
    assert subgrids == {"core", "dedup_independence", "mixed_conflict", "rob_scaling", "legacy_class"}


def test_evidence_grid_rules_v5_passes_all_checks():
    g = eg.build_grid()
    preds = eg.evaluate_grid(g)
    sc = eg.score_grid(g, preds)
    assert sc["exact_match"] == g["n_cases"], sc["exact_failures"]
    assert sc["pairwise_checks_passed"] == sc["pairwise_checks_total"], sc["pair_failures"]
    assert sc["pairwise_checks_total"] >= 200
