"""Unit tests for Method v5.2 unified `total_gap` (`0..5`) novelty (`hyparena/novelty/novelty_v52.py`)."""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.llm.prompts import render
from hyparena.novelty.novelty_v52 import (
    GAP_BANDS,
    project_v52,
    verify_and_reduce_novelty_v52,
)
from scripts.validation.novelty_v52_expanded_benchmark import make_relative_system_traps


def test_gap_bands_are_strictly_disjoint_and_monotone():
    """PubMed within-step shift (`biblio_novelty` in `[0, 1]`) can NEVER cross an integer `total_gap` boundary."""
    prev_hi = -1.0
    for g in range(6):
        lo, hi = GAP_BANDS[g]
        assert lo > prev_hi, f"band overlap at gap={g}: {lo} <= {prev_hi}"
        assert hi > lo
        prev_hi = hi
    assert prev_hi == 1.0


def test_all_25_combinations_covered_and_no_precedent_strictly_highest():
    """Exhaustively enumerate all 24 precedent-bearing `(sys, cond, fac, mat)` combinations + 1 `no_precedent`."""
    r_none = project_v52("human_in_vivo", "none", "none", "none", "none", biblio_novelty=0.0)
    assert r_none["total_gap"] == 5
    assert r_none["main_level"] == "new_link"

    n_checked = 0
    seen_gaps: set[int] = set()
    # 12 combinations at gap_system == 0 (human<-human) with mat in {established, early}
    for cond in ("same_condition", "same_organ_adjacent", "healthy_or_unrelated"):
        for fac in ("exact_or_partial", "same_class"):
            for mat in ("established_same_level", "early_same_level"):
                r = project_v52("human_in_vivo", "human_in_vivo", cond, fac, mat, biblio_novelty=1.0)
                assert 0 <= r["total_gap"] <= 4
                assert r["novelty_score"] < r_none["novelty_score"]
                seen_gaps.add(r["total_gap"])
                n_checked += 1

    # 12 combinations at gap_system in {1, 2} (human<-animal, human<-cells) where mat is lower_level_only
    for ps in ("animal_in_vivo", "cells_or_ex_vivo"):
        for cond in ("same_condition", "same_organ_adjacent", "healthy_or_unrelated"):
            for fac in ("exact_or_partial", "same_class"):
                r = project_v52("human_in_vivo", ps, cond, fac, "lower_level_only", biblio_novelty=1.0)
                assert 2 <= r["total_gap"] <= 4
                assert r["novelty_score"] < r_none["novelty_score"]
                seen_gaps.add(r["total_gap"])
                n_checked += 1

    assert n_checked == 24
    assert seen_gaps == {0, 1, 2, 3, 4}


def test_primitive_cell_and_mouse_repeats_score_gap0_while_human_from_cells_is_gap3_or_4():
    r_cell = project_v52(
        "cells_or_ex_vivo", "cells_or_ex_vivo", "same_condition", "exact_or_partial", "established_same_level",
        biblio_novelty=0.68, n_xy=220, n_xy_rct=0,
    )
    assert r_cell["total_gap"] == 0
    assert r_cell["main_level"] == "new_context"
    assert r_cell["gap_vector"] == {"system": 0, "condition": 0, "factor": 0, "maturity": 0}

    r_mouse = project_v52(
        "animal_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "established_same_level",
        biblio_novelty=0.69, n_xy=180, n_xy_rct=0,
    )
    assert r_mouse["total_gap"] == 0
    assert r_mouse["main_level"] == "new_context"

    r_h_anim = project_v52(
        "human_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "lower_level_only",
        biblio_novelty=0.90, n_xy=1, n_xy_rct=0,
    )
    assert r_h_anim["total_gap"] == 2
    assert r_h_anim["main_level"] == "new_combination"

    r_h_cells = project_v52(
        "human_in_vivo", "cells_or_ex_vivo", "same_condition", "exact_or_partial", "lower_level_only",
        biblio_novelty=0.85, n_xy=2, n_xy_rct=0,
    )
    assert r_h_cells["total_gap"] == 3
    assert "system +2" in r_h_cells["gap_summary"]

    r_none = project_v52("cells_or_ex_vivo", "none", "none", "none", "none", biblio_novelty=1.0)
    assert r_none["total_gap"] == 5

    assert r_cell["novelty_score"] < r_h_anim["novelty_score"] < r_h_cells["novelty_score"] < r_none["novelty_score"]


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
                "prior_system": "human_in_vivo",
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
    assert res["total_gap"] == 3


def test_within_step_pubmed_ordering_respects_time_monotonicity():
    early = project_v52("human_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "lower_level_only", biblio_novelty=0.95)
    late = project_v52("human_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "lower_level_only", biblio_novelty=0.45)
    assert early["total_gap"] == late["total_gap"] == 2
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
