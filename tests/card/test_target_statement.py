from copy import deepcopy
from dataclasses import replace

import pytest

from hyparena.normalization.evidence import digest
from hyparena.normalization.target_scope import LevelReview, fingerprint
from hyparena.normalization.target_statement import Assertion, audit, parse
from hyparena.scoring.target_audit import audit_cell_adequacy
from scripts.validation.wording_invariance import experiment_card


def example():
    obj = "survival of isolated human fibroblasts"
    text = "Factor2 increases " + obj + "."
    card = experiment_card("blind", "Assay.")
    card.raw_id = "source-7"
    card.pico.population.taxon = "Homo sapiens"
    card.pico.intervention[0].label = "Factor2"
    card.pico.outcome.span = obj
    card.pico.outcome.direction = "increase"
    card.decisive_experiment.system = "cells"
    claim = card.claims[0]
    claim.subject.label = "Factor2"
    claim.object.label = obj
    claim.relation = "promotes"
    claim.source_span = text
    claim.stated_as = "claimed"
    claim.qualifiers = {"species": "NCBITaxon:9606"}
    return card, Assertion(card.raw_id, text, digest(text))


def test_source_and_spans_survive_without_inference_from_paraphrase():
    card, source = example()
    card.claim_plain = "Patients improve."
    before = card.model_dump()
    decision, trace = audit(card, source)
    assert decision.state == "confirmed"
    assert source.text[slice(*trace["frame"]["spans"]["object"])] == card.pico.outcome.span
    assert card.model_dump() == before
    assert audit(card, replace(source, document="other"))[0].state == "unknown"
    assert audit(card, replace(source, text="Different."))[0].reason == "unverified_snapshot"
    card.claims[0].source_span = source.text[:-1]
    assert audit(card, source)[0].reason == "incomplete_assertion"


@pytest.mark.parametrize("change", ["implicit", "duplicate_id", "direction", "level", "population", "actor",
                                    "span", "role", "no_primary", "known"])
def test_separate_fields_can_veto_but_never_fill(change):
    card, source = example()
    c = card.claims[0]
    if change == "implicit":
        c.is_implicit = True
    if change == "duplicate_id":
        other = deepcopy(c)
        other.primary = False
        card.claims.append(other)
    if change == "direction":
        c.qualifiers["direction"] = "decrease"
    if change == "level":
        c.level = "tissue"
    if change == "population":
        card.pico.population.taxon = "Mus musculus"
    if change == "actor":
        c.subject.label = "Factor3"
    if change == "span":
        card.pico.outcome.span = ""
    if change == "role":
        c.role = "mechanism"
    if change == "no_primary":
        c.primary = None
    if change == "known":
        c.stated_as = "known"
    assert audit(card, source)[0].state == "unknown"


def test_reviewer_disagreement_and_stale_review_both_hold():
    card, source = example()
    for review in (LevelReview(fingerprint(card), "organismal"), LevelReview("stale", "cellular")):
        report = audit_cell_adequacy(card, [], source=source, reviews=[review], implementation={})
        assert report["cellular"]["state"] == "unknown" and report["projected"] is None
        assert report["isolated"] is None


def test_composed_and_decomposed_forms_preserve_original_positions():
    raw = "Factor2\u00a0erho\u0308ht das Überleben der Studienteilnehmer."
    frame = parse(raw, "Factor2", role="hypothesis")
    assert frame["level"] == "organismal"
    assert raw[slice(*frame["spans"]["verb"])] == "erho\u0308ht"
    assert parse(raw, "Factor2", role="result") is None
    assert parse(raw.replace("der", "der\u200b"), "Factor2", role="hypothesis") is None


def test_isolated_target_retains_design_and_precision_limits():
    card, source = example()
    exp = card.decisive_experiment
    card.claim_plain = source.text
    exp.control = "none"
    report = audit_cell_adequacy(card, [], source=source, implementation={})
    assert report["isolated"]["adequacy"] == report["original"] == "flawed"
    assert "no_control_arm" in report["isolated"]["reasons"]
    exp.control = "active"
    exp.n_planned = 6
    ready = "confirmed_in_context"
    impl = dict(min_readiness_score=1.0, overall_evidence_status=ready,
                component_checks=[dict(component="delivery_or_intervention", evidence_status=ready, notes="")])
    report = audit_cell_adequacy(card, [], source=source, implementation=impl)
    assert report["isolated"]["adequacy"] == "direct_partial"
    assert "missing_mde_or_underpowered" in report["isolated"]["reasons"]
    assert report["projected"] is None
    exp.tested_scope = "prerequisite"
    assert audit_cell_adequacy(card, [], source=source, implementation=impl)["isolated"] is None


