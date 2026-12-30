"""Smallest check of the agreed row rules (docs/spec/method-evolution.md, I.1), in both signs.

Self-contained: every row is invented here, no protocol, benchmark, network, key or model is used.
Run with python -m pytest -q tests/scoring/test_agreed_rules_smoke.py
"""
import pytest

from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard, Intervention, Outcome, Pico, Population
from hyparena.scoring import combined

FIELDS = ("intervention", "outcome", "species", "population", "comparator")
CLAIM = Claim(id="c1", subject={"label": "compound Q"}, relation="improves_healthspan_in", object={"label": "human"},
              qualifiers={"species": "human"}, role="outcome", part="chain", chain_role="outcome", chain_roles=["outcome"])
CARD = HypothesisCard(id="SMOKE", raw_id="SMOKE", hypothesis_type="interventional", claim_plain="Compound Q improves grip score.",
                      pico=Pico(population=Population(taxon="NCBITaxon:9606", label="adults", span="adults"),
                                intervention=[Intervention(type="compound", label="compound Q", span="compound Q")],
                                outcome=Outcome(endpoint="healthspan", metric="grip score", direction="increase", span="grip score")),
                      claims=[CLAIM])


def row(sign, number=1, **match):
    plus = sign == "plus"
    qm = dict(intervention_match="exact", species="yes", population="yes", comparator="yes") | match
    outcome = qm.pop("outcome", "same")
    return EvidenceRecord(
        source="PubMed", record_id=f"PMID:9900000{number}", study_type="rct", species="human", n_total=200,
        comparison="between_groups", effect="increase" if plus else "no_effect", outcome_match=outcome or "",
        relation_to_claim="direct_support" if plus else "direct_contradiction", quote_role="finding",
        quote="Compound Q was compared with placebo for grip score (invented).", actual_contrast="compound Q versus placebo",
        qualifiers_match={k: v for k, v in qm.items() if v is not None})


def assemble(sign, rows, searched=(), marks=None, observation=None):
    """`searched`: absent fields for which the only available source was read without a clue."""
    reading = dict(fields={f: dict(state="missing" if f in searched else "given") for f in FIELDS}, available=["s1"],
                   attempts=[dict(field=f, source_ref="s1", outcome="no_information") for f in searched])
    side = "evidence" if sign == "plus" else "counterevidence"
    plan = {r.record_id: dict(source_ref="table", observation=observation or r.record_id, blocks=["A"], priority=0)
            for r in rows}
    marks = {"c1": {f: dict(state=s, source_ref="invented") for f, s in (marks or {}).items()}}
    return combined.assemble(CARD, [ClaimVerification(id="c1", **{side: rows})], {}, plan,
                             readings={"c1": {r.record_id: reading for r in rows}}, criticality=marks)


@pytest.fixture(params=["plus", "minus"])
def sign(request):
    return request.param


def only(result):
    (decision,) = result.decisions
    return decision.outcome


def test_complete_row_votes(sign):
    assert only(assemble(sign, [row(sign)])) == "vote"


@pytest.mark.parametrize("match", [dict(outcome="other"), dict(intervention_match="other"), dict(species="no")])
def test_known_difference_is_refused_whatever_the_mark(sign, match):
    marks = dict.fromkeys(FIELDS, "not_essential")
    assert only(assemble(sign, [row(sign, **match)], marks=marks)) == "refused"


@pytest.mark.parametrize("mark,want", [("not_essential", "vote"), ("essential", "reference"), (None, "undecided")])
def test_criticality_of_the_population(sign, mark, want):
    result = assemble(sign, [row(sign, population=None)], ["population"], {"population": mark} if mark else None)
    assert only(result) == want
    assert [v.gaps for v in result.votes] == ([("population",)] if want == "vote" else [])
    assert [s.value for s in result.fields[0].states if s.field == "population"] == [""]


@pytest.mark.parametrize("mark", ["not_essential", "essential", None])
@pytest.mark.parametrize("name", ["intervention", "outcome"])
def test_intervention_and_outcome_are_always_essential(sign, name, mark):
    absent = {"intervention_match" if name == "intervention" else name: None}
    result = assemble(sign, [row(sign, **absent)], [name], {name: mark} if mark else None)
    assert only(result) == "reference" and not result.votes
    assert result.overruled_marks == ((("c1", name),) if mark == "not_essential" else ())


def test_failure_is_not_an_absence(sign):
    reading = dict(fields=dict(population=dict(state="extraction_failed")))
    side = "evidence" if sign == "plus" else "counterevidence"
    r = row(sign)
    result = combined.assemble(CARD, [ClaimVerification(id="c1", **{side: [r]})], {}, readings={"c1": {r.record_id: reading}},
                               criticality={"c1": {"population": dict(state="not_essential", source_ref="invented")}})
    assert only(result) == "technical"


def test_one_estimate_has_one_vote(sign):
    result = assemble(sign, [row(sign, 1), row(sign, 2)], observation="same estimate")
    assert sorted(d.outcome for d in result.decisions) == ["repeat", "vote"] and len(result.votes) == 1
