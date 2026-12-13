"""Synthetic checks for the judge-free dated novelty benchmark scorer."""
from __future__ import annotations

from scripts.validation.novelty_dated_eval import public_papers, score_case, score_pairs, summarize


def _case(cid, *, gap, pmids, factor="exact_or_partial", maturity=("established_same_level",), kind="t3"):
    papers = [
        {"pmid": "111", "source_id": "111", "source_type": "pmid", "slots": ["c1+"], "design": "animal interventional",
         "species": "mouse", "system": "animal_in_vivo", "text": "Compound A extends lifespan of mice by ten percent.",
         "_truth": {"role": "exact"}},
        {"pmid": "222", "source_id": "222", "source_type": "pmid", "slots": ["c1+"], "design": "animal interventional",
         "species": "worm", "system": "animal_in_vivo", "text": "Compound Z shortens worm lifespan under heat stress.",
         "_truth": {"role": "distractor"}},
    ]
    none = not pmids
    return {
        "case_id": cid, "kind": kind, "split": "dev", "as_of": "2010-01-01", "claim": "A extends lifespan in mice.",
        "papers": papers,
        "expected": {
            "claim_system": "animal_in_vivo",
            "prior_system": ["none"] if none else ["animal_in_vivo"],
            "prior_condition_match": ["none"] if none else ["same_condition"],
            "prior_factor_match": ["none"] if none else [factor],
            "precedent_maturity": ["none"] if none else list(maturity),
            "precedent_pmids": pmids, "total_gap": [gap],
        },
    }


def _answer(pmid, maturity="established_same_level"):
    return {"claim_system": "animal_in_vivo", "closest_precedent": {
        "pmid": pmid, "prior_system": "animal_in_vivo" if pmid else "none",
        "prior_condition_match": "same_condition" if pmid else "none",
        "prior_factor_match": "exact_or_partial" if pmid else "none",
        "precedent_maturity": maturity if pmid else "none",
        "precedent_quote": "Compound A extends lifespan" if pmid else ""}}


def test_truth_is_stripped_from_the_packet():
    assert all("_truth" not in p for p in public_papers(_case("c", gap=0, pmids=["111"])))


def test_correct_answer_scores_on_every_axis():
    row = score_case(_case("c", gap=0, pmids=["111"]), _answer("111"))
    assert row["total_gap"] == 0 and all(row["ok"].values())


def test_citing_a_distractor_is_a_precedent_error():
    row = score_case(_case("c", gap=0, pmids=["111"]), _answer("222"))
    assert row["ok"]["precedent"] is False


def test_unknown_pmid_is_dropped_by_the_verifier_and_counts_as_no_precedent():
    row = score_case(_case("c", gap=5, pmids=[]), _answer("999"))
    assert row["total_gap"] == 5 and row["ok"]["precedent"] and "unverified_precedent_pmid_dropped" in row["guards"]


def test_allowed_sets_accept_either_maturity():
    case = _case("c", gap=0, pmids=["111"], maturity=("early_same_level", "established_same_level"))
    case["expected"]["total_gap"] = [0, 1]
    assert score_case(case, _answer("111", "early_same_level"))["ok"]["total_gap"]


def test_pairs_and_summary():
    early = score_case(_case("e", gap=5, pmids=[], kind="t0"), _answer(None))
    late = score_case(_case("l", gap=0, pmids=["111"]), _answer("111"))
    res = score_pairs([{"early": "e", "late": "l"}], {"e": early, "l": late})
    assert res["strict_drop"] == 1 and res["inverted"] == 0
    assert summarize([early, late])["accuracy"]["total_gap"] == 1.0


def test_links_score_the_axes_of_the_cited_source_even_when_it_is_the_wrong_choice():
    case = _case("c", gap=0, pmids=["111"])
    case["papers"][1]["_axes"] = {"prior_system": ["animal_in_vivo"], "prior_condition_match": ["same_condition"],
                                  "prior_factor_match": ["none"], "precedent_maturity": ["*"]}
    case["link_truth"] = {"intervention_rx": r"compound a|\bA\b", "condition_rx": r"lifespan"}
    raw = _answer("222")
    raw["canonical_query"] = {"intervention_term": "A", "condition_term": "lifespan"}
    links = score_case(case, raw)["links"]
    assert links["cited_role"] == "distractor"
    assert links["axes_given_citation"]["prior_system"] and not links["axes_given_citation"]["prior_factor_match"]
    assert links["query"] == {"intervention": True, "condition": True}


def test_links_mark_an_invented_id():
    links = score_case(_case("c", gap=5, pmids=[]), _answer("999"))["links"]
    assert links["cited_role"] == "unverified_id"
