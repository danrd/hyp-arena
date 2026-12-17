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


def test_aspid_rank_v5_uses_continuous_n_score_and_preserves_legacy_ordinal():
    from hyparena.scoring import aspid_v3

    base_v5 = {"P": 0.6, "scope": "organ", "I": 0.7, "headroom_I": 0.8, "adequacy": "direct_partial", "gate": "pass"}
    base_ext = {"chain_state": 0.4, "feasibility": 0.6}

    # With continuous N_score: two hypotheses both in `new_combination` (gap=2) are cleanly separated by within-step PubMed shift
    r_v52 = aspid_v3.rank_v5(
        {
            "H_crowded": (base_v5, {**base_ext, "N": "new_combination", "N_score": 0.36}),
            "H_rare": (base_v5, {**base_ext, "N": "new_combination", "N_score": 0.49}),
            "H_repeat": (base_v5, {**base_ext, "N": "new_context", "N_score": 0.08}),
        },
        "frontier",
        K=2000,
        seed=0,
    )
    assert r_v52 is not None
    assert r_v52.expected["H_rare"] > r_v52.expected["H_crowded"] > r_v52.expected["H_repeat"]

    # Legacy mode (no N_score): exact ordinal behavior preserved
    r_legacy = aspid_v3.rank_v5(
        {
            "H_comb": (base_v5, {**base_ext, "N": "new_combination"}),
            "H_ctx": (base_v5, {**base_ext, "N": "new_context"}),
        },
        "frontier",
        K=2000,
        seed=0,
    )
    assert r_legacy is not None
    assert r_legacy.expected["H_comb"] > r_legacy.expected["H_ctx"]


def test_assess_novelty_v52_end_to_end_with_mock_client():
    import json
    from hyparena.novelty.novelty_v52 import assess_novelty_v52

    captured_prompts: list[str] = []

    class _FakeResp:
        def __init__(self, text: str):
            self.text = text
            self.model = "mock-model"
            self.family = "mock"
            self.tokens_in = 100
            self.tokens_out = 50
            self.seconds = 0.01

    class _FakeClient:
        def call(self, prompt: str, **kwargs):
            captured_prompts.append(prompt)
            return _FakeResp(
                json.dumps(
                    {
                        "claim_system": "human_in_vivo",
                        "closest_precedent": {
                            "pmid": "92000001",
                            "prior_system": "animal_in_vivo",
                            "prior_condition_match": "same_condition",
                            "prior_factor_match": "exact_or_partial",
                            "precedent_maturity": "lower_level_only",
                            "precedent_quote": "In aged diabetic pigs, activator K accelerated gastric emptying",
                        },
                        "canonical_query": {"intervention_term": "activator K", "condition_term": "gastroparesis"},
                        "rationale_brief": "Animal-only precedent for human clinical claim.",
                    }
                )
            )

    cvs = [
        {
            "id": "c1",
            "evidence": [
                {
                    "record_id": "PMID:92000001",
                    "design": "animal",
                    "species": "pig",
                    "quote": "In aged diabetic pigs, activator K accelerated gastric emptying versus vehicle.",
                }
            ],
            "counterevidence": [],
        }
    ]
    res = assess_novelty_v52(
        _FakeClient(),
        {"claim_plain": "In older adults with diabetic gastroparesis, oral activator K accelerates gastric emptying."},
        cvs,
        as_of="2026-11-27",
        biblio_fn=lambda x, y, as_of=None: {"status": "ok", "n_xy": 1, "n_xy_rct": 0, "biblio_novelty": 0.90},
    )
    assert len(captured_prompts) == 1
    assert "Experiment:" not in captured_prompts[0]
    assert res["total_gap"] == 2
    assert res["main_level"] == "new_combination"
    assert res["biblio"]["n_xy"] == 1
    assert "system +1" in res["gap_summary"]
    assert res["guards_triggered"] == []