def test_unknown_does_not_pass_for_a_cellular_assertion():
    from hyparena.scoring.rules_v5 import _adequacy_for_target
    with pytest.raises(TypeError):
        _adequacy_for_target(None, {}, {}, None, {}, is_hum_org=None)


@pytest.mark.parametrize("gap", [" ", "\r\n", "\u00a0", "\n\n"])
def test_selected_second_sentence_offsets_are_in_the_original_document(gap):
    card, source = example()
    neighbor = "Factor2 decreases survival of study participants."
    text = neighbor + gap + source.text
    pair = replace(source, text=text, expected_sha256=digest(text))
    decision, trace = audit(card, pair)
    assert decision.state == "confirmed"
    assert text[slice(*trace["context"]["neighbor"])] == neighbor
    assert text[slice(*trace["context"]["selected"])] == source.text
    assert trace["frame"]["quote_sha256"] == digest(source.text)
    assert trace["context"]["neighbor_sha256"] == digest(neighbor)
    assert text[slice(*trace["frame"]["spans"]["verb"])] == "increases"
    assert audit(card, replace(pair, expected_sha256=digest(source.text)))[0].state == "unknown"
    card.claims[0].source_span = neighbor
    assert audit(card, pair)[0].reason == "unbound_outcome"


@pytest.mark.parametrize("other", [
    "Factor3 decreases survival of study participants.",
    "Factor2 decreased survival of study participants.",
    "Factor2 decreases survival of isolated human fibroblasts.",
    "Factor2 erhöht das Überleben der Studienteilnehmer.",
    "Factor2 decreases survival of study participants. Withdrawn.",
    "Factor2 decreases survival of study participants.\u200b",
    "Factor2 decreases survival of study participants",
    "The next statement quotes earlier work.",
])
def test_whole_context_must_resolve_on_both_sides(other):
    card, source = example()
    for text in (source.text + " " + other, other + " " + source.text):
        assert audit(card, replace(source, text=text, expected_sha256=digest(text)))[0].state == "unknown"


def stratum_example():
    card, source = example()
    obj = "survival of study participants (sex: female)"
    quote = "Factor2 increases " + obj + "."
    text = "Factor2 decreases survival of study participants (sex: male).\r\n" + quote
    card.claims[0].object.label = card.pico.outcome.span = obj
    card.claims[0].qualifiers["sex"] = card.pico.population.sex = "female"
    card.pico.population.span = "female"
    card.claims[0].source_span = quote
    return card, replace(source, text=text, expected_sha256=digest(text))


def test_unpooled_scope_has_absolute_offsets_and_cannot_borrow_neighbor():
    card, source = stratum_example()
    before = card.model_dump()
    decision, trace = audit(card, source)
    assert card.model_dump() == before and decision.reason == "explicit_organismal"
    assert trace["frame"]["sex"] == "female" and trace["context"]["neighbor_sex"] == "male"
    assert source.text[slice(*trace["frame"]["spans"]["sex"])] == "female"
    assert trace["frame"]["direction"] == "increase"
    card.pico.population.span = "male"
    assert audit(card, source)[0].reason == "unbound_population_scope"


@pytest.mark.parametrize("value", ["both", "unknown", "male", "femlae", "any"])
def test_any_unverified_or_conflicting_population_vetoes_the_target(value):
    card, source = stratum_example()
    card.pico.population.sex = value
    assert audit(card, source)[0].state == "unknown"
    card.pico.population.sex = "female"
    card.claims[0].qualifiers["sex"] = value
    assert audit(card, source)[0].state == "unknown"


def test_explicit_any_is_not_an_unrestricted_target():
    card, source = example()
    card.claims[0].sex_scope = "any"
    assert audit(card, source)[0].state == "unknown"


