"""Synthetic checks for the per-candidate novelty reduction (min-gap rule with tie-break)."""
from __future__ import annotations

from hyparena.novelty.novelty_candidates import expected_from_axes, reduce_candidates

PAPERS = [
    {"pmid": "NCT1", "source_id": "NCT1", "source_type": "registry", "has_results": True, "design": "rct",
     "system": "human_in_vivo", "text": "Drug A versus placebo in heart failure, phase 3."},
    {"pmid": "NCT2", "source_id": "NCT2", "source_type": "registry", "has_results": True, "design": "rct",
     "system": "human_in_vivo", "text": "Drug B (same class as A) versus placebo in type 2 diabetes, phase 3."},
    {"pmid": "NCT3", "source_id": "NCT3", "source_type": "registry", "has_results": True, "design": "rct",
     "system": "human_in_vivo", "text": "Unrelated drug Z in osteoporosis."},
]


def _cand(pmid, cond, fac, mat="established_same_level"):
    return {"pmid": pmid, "prior_system": "human_in_vivo", "prior_condition_match": cond,
            "prior_factor_match": fac, "precedent_maturity": mat, "precedent_quote": ""}


def _raw(*cands):
    return {"claim_system": "human_in_vivo", "candidates": list(cands)}


def test_smallest_gap_wins_regardless_of_order():
    raw = _raw(_cand("NCT1", "healthy_or_unrelated", "exact_or_partial"), _cand("NCT2", "same_condition", "same_class"))
    red = reduce_candidates(raw, papers=PAPERS)
    assert red["closest_precedent"]["source_id"] == "NCT2" and red["total_gap"] == 1


def test_tie_break_decides_between_equal_gaps():
    raw = _raw(_cand("NCT1", "same_organ_adjacent", "exact_or_partial"), _cand("NCT2", "same_condition", "same_class"))
    assert reduce_candidates(raw, papers=PAPERS, tie_break="factor_first")["closest_precedent"]["source_id"] == "NCT1"
    assert reduce_candidates(raw, papers=PAPERS, tie_break="condition_first")["closest_precedent"]["source_id"] == "NCT2"
    assert reduce_candidates(raw, papers=PAPERS)["total_gap"] == 1


def test_unrelated_and_invented_candidates_are_ignored():
    raw = _raw(_cand("NCT3", "healthy_or_unrelated", "none", "none"), _cand("NCT9", "same_condition", "exact_or_partial"))
    red = reduce_candidates(raw, papers=PAPERS)
    assert red["total_gap"] == 5 and red["candidates_scored"] == []


def test_expected_from_axes_follows_the_same_rule():
    papers = [dict(PAPERS[0], _axes={"prior_system": ["human_in_vivo"], "prior_condition_match": ["same_organ_adjacent"],
                                     "prior_factor_match": ["exact_or_partial"], "precedent_maturity": ["established_same_level"]}),
              dict(PAPERS[1], _axes={"prior_system": ["human_in_vivo"], "prior_condition_match": ["same_condition"],
                                     "prior_factor_match": ["same_class"], "precedent_maturity": ["early_same_level", "established_same_level"]}),
              dict(PAPERS[2], _axes={"prior_system": ["human_in_vivo"], "prior_condition_match": ["*"],
                                     "prior_factor_match": ["none"], "precedent_maturity": ["*"]})]
    e = expected_from_axes("human_in_vivo", papers, "factor_first")
    assert e["total_gap"] == [1] and e["precedent_pmids"] == ["NCT1"] and e["min_gap_pmids"] == ["NCT1", "NCT2"]
    assert expected_from_axes("human_in_vivo", papers, "condition_first")["precedent_pmids"] == ["NCT2"]
