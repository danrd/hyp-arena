from dataclasses import replace
from datetime import date
import json

import pytest

from hyparena.normalization import structured as fields
from hyparena.normalization.support import Source
from scripts.validation.structured_p1 import project, score

CUTOFF = date(2026, 6, 1)
START = date(2026, 1, 1)
NCT = "NCT00000012"


def sources():
    scope = fields.study_scope(NCT)
    root = Source("planned.total_n", "120 particpants total", scope, "paper", "1",
                  "/plan", "paper", "source_field", START)
    raw = json.dumps(dict(protocolSection=dict(
        identificationModule=dict(nctId=NCT),
        statusModule=dict(studyFirstPostDateStruct=dict(date="2026-01-01"),
                          lastUpdatePostDateStruct=dict(date="2026-02-01")),
        designModule=dict(enrollmentInfo=dict(type="ESTIMATED", count=120)))))
    return root, replace(root, raw=raw, document="registry", lineage="registry",
                         revision="2026-02-01", path=fields.PATHS[root.field])


def checked(a, b):
    return fields.compare(a, b, cutoff=CUTOFF, expected_sha256=fields.digest(b.raw))


def test_external_value_does_not_rewrite_or_infer():
    a, b = sources()
    assert project(a.field, a.raw)["scores"] is None
    outcome = checked(a, b)
    assert (outcome["status"], outcome["value"]) == ("supported", 120)
    assert outcome["reading"]["raw"] == a.raw
    assert checked(replace(a, raw="120 per arm"), b)["value"] is None
    assert checked(replace(a, raw="150 participants total"), b)["status"] == "conflict"
    assert fields.compare(a, b, cutoff=CUTOFF, expected_sha256="0" * 64)["value"] is None


@pytest.mark.parametrize("changes,status", [
    ({"revision": "2026-01-31"}, "outside_snapshot"),
    ({"end": CUTOFF}, "outside_snapshot"),
    ({"document": "paper"}, "same_source"),
    ({"lineage": "paper"}, "same_source"),
    ({"path": "/count"}, "wrong_path"),
    ({"origin": "proposal"}, "unverified"),
    ({"raw": '{"x":1,"x":2}'}, "invalid_record"),
])
def test_bad_provenance(changes, status):
    a, b = sources()
    result = checked(a, replace(b, **changes))
    assert result["status"] == status and result["value"] is None


def test_protocol_checks():
    a, b = sources()
    for before, after in [('ESTIMATED', 'ACTUAL'), ('120', 'true'), (NCT, 'NCT00000013'),
                          ('2026-02-01', '2027-01-01'), ('120', '"120"'), ('120', '-120')]:
        assert checked(a, replace(b, raw=b.raw.replace(before, after)))["value"] is None
    one = replace(a.scope, arm="A")
    assert checked(replace(a, scope=one), replace(b, scope=one))["status"] == "wrong_scope"


def test_taxon_code_must_be_explicit_and_independent():
    a, b = sources()
    a = replace(a, field="organism.species", raw="mouse")
    b = replace(b, field=a.field, path=fields.PATHS[a.field], raw="NCBITaxon:10090")
    assert checked(a, b)["value"] == b.raw
    for raw in [None, "NCBITaxon:1009O", "NCBITaxon:１００９０", "NCBITaxon:10116", "mouse"]:
        assert checked(a, replace(b, raw=raw))["value"] is None
    assert checked(replace(a, raw="Rattus norvegicus"), b)["status"] == "conflict"


def test_typed_replay_with_equal_arms():
    large, small = [score("planned.total_n", n) for n in (100, 50)]
    assert [r["S5"]["size"] for r in (large, small)] == [50, 25]
    assert large["S5"]["mde"] < small["S5"]["mde"]
    assert large["S6"]["adequacy"] != small["S6"]["adequacy"]
    with pytest.raises(ValueError):
        score("planned.total_n", 101)
    roles = [score("masked_role", role) for role in ("assessors", "participants")]
    assert [r["S5"]["blind"] for r in roles] == ["addressed", "unreported"]
    assert roles[0]["S6"] == roles[1]["S6"]
