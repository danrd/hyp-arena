"""States of single match fields. Invented values and sources."""
import pytest

from hyparena.card.models import EvidenceRecord
from hyparena.scoring.field_state import FIELDS, Reading, resolve, verdict

FULL = dict(intervention_match="exact", species="yes", population="yes", comparator="yes")


def state(name, raw=None, outcome="same", drop=(), **reading):
    match = {k: v for k, v in (FULL | (raw or {})).items() if k not in drop}
    record = EvidenceRecord(source="PubMed", record_id="PMID:97000001", qualifiers_match=match, outcome_match=outcome)
    found = resolve(record, Reading.model_validate(reading) if reading else None)
    assert tuple(s.field for s in found) == FIELDS
    return found[FIELDS.index(name)], found


def attempt(field, source, outcome, value=""):
    return dict(field=field, source_ref=source, outcome=outcome, value=value, place="p. 1" if value or outcome == "clue" else "")


@pytest.mark.parametrize("raw,drop,want", [
    ({}, ["population"], ("technical", "missing")), ({"population": " "}, [], ("technical", "empty")),
    ({"population": "probably"}, [], ("technical", "invalid")), ({"population": "exact"}, [], ("technical", "invalid")),
    ({"population": "Unknown"}, [], ("unconfirmed", "")), ({"population": "?"}, [], ("unconfirmed", "")),
    ({"population": "n/a"}, [], ("known", "")), ({"population": "no"}, [], ("known", "")),
])
def test_raw_values(raw, drop, want):
    s, found = state("population", raw, drop=drop)
    assert (s.state, s.problem) == want
    assert (verdict(found) is None) == (want[0] == "known")


def test_relations_are_kept_apart():
    assert [state("intervention", {"intervention_match": v})[0].relation for v in ("exact", "class", "none")] == [
        "match", "differs", "differs"]
    assert state("population", {"population": "n/a"})[0].relation == "not_applicable"
    assert state("intervention", {"intervention_match": "n/a"})[0].problem == "invalid"


def test_two_spellings_of_one_key():
    assert state("species", {"species_match": "yes"})[0].state == "known"
    assert state("species", {"species_match": "no"})[0].values == ("no", "yes")
    assert state("species", {"species_match": "yes"}, drop=["species"])[0].value == "yes"


def test_a_reported_failure_overrides_the_default_in_the_record():
    s, _ = state("intervention", fields=dict(intervention=dict(state="schema_error")))
    assert (s.state, s.problem, s.value) == ("technical", "schema_error", "")
    assert not state("intervention")[0].attested
    assert state("intervention", fields=dict(intervention=dict(state="given")))[0].attested


@pytest.mark.parametrize("attempts,want", [
    ([], "technical"),
    ([("s1", "no_information")], "technical"),
    ([("s1", "no_information"), ("s2", "failed")], "technical"),
    ([("s1", "no_information"), ("s2", "no_information")], "no_information"),
    ([("s1", "no_information"), ("s2", "failed"), ("s2", "no_information")], "no_information"),
    ([("s1", "no_information"), ("s2", "clue")], "clue"),
    ([("s1", "clue"), ("s2", "value", "yes")], "known"),
    ([("s1", "value", "yes"), ("s2", "value", "yes")], "known"),
    ([("s1", "value", "yes"), ("s2", "value", "no")], "conflict"),
])
def test_attempts(attempts, want):
    for order in (attempts, attempts[::-1]):
        s, _ = state("population", drop=["population"], available=["s1", "s2"],
                     attempts=[attempt("population", *a) for a in order])
        assert s.state == want and s.problem == "missing"


def test_search_of_one_field_says_nothing_about_another():
    _, found = state("population", drop=["population", "species"], available=["s1"],
                     attempts=[attempt("population", "s1", "no_information")])
    assert {s.field: s.state for s in found if s.state != "known"} == {"species": "technical", "population": "no_information"}
    assert verdict(found)[0] == "technical"


def test_nothing_is_confirmed_without_a_source():
    assert state("population", drop=["population"], fields={})[0].state == "technical"


def test_copy_takes_nothing_from_another_claim():
    assert {(s.state, s.problem) for s in resolve(None, None)} == {("technical", "not_read_for_target")}
    given = Reading.model_validate(dict(fields=dict(outcome=dict(state="given", value="same"), species=dict(state="given"))))
    found = {s.field: s.state for s in resolve(None, given)}
    assert found["outcome"] == "known" and found["species"] == "technical"
