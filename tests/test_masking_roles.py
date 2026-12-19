from dataclasses import replace
from datetime import date
import json

import pytest

from hyparena.alternatives import threats
from hyparena.normalization import masking as m, structured
from hyparena.normalization.support import Source
from scripts.validation.wording_invariance import experiment_card


@pytest.mark.parametrize("positive,negative", [
    ("Outcome assessors were blinded.", "Outcome assessors were not blinded."),
    ("Оценщики исходов были ослеплены.", "Оценщики исходов не были ослеплены."),
    ("Die Endpunktprüfer waren verblindet.", "Die Endpunktprüfer waren nicht verblindet."),
    ("Los evaluadores de resultados fueron cegados.", "Los evaluadores de resultados no fueron cegados."),
])
def test_polarity_and_raw_text(positive, negative):
    for text, status in ((positive, "affirmed"), (negative, "negated")):
        r = m.statement(text)
        assert r["status"] == status and r["role"] == m.ASSESSOR and r["raw"] == text
        assert not r["scoring_eligible"]


@pytest.mark.parametrize("value", [
    "Previously, outcome assessors were blinded.", "Double-blind.", "Participants were blinded.",
    "Outcome assessors were blinded", "Outcome assessors were blinded..", "Blinded investigators.",
    "Outcome assessors were blinded. Not always.", "Outcome assessors were blin\u200bded.", None,
])
def test_no_unbound_assessor(value):
    r = m.statement(value)
    assert not (r["status"] == "affirmed" and r["role"] == m.ASSESSOR)


def test_crossing_does_not_grant_a_local_match():
    card = experiment_card("blind", "assessors trained separately.")
    result = threats.audit_masking_spans(card, experiment_text="Participants were blinded")
    assert result["crossing"] and not result["local"]
    assert result["crossing"][0]["fields"] == ["experiment_text", "span"]
    text = "Study used blinded assessors."
    hit, = threats.audit_masking_spans(card, experiment_text=text)["local"]
    assert text[hit["start"]:hit["end"]] == "blinded assessors"


def test_set_is_typed_unique_and_complete():
    roles = [m.ASSESSOR, "PARTICIPANT"]
    assert m.roles(dict(masking="DOUBLE", whoMasked=roles[::-1])) == ("resolved", roles)
    for bad in ([m.ASSESSOR] * 2, roles[:1], ["participant", m.ASSESSOR], None, [{}], "PARTICIPANT"):
        assert m.roles(dict(masking="DOUBLE", whoMasked=bad))[1] is None
    assert m.roles({"masking": "NONE"}) == ("resolved", [])


def test_requires_correct_scope_revision_cutoff_path_and_digest():
    nct = "NCT00000012"
    raw = json.dumps(dict(protocolSection=dict(
        identificationModule=dict(nctId=nct),
        statusModule=dict(studyFirstPostDateStruct=dict(date="2026-01-01"),
                          lastUpdatePostDateStruct=dict(date="2026-02-01")),
        designModule=dict(designInfo=dict(maskingInfo=dict(masking="SINGLE", whoMasked=[m.ASSESSOR]))))))
    s = Source("masking_roles", raw, structured.study_scope(nct), "registry", "2026-02-01",
               m.PATH, "ctgov", "source_field", date(2026, 1, 1))
    digest = structured.digest(raw)

    def read(record, cutoff=date(2026, 6, 1)):
        return m.registry(record, cutoff=cutoff, expected_sha256=digest)

    assert read(s)["roles"] == [m.ASSESSOR]
    assert read(s, date(2026, 1, 15))["roles"] is None
    for record in (replace(s, path="/other"), replace(s, raw=raw+" "), replace(s, revision="2026-03-01"),
                   replace(s, scope=structured.study_scope("NCT00000011")), replace(s, origin="guess")):
        assert read(record)["roles"] is None