def test_no_automatic_transfer_of_participant_sex_to_cells_or_unlabeled_groups():
    card, source = example()
    for obj in ["isolated human fibroblasts (sex: female)", "study participants (sex: female or male)",
                "study participants (sex: mujer)", "study participants (female)"]:
        assert parse("Factor2 increases survival of " + obj + ".", "Factor2", role="hypothesis") is None
    note = "Supplementary material is available online."
    for tail in [" Only in a subgroup.", " This was withdrawn.", "\u200b"]:
        text = source.text + " " + note + tail
        assert audit(card, replace(source, text=text, expected_sha256=digest(text)))[0].state == "unknown"


@pytest.mark.parametrize("tag", ["female sex", "sex: female"])
def test_scoped_outcome_can_share_the_endpoint_but_never_the_group(tag):
    card, source = stratum_example()
    claim = card.claims[0]
    endpoint = "survival of study participants"
    claim.object.label = card.pico.outcome.span = endpoint
    card.pico.population.span = "female" if ":" in tag else tag
    text = claim.source_span = f"Factor2 increases {endpoint} ({tag})."
    source = replace(source, text=text, expected_sha256=digest(text))
    decision, trace = audit(card, source)
    assert decision.reason == "explicit_organismal"
    spans = trace["frame"]["spans"]
    assert text[slice(*spans["outcome"])] == endpoint
    assert text[slice(*spans["sex"])] == card.pico.population.span
    assert text[slice(*spans["object"])] == f"{endpoint} ({tag})"
    claim.object.label = card.pico.outcome.span = "survival"
    assert audit(card, source)[0].reason == "unbound_outcome"
    claim.object.label = card.pico.outcome.span = endpoint
    del claim.qualifiers["sex"]
    assert audit(card, source)[0].reason == "unbound_population_scope"


@pytest.mark.parametrize("field", ["female", "women", "sex: female sex", "male sex only", "sexo femenino",
                                    "male sex, female sex", "fe\u200bmale sex", "female sex: male"])
def test_no_partial_or_mixed_scope_declarations(field):
    text = f"Factor2 decreases survival of study participants ({field})."
    assert parse(text, "Factor2", role="hypothesis") is None


def test_decomposed_scope_offsets_survive_a_prefixed_sentence():
    card, source = stratum_example()
    first = "Factor2 erhöht das Überleben der Studienteilnehmer (weibliches Geschlecht)."
    second = "Factor2 senkt das Überleben der Studienteilnehmer (ma\u0308nnliches Geschlecht)."
    text = first + "\r\n" + second
    claim = card.claims[0]
    claim.source_span = second
    claim.qualifiers.update(sex="male", direction="decrease")
    claim.relation = "suppresses"
    claim.object.label = card.pico.outcome.span = "das Überleben der Studienteilnehmer"
    card.pico.outcome.direction = "decrease"
    card.pico.population.sex = "male"
    card.pico.population.span = "ma\u0308nnliches Geschlecht"
    decision, trace = audit(card, replace(source, text=text, expected_sha256=digest(text)))
    assert decision.state == "contradicted"
    assert trace["frame"]["sex"] == "male"
    for name, value in (("sex", card.pico.population.span), ("outcome", claim.object.label)):
        assert text[slice(*trace["frame"]["spans"][name])] == value


def distance_example():
    card, source = stratum_example()
    claim = card.claims[0]
    metric = "дистанцию\u00a0ходьбы за  шесть минут"
    quote = f"Factor2 увеличивает {metric} у участников исследования (пол: женский)."
    first = "Factor2 уменьшает дистанцию езды на велосипеде за 6 минут у участников исследования (пол: женский)."
    text = first + "\r\n" + quote
    claim.source_span = quote
    claim.qualifiers["measure"] = claim.object.label = card.pico.outcome.span = card.pico.outcome.metric = metric
    card.pico.population.span = "женский"
    return card, replace(source, text=text, expected_sha256=digest(text))


def test_activity_raw_offsets_in_scoped_pair():
    card, source = distance_example()
    before = card.model_dump()
    decision, trace = audit(card, source)
    assert decision.reason == "explicit_organismal"
    assert card.model_dump() == before
    assert trace["context"]["neighbor_activity"] == "cycling"
    frame = trace["frame"]
    assert frame["activity"] == "walking" and frame["activity_rule"] == "distance_6min.ru"
    assert source.text[slice(*frame["spans"]["outcome"])] == card.pico.outcome.metric
    assert source.text[slice(*frame["spans"]["sex"])] == "женский"
    assert source.text[slice(*frame["spans"]["verb"])] == "увеличивает"


