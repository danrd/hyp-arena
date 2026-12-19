from copy import deepcopy

import pytest

from hyparena.normalization import target_scope as target
from hyparena.normalization.keys import declared_species_id
from hyparena.scoring.target_audit import audit_cell_adequacy
from scripts.validation.wording_invariance import experiment_card


@pytest.mark.parametrize("value", ["mouse", "Homo", "C. elegans", "19606", "NCBITaxon:19606", "Mus musculus1",
                                   "NCBITaxon:09606", "NCBITaxon:９６０６", "Hоmo sapiens", "Homo\nsapiens",
                                   "Homo sapiens / Mus musculus", None, ""])
def test_species_must_be_explicit_and_listed(value):
    assert declared_species_id(value) is None
    decision = target.compare_species("NCBITaxon:9606", value)
    assert decision.state == "unknown"
    with pytest.raises(TypeError):
        bool(decision)


def test_same_and_distinct_scientific_names():
    for name, taxon in [("MUS  MUSCULUS", "10090"), ("Homo sapiens", "9606"),
                        ("Caenorhabditis elegans", "6239"), ("Drosophila melanogaster", "7227"),
                        ("Rattus norvegicus", "10116")]:
        assert target.compare_species("NCBITaxon:" + taxon, name).state == "confirmed"
        state = "confirmed" if taxon == "9606" else "contradicted"
        assert target.compare_species(name, target.HUMAN).state == state


def test_outcome_does_not_fill_population_and_conflict_is_unknown():
    card = experiment_card("blind", "Human patients")
    assert target.human_target(card).reason == "unresolved_population"
    card.pico.population.taxon = "Homo sapiens"
    assert target.human_target(card).reason == "unresolved_outcome_species"
    card.claims[0].qualifiers["species"] = "Homo sapiens"
    assert target.human_target(card).state == "confirmed"
    other = deepcopy(card.claims[0])
    other.qualifiers["species"] = "Mus musculus"
    card.claims.append(other)
    assert target.human_target(card).reason == "conflicting_outcome_species"
    card.claims.reverse()
    assert target.human_target(card).reason == "conflicting_outcome_species"


def test_level_bound_to_entire_card_and_distinct_from_system():
    card = experiment_card("blind", "fibroblast")
    card.decisive_experiment.system = "cells"
    pin = target.fingerprint(card)
    pos = target.LevelReview(pin, "cellular")
    neg = target.LevelReview(pin, "organismal")
    assert target.cellular_target(card).state == "unknown"
    assert target.cellular_target(card, [neg]).state == "contradicted"
    assert target.cellular_target(card, [pos, pos]).state == "confirmed"
    for items in ([pos, neg], [neg, pos]):
        assert target.cellular_target(card, items).reason == "conflicting_levels"
    assert target.cellular_target(card, [target.LevelReview(pin, "mixed")]).reason == "invalid_review"
    card.pico.population.label = "another population"
    assert target.cellular_target(card, [pos]).reason == "stale_review"


def test_scope_audit_never_replaces_a_safety_veto():
    card = experiment_card("gate", "Parallel trial.")
    ready = "confirmed_in_context"
    audit = audit_cell_adequacy(card, [], implementation=dict(
        min_readiness_score=1.0, overall_evidence_status=ready,
        component_checks=[dict(component="delivery_or_intervention", evidence_status=ready, notes="")]))
    assert audit["gate"] == "filtered" and audit["gate_reason"] == "unsafe_protocol"
    assert audit["projected"] is None and not audit["release_eligible"]
