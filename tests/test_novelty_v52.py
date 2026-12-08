"""Unit tests for Method v5.2 pure-claim relative system-gap novelty (`hyparena/novelty/novelty_v52.py`)."""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.llm.prompts import render
from hyparena.novelty.novelty_v52 import (
    SUBLEVEL_BANDS,
    SUBLEVELS_V52,
    project_v52,
    translational_gap,
    verify_and_reduce_novelty_v52,
)
from scripts.validation.novelty_v52_expanded_benchmark import make_relative_system_traps


def test_sublevel_bands_are_strictly_disjoint_and_monotone():
    """PubMed within-sublevel shift (biblio_novelty in [0, 1]) can NEVER cross a sub-level boundary."""
    prev_hi = -1.0
    for sub in SUBLEVELS_V52:
        lo, hi = SUBLEVEL_BANDS[sub]
        assert lo > prev_hi, f"band overlap at {sub}: {lo} <= {prev_hi}"
        assert hi > lo
        prev_hi = hi
    assert prev_hi == 1.0


def test_primitive_cell_and_mouse_repeats_drop_to_1a_while_human_from_cells_is_4a():
    # Primitive cell repeat: cells claim + cells established paper -> 1A (new_context), NOT 4A!
    r_cell = project_v52(
        "cells_or_ex_vivo", "cells_or_ex_vivo", "same_condition", "exact_or_partial", "established_same_level",
        biblio_novelty=0.68, n_xy=220, n_xy_rct=0,
    )
    assert r_cell["translational_gap"] == "same_level"
    assert r_cell["sublevel"] == "1A_established.exact"
    assert r_cell["main_level"] == "new_context"
    assert r_cell["novelty_score"] < 0.12

    # Primitive mouse repeat: animal claim + animal established paper -> 1A (new_context)
    r_mouse = project_v52(
        "animal_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "established_same_level",
        biblio_novelty=0.69, n_xy=180, n_xy_rct=0,
    )
    assert r_mouse["translational_gap"] == "same_level"
    assert r_mouse["sublevel"] == "1A_established.exact"

    # Human claim with ONLY cells precedent -> 2-step gap -> 4A (new_link)
    r_h_cells = project_v52(
        "human_in_vivo", "cells_or_ex_vivo", "same_condition", "exact_or_partial", "lower_level_only",
        biblio_novelty=0.85, n_xy=2, n_xy_rct=0,
    )
    assert r_h_cells["translational_gap"] == "two_steps_below"
    assert r_h_cells["sublevel"] == "4A_new_link.two_step_gap_or_distant"
    assert r_h_cells["main_level"] == "new_link"
    assert 0.75 <= r_h_cells["novelty_score"] <= 0.87

    # Human claim with animal precedent -> 1-step gap -> 3A (new_combination)
    r_h_anim = project_v52(
        "human_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "lower_level_only",
        biblio_novelty=0.90, n_xy=1, n_xy_rct=0,
    )
    assert r_h_anim["translational_gap"] == "one_step_below"
    assert r_h_anim["sublevel"] == "3A_transfer.direct"

    # Strictly monotone ordering across all 4
    assert r_cell["novelty_score"] < r_h_anim["novelty_score"] < r_h_cells["novelty_score"]


def test_metadata_guard_caps_cells_paper_claimed_as_human_in_vivo():
    papers = [
        {
            "pmid": "99000001",
            "design": "cells",
            "species": "human",
            "system": "in_vitro",
            "text": "In cultured human epithelial cells, modulator X shifted membrane potential.",
        }
    ]
    res = verify_and_reduce_novelty_v52(
        {
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "pmid": "99000001",
                "prior_system": "human_in_vivo",  # LLM error: cells paper mislabeled as human_in_vivo
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "established_same_level",
                "precedent_quote": "cultured human epithelial cells, modulator X shifted membrane potential",
            },
        },
        papers=papers,
        biblio={"n_xy": 2, "n_xy_rct": 0, "biblio_novelty": 0.85},
    )
    assert "paper_design_capped_cells" in res["guards_triggered"]
    assert res["closest_precedent"]["prior_system"] == "cells_or_ex_vivo"
    assert res["sublevel"] == "4A_new_link.two_step_gap_or_distant"


def test_within_sublevel_pubmed_ordering_respects_time_monotonicity():
    early = project_v52("human_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "lower_level_only", biblio_novelty=0.95)
    late = project_v52("human_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "lower_level_only", biblio_novelty=0.45)
    assert early["sublevel"] == late["sublevel"] == "3A_transfer.direct"
    assert early["novelty_score"] > late["novelty_score"]


def test_v6_rel_pm_prompt_renders_without_experiment():
    traps = make_relative_system_traps()
    assert len(traps) == 6
    txt = render(
        "novelty_signals",
        "v6_rel_pm",
        as_of=traps[0]["as_of"],
        claim=traps[0]["claim"],
        rationale=traps[0]["rationale"],
        papers=traps[0]["papers"],
    )
    assert "claim_system" in txt
    assert "established_same_level" in txt
    assert "PMID:91000001" in txt
    assert "Experiment:" not in txt
