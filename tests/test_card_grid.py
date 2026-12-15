"""Tests for Stage 2 synthetic card-normalization (v20) grid (`scripts/validation/card_grid.py`)."""
from __future__ import annotations

from scripts.validation import card_grid as cg


def test_card_grid_deterministic_and_complete():
    g1 = cg.build_grid()
    g2 = cg.build_grid()
    assert g1 == g2
    assert g1["n_cases"] == 160
    subgrids = {c["subgrid"] for c in g1["cases"]}
    assert subgrids == {"pico_completeness", "mechanism_and_structure"}
    assert len({c["hypothesis_text"] for c in g1["cases"]}) == 160


def test_card_grid_reference_cards_pass_v20_validator_and_scorer():
    g = cg.build_grid()
    ref = cg.verify_reference_cards(g)
    assert ref["validator_errors_count"] == 0, ref["validator_errors"]
    sc = cg.score_grid(g, ref)
    assert sc["exact_match"] == g["n_cases"], sc["failures"]
