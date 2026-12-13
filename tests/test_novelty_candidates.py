"""Synthetic checks for the per-candidate novelty reduction (min-gap rule with tie-break)."""
from __future__ import annotations

from hyparena.novelty.novelty_candidates import (agent_key, apply_group_maturity, expected_from_axes, group_maturity,
                                                 reduce_candidates, source_strength)

PAPERS = [
    {"pmid": "NCT1", "source_id": "NCT1", "source_type": "registry", "has_results": True, "design": "rct",
     "system": "human_in_vivo", "text": "Drug A versus placebo in heart failure. Status: COMPLETED; phase: PHASE3; enrollment: 800 (ACTUAL)."},
    {"pmid": "NCT2", "source_id": "NCT2", "source_type": "registry", "has_results": True, "design": "rct",
     "system": "human_in_vivo", "text": "Drug B (same class as A) versus placebo in type 2 diabetes. Status: COMPLETED; phase: PHASE3; enrollment: 600 (ACTUAL)."},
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


ANIMAL = [{"pmid": str(i), "design": "animal", "system": "animal_in_vivo", "text": f"Drug A in aged mice, study {i}."}
          for i in range(1, 6)]


def _acand(pmid, cond="same_condition", fac="exact_or_partial"):
    return {"pmid": pmid, "prior_system": "animal_in_vivo", "prior_condition_match": cond,
            "prior_factor_match": fac, "precedent_maturity": "early_same_level", "precedent_quote": ""}


def _mats(raw, papers):
    return {c["pmid"]: c["precedent_maturity"] for c in apply_group_maturity(raw, papers)["candidates"]}


def test_group_maturity_counts_same_agent_sources_not_siblings_or_unrelated_conditions():
    raw = {"claim_system": "animal_in_vivo", "candidates": [
        _acand("1"), _acand("2"), _acand("3", cond="same_organ_adjacent"),
        _acand("4", fac="same_class"), _acand("5", cond="healthy_or_unrelated")]}
    m = _mats(raw, ANIMAL)
    assert m["1"] == m["2"] == "established_same_level"       # 1, 2 and the adjacent 3 (tolerance +1)
    assert m["3"] == "established_same_level"                  # adjacent: 1, 2, 3 and the unrelated 5 (+1 of adjacent)
    assert m["4"] == "established_same_level"                  # a sibling is matured by better-factor sources
    raw["candidates"] = [_acand("1"), _acand("2", fac="same_class"), _acand("3", fac="same_class"),
                         _acand("5", cond="healthy_or_unrelated")]
    assert _mats(raw, ANIMAL)["1"] == "early_same_level"       # siblings and an unrelated condition never count


def test_lower_level_precedent_stays_lower_level():
    raw = {"claim_system": "human_in_vivo", "candidates": [_acand("1"), _acand("2"), _acand("3")]}
    assert set(_mats(raw, ANIMAL).values()) == {"lower_level_only"}


def test_human_maturity_follows_trial_design():
    assert source_strength(PAPERS[0]) == {"known": True, "rct2": True, "rct3": True}
    small = {"design": "rct", "text": "Status: COMPLETED; phase: PHASE2; enrollment: 40 (ACTUAL)."}
    single_arm = {"design": "non-randomised trial", "text": "Status: COMPLETED; phase: PHASE2; enrollment: 40."}
    assert group_maturity("human_in_vivo", [small]) == "early_same_level"
    assert group_maturity("human_in_vivo", [small, dict(small)]) == "established_same_level"
    assert group_maturity("human_in_vivo", [single_arm] * 3) == "early_same_level"
    assert group_maturity("human_in_vivo", [{"design": "meta-analysis", "text": ""}]) == "established_same_level"


def test_reader_mode_keeps_the_label():
    raw = _raw(_cand("NCT1", "same_condition", "exact_or_partial", mat="early_same_level"))
    assert reduce_candidates(raw, papers=PAPERS)["closest_precedent"]["precedent_maturity"] == "established_same_level"
    assert reduce_candidates(raw, papers=PAPERS, maturity="reader")["closest_precedent"]["precedent_maturity"] == \
        "early_same_level"


def test_agent_names_make_maturity_replication_of_one_agent():
    def c(pmid, agent, fac="same_class"):
        return {**_acand(pmid, fac=fac), "agent": agent}
    three_siblings = {"claim_system": "animal_in_vivo", "candidates": [c("1", "b1"), c("2", "b2"), c("3", "b3")]}
    assert set(_mats(three_siblings, ANIMAL).values()) == {"early_same_level"}
    one_sibling = {"claim_system": "animal_in_vivo", "candidates": [c("1", "B1"), c("2", "b1 "), c("3", "b1")]}
    assert set(_mats(one_sibling, ANIMAL).values()) == {"established_same_level"}
    assert agent_key("Quercetin + Dasatinib") == agent_key("dasatinib and quercetin") == "dasatinib+quercetin"