def test_registry_precedent_with_and_without_posted_results_and_thin_packet():
    """Pre-cutoff registry results posting without PMID (e.g. NCT05660538) is a valid precedent;
    a pre-cutoff interventional Phase 2/3 protocol without posted results is admitted as an early
    'already asked' precedent (capped to early_same_level), whereas own NCT ID, Phase 1/PK stubs,
    and observational protocols without results are rejected. Empty/thin packets (<3 papers) with
    total_gap=5 flag `thin_packet=True`."""
    papers = [
        {
            "source_id": "A-NCT05660538",
            "registry_id": "NCT05660538",
            "source_type": "registry",
            "has_results": True,
            "design": "rct",
            "species": "human",
            "system": "human",
            "text": "Phase 2 trial of suzetrigine (VX-548) vs pregabalin in diabetic peripheral neuropathy; results posted 2025-07-01.",
        },
        {
            "source_id": "NCT09999999",
            "source_type": "registry",
            "has_results": False,
            "phase": "PHASE2",
            "design": "rct",
            "species": "human",
            "system": "human",
            "text": "Ongoing Phase 2 registered protocol of suzetrigine in diabetic peripheral neuropathy without posted results.",
        },
        {
            "source_id": "NCT08888888",
            "source_type": "registry",
            "has_results": False,
            "phase": "PHASE1",
            "design": "rct",
            "species": "human",
            "system": "human",
            "text": "Phase 1 dose-escalation pharmacokinetic safety study of suzetrigine in healthy adults.",
        },
    ]
    res_ok = verify_and_reduce_novelty_v52(
        {
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "pmid": "NCT05660538",
                "prior_system": "human_in_vivo",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "early_same_level",
                "precedent_quote": "Phase 2 trial of suzetrigine (VX-548) vs pregabalin in diabetic peripheral neuropathy",
            },
        },
        papers=papers,
        biblio={"n_xy": 5, "n_xy_rct": 0, "biblio_novelty": 0.8031},
    )
    assert res_ok["guards_triggered"] == []
    assert res_ok["closest_precedent"]["pmid"] is None
    assert res_ok["closest_precedent"]["source_id"] == "NCT05660538"
    assert res_ok["closest_precedent"]["source_type"] == "registry"
    assert res_ok["total_gap"] == 1
    assert res_ok["main_level"] == "analog"
    assert res_ok["thin_packet"] is False
    assert 0.167 <= res_ok["novelty_score"] <= 0.327

    # Interventional Phase 2 protocol without posted results -> admitted as 'already asked' precedent, maturity capped to early_same_level
    res_unposted_p2 = verify_and_reduce_novelty_v52(
        {
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "source_id": "NCT09999999",
                "prior_system": "human_in_vivo",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "established_same_level",
                "precedent_quote": "Ongoing Phase 2 registered protocol of suzetrigine in diabetic peripheral neuropathy",
            },
        },
        papers=papers,
        biblio={"n_xy": 5, "n_xy_rct": 0, "biblio_novelty": 0.8031},
    )
    assert "registry_unposted_precedent_admitted" in res_unposted_p2["guards_triggered"]
    assert "registry_unposted_maturity_capped" in res_unposted_p2["guards_triggered"]
    assert res_unposted_p2["closest_precedent"]["source_id"] == "NCT09999999"
    assert res_unposted_p2["closest_precedent"]["precedent_maturity"] == "early_same_level"
    assert res_unposted_p2["total_gap"] == 1

    # Self-NCT excluded so a trial never lowers its own novelty
    res_self = verify_and_reduce_novelty_v52(
        {
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "source_id": "NCT09999999",
                "prior_system": "human_in_vivo",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "early_same_level",
                "precedent_quote": "Ongoing Phase 2 registered protocol of suzetrigine in diabetic peripheral neuropathy",
            },
        },
        papers=papers,
        biblio={"n_xy": 5, "n_xy_rct": 0, "biblio_novelty": 0.8031},
        exclude_source_ids={"NCT09999999"},
    )
    assert "self_registry_precedent_dropped" in res_self["guards_triggered"]
    assert res_self["closest_precedent"]["source_id"] is None
    assert res_self["total_gap"] == 5
    # Only 2 non-excluded papers remain (< 3) -> thin_packet flagged
    assert res_self["thin_packet"] is True
    assert "thin_literature_packet" in res_self["guards_triggered"]
    assert res_self["novelty_confidence"] == "low_thin_packet"

    # Phase 1 / PK study without posted results is still dropped
    res_p1 = verify_and_reduce_novelty_v52(
        {
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "source_id": "NCT08888888",
                "prior_system": "human_in_vivo",
                "prior_condition_match": "healthy_or_unrelated",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "early_same_level",
                "precedent_quote": "Phase 1 dose-escalation pharmacokinetic safety study",
            },
        },
        papers=papers,
        biblio={"n_xy": 5, "n_xy_rct": 0, "biblio_novelty": 0.8031},
    )
    assert "registry_phase1_without_results_dropped" in res_p1["guards_triggered"]
    assert res_p1["closest_precedent"]["source_id"] is None
    assert res_p1["total_gap"] == 5
    assert res_p1["thin_packet"] is False  # 3 papers were checked

    prompt_txt = render(
        "novelty_signals",
        "v6_rel_pm",
        as_of="2026-11-27",
        claim="Suzetrigine reduces pain in diabetic neuropathy.",
        rationale="Selective NaV1.8 block.",
        papers=[{"source_id": "NCT05660538", "source_type": "registry", "slots": ["c2"], "design": "rct", "species": "human", "text": "Phase 2 posted results."}],
    )
    assert "- NCT05660538 [" in prompt_txt
    assert "PMID:NCT05660538" not in prompt_txt


