"""Tests for Stage 10 synthetic controlled-edit versions grid (`scripts/validation/versions_grid.py`)."""
from __future__ import annotations

from scripts.validation import versions_grid as vg


def test_versions_grid_deterministic_and_complete():
    g1 = vg.build_grid()
    g2 = vg.build_grid()
    assert g1 == g2
    assert g1["n_cases"] == 164
    subgrids = {c["subgrid"] for c in g1["cases"]}
    assert subgrids == {"single_field_edit", "evolution_rules"}


def test_versions_grid_v5_and_evolution_rules_pass_all():
    g = vg.build_grid()
    preds = vg.evaluate_grid(g)
    sc = vg.score_grid(g, preds)
    assert sc["passed"] == g["n_cases"], sc["failures"]