@pytest.mark.parametrize("metric", [
    "5-minute walk distance", "six-minute waking distance", "6-minute walk",
    "distancia a pie en 6 minutos", "6-minute walk distance at follow-up", "6-minute walk or cycling distance",
])
def test_no_fuzzy_or_partial_activity(metric):
    quote = f"Factor2 increased the {metric} of study participants (sex: female)."
    assert parse(quote, "Factor2", role="result") is None


def test_repetition_is_not_a_second_activity_even_with_distinct_labels():
    from hyparena.normalization.target_statement import paired_context
    one = "Factor2 increased the distance walked in six minutes of study participants (sex: female)."
    two = "Factor2 decreased the 6-minute walk distance of study participants (sex: female)."
    assert parse(one, "Factor2", role="result")["activity"] == "walking"
    assert paired_context(one + " " + two, one, "Factor2", role="result") is None


@pytest.mark.parametrize("example_fn", [example, stratum_example, distance_example])
def test_explicit_measure_conflicts_are_vetoes(example_fn):
    card, source = example_fn()
    card.pico.outcome.metric = "Factor2"
    assert audit(card, source)[0].reason == "unbound_measure"
    card.pico.outcome.metric = "unknown"
    card.claims[0].qualifiers["measure"] = "Factor2"
    assert audit(card, source)[0].reason == "unbound_measure"


def test_test_duration_is_not_a_visit():
    card, source = distance_example()
    card.pico.time = "шесть минут"
    assert audit(card, source)[0].reason == "unbound_visit"
    card.pico.time = "unknown"
    card.claims[0].qualifiers["time_point"] = "шесть минут"
    assert audit(card, source)[0].reason == "unbound_visit"
    del card.claims[0].qualifiers["time_point"]
    card.expected_effect = {"time_point": "шесть минут"}
    assert audit(card, source)[0].reason == "unbound_visit"


def test_activity_does_not_establish_a_broader_class_or_include_participant_scope():
    card, source = distance_example()
    card.pico.outcome.endpoint = "healthspan"
    assert audit(card, source)[0].reason == "unsupported_endpoint_class"
    card.pico.outcome.endpoint = "unknown"
    card.pico.outcome.metric = card.claims[0].source_span.split(" ", 2)[2][:-1]
    assert audit(card, source)[0].reason == "unbound_measure"


def test_complete_survival_metric_requires_its_own_scope():
    card, source = stratum_example()
    card.pico.outcome.metric = card.pico.outcome.span
    assert audit(card, source)[0].reason == "explicit_organismal"
    card.pico.outcome.metric = card.pico.outcome.span.replace("female", "male")
    assert audit(card, source)[0].reason == "unbound_measure"
    card.pico.outcome.metric = card.pico.outcome.span
    card.pico.population.sex = "male"
    assert audit(card, source)[0].reason == "unbound_population_scope"

@pytest.mark.parametrize("value,anchor,expected", [
    (None, None, "missing"),
    (None, "increased", "missing"),
    ("increase", None, "direction_support_missing"),
    ("increase", "increase", "direction_support_mismatch"),
    ("decrease", "decreased", "direction_support_mismatch"),
    ("decrease", "increased", "direction_contradicted_in_quote"),
    ("no_effect", "increased", "direction_contradicted_in_quote"),
    ("unclear", "increased", "direction_not_specific"),
    ("increase", "increased", "verified"),
])
def test_direction_proof_is_local_and_never_completes_the_code(value, anchor, expected):
    from hyparena.normalization.target_statement import reported_direction
    quote = "Factor2 increased survival of study participants (sex: female)."
    frame = parse(quote, "Factor2", role="result")
    before = deepcopy(frame)
    assert reported_direction(frame, quote, value, anchor) == expected
    assert frame == before
    with pytest.raises(ValueError):
        reported_direction(frame, quote.replace("female", "male"), value, anchor)
    hypothesis = quote.replace("increased", "increases")
    with pytest.raises(ValueError):
        reported_direction(parse(hypothesis, "Factor2", role="hypothesis"), hypothesis, value, anchor)