def test_live_packet_preserves_registry_metadata_and_unposted_trials():
    """Б2 regression: `novelty_v51.build_papers_packet` and `novelty_v52._packet_from_live` must preserve
    `source_id`, `source_type`, `has_results`, `phase`, `study_type` so pre-cutoff unposted interventional
    Phase 2/3 trials actually reach `verify_and_reduce_novelty_v52` in the live pipeline."""
    from hyparena.novelty.novelty_v51 import build_papers_packet
    from hyparena.novelty.novelty_v52 import _packet_from_live

    # 1. build_papers_packet preserves registry metadata from verification records
    pkt_ver = build_papers_packet({
        "verifications": [{
            "id": "c1",
            "evidence": [{
                "record_id": "NCT07777777",
                "has_results": False,
                "phase": ["PHASE2"],
                "study_type": "INTERVENTIONAL",
                "design": "rct",
                "species": "human",
                "quote": "Phase 2 randomized trial of Drug Z in sarcopenia.",
            }],
            "counterevidence": [],
        }]
    })
    assert len(pkt_ver) == 1
    assert pkt_ver[0]["source_id"] == "NCT07777777"
    assert pkt_ver[0]["source_type"] == "registry"
    assert pkt_ver[0]["has_results"] is False
    assert pkt_ver[0]["phase"] == ["PHASE2"]
    assert pkt_ver[0]["study_type"] == "INTERVENTIONAL"

    # 2. _packet_from_live ingests `unposted_trials` from external_sources and triggers real guards end-to-end
    live_pkt = _packet_from_live(
        cvs=[],
        unposted_trials=[
            {
                "nct_id": "NCT05550001",
                "brief_title": "Phase 2 study of Drug Z in older adults with sarcopenia",
                "conditions": ["Sarcopenia"],
                "phase": ["PHASE2"],
                "study_type": "INTERVENTIONAL",
                "has_results": False,
                "summary": "INTERVENTIONAL PHASE2 (COMPLETED, no posted results)",
            },
            {
                "nct_id": "NCT05550002",
                "brief_title": "Phase 1 pharmacokinetic safety study of Drug Z",
                "conditions": ["Healthy"],
                "phase": ["PHASE1"],
                "study_type": "INTERVENTIONAL",
                "has_results": False,
                "summary": "INTERVENTIONAL PHASE1 (COMPLETED, no posted results)",
            },
        ],
    )
    res_p2 = verify_and_reduce_novelty_v52(
        {
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "source_id": "NCT05550001",
                "prior_system": "human_in_vivo",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "established_same_level",
                "precedent_quote": "Phase 2 study of Drug Z in older adults with sarcopenia",
            },
        },
        papers=live_pkt,
    )
    assert "registry_unposted_precedent_admitted" in res_p2["guards_triggered"]
    assert "registry_unposted_maturity_capped" in res_p2["guards_triggered"]
    assert res_p2["total_gap"] == 1

    res_p1 = verify_and_reduce_novelty_v52(
        {
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "source_id": "NCT05550002",
                "prior_system": "human_in_vivo",
                "prior_condition_match": "healthy_or_unrelated",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "early_same_level",
                "precedent_quote": "Phase 1 pharmacokinetic safety study of Drug Z",
            },
        },
        papers=live_pkt,
    )
    assert "registry_phase1_without_results_dropped" in res_p1["guards_triggered"]
    assert res_p1["total_gap"] == 5
