import re

import pytest

from scripts.validation.field_boundaries import ex_vivo_trace, mcid_trace, trace
from scripts.validation.wording_invariance import experiment_card


def test_trace_original_offsets_and_independent_overlapping_match():
    result = trace([("a", "İ AA"), ("b", "AA AA")], [("rule", re.compile("aa aa"))], lower=True)
    assert result["crossing"] == [{"rule": "rule", "parts": [["a", 2, 4], ["b", 0, 2]]}]
    assert result["local"] == [{"rule": "rule", "parts": [["b", 0, 5]]}]
    with pytest.raises(ValueError, match="duplicate"):
        trace([("a", ""), ("a", "b")], [])
    with pytest.raises(ValueError, match="zero-width"):
        trace([("a", "b")], [("bad", re.compile("^"))])


def test_ex_vivo_keeps_exception_and_distinct_components():
    card = experiment_card("gate", "Secondary assays ex vivo")
    impl = {"component_checks": [{"target_system": "donor"}, None, {"target_system": "heart"}]}
    report = ex_vivo_trace(card, impl)
    assert not report["value"] and report["crossing"][0]["parts"][1][0] == "component_checks[2].target_system"
    card.decisive_experiment.tested_scope = None
    assert ex_vivo_trace(card)["value"]
    card.decisive_experiment.system = "mouse"
    assert not ex_vivo_trace(card)["value"]


def test_measure_priority_and_empty_slot():
    card = experiment_card("measure", "walking")
    card.pico.outcome.metric = "speed"
    assert mcid_trace(card) == dict(local=[], crossing=[], value=None)
    card.decisive_experiment.primary_outcomes = ["speed", "grip"]
    assert mcid_trace(card)["value"] == "grip"
    card.pico.outcome.metric = "SPPB"
    assert mcid_trace(card)["value"] == "SPPB"


def test_target_scope_and_independent_anchor():
    from hyparena.scoring import v3_extra as v
    from scripts.validation.field_boundaries import target_review
    card = experiment_card("blind", "")
    card.claims[0].qualifiers = {}
    card.claim_plain = ""
    card.decisive_experiment.system = "cells"
    pop = card.pico.population
    pop.label, pop.condition = "older", "women"
    assert v.claim_is_human(card) and not v.claim_is_human(card, field_local=True)
    assert "population_disagreement" in target_review(card)["flags"]
    pop.taxon = "NCBITaxon:9606"
    assert v.claim_is_human(card, field_local=True)
    assert "population_disagreement" not in target_review(card)["flags"]
    pop.label, pop.condition = "smooth muscle", "cell"
    assert v.is_human_cellular_claim(card) and not v.is_human_cellular_claim(card, field_local=True)
    assert "cellular_disagreement" in target_review(card)["flags"]
    card.claim_plain = "Clinical trial"
    assert not v.is_human_cellular_claim(card)
    assert not v.is_human_cellular_claim(card, field_local=True)


def test_partial_word_and_taxon_are_only_review_signals():
    from scripts.validation.field_boundaries import target_review
    card = experiment_card("blind", "")
    card.pico.population.taxon = "NCBITaxon:19606"
    card.pico.population.label = "adult cell"
    card.claim_plain = "No patients"
    audit = target_review(card)
    assert {"cellular_inside_word", "unconfirmed_taxon_substring", "text_polarity_unverified"} <= set(audit["flags"])
    assert not audit["release_eligible"]
    card.pico.population.label = "T cell\u0301"
    assert "cellular_inside_word" in target_review(card)["flags"]
