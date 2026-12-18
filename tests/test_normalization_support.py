from dataclasses import replace
from datetime import date

import pytest

from hyparena.normalization.statements import read, SAFETY, ATTRIBUTION
from hyparena.normalization.suggestions import suggest
from hyparena.normalization.support import Source, Scope, resolve, check_plan
from scripts.validation import support_p1

NOW = date(2026, 9, 1)
SCOPE = Scope("study", "B", "group", "X:Y", "planned", "outcome", "day20")
A = Source("organism.sex", "femle", SCOPE, "doc1", "1", "sex", "one", "source_field", NOW)
B = replace(A, raw="female", document="doc2", lineage="two", origin="reviewed_field")


@pytest.mark.parametrize("word,operation", [
    ("femle", "insert"), ("femaale", "delete"), ("femule", "substitute"), ("femael", "transpose")])
def test_one_edit_never_confirms_itself(word, operation):
    raw = "  " + word + " "
    result = resolve(replace(A, raw=raw), [], cutoff=NOW)
    assert result["value"] is None and not result["applied"]
    candidate, = result["suggestions"]
    assert candidate["operation"] == operation and candidate["value"] == "female"
    assert raw[candidate["start"]:candidate["end"]] == word


@pytest.mark.parametrize("field,raw", [
    ("organism.sex", "female"), ("organism.sex", "fеmale"), ("organism.sex", "femle\u0301"),
    ("organism.sex", "feml"), ("organism.sex", "fema\u200ble"), ("organism.sex", "trial"),
    ("daily_dose.mg", "3 mɡ/day"), ("mass.mg", "1 μg"), ("registry.nct", "NCT0000000O"),
    ("condition.diabetes_type", "type I diabetes"), ("planned.total_n", "1O0 participants total"),
    ("citation", "femle"), ("comparison.pairing", "unpaired observations"),
    (SAFETY, "N safety monitoring is planned."), (SAFETY, "No safety monitroing is plannned.")])
def test_protected_and_unsupported(field, raw):
    assert not suggest(field, raw)


@pytest.mark.parametrize("text", [
    "No safety monitoring data.", "Safety monitoring is not ruled out.",
    "If approved, safety monitoring is planned.", "No safety monitoring is planned for controls only.",
    "No safety monitoring is planned. Safety monitoring is planned.", "Safety monitoring?",
    "No safety monitoring is planned, but monitoring is required for arm B.",
    "Die Sicherheitsüberwachung ist vielleicht geplant.", "Ранее был запланирован мониторинг безопасности.",
])
def test_no_scope_guessing(text):
    assert read(SAFETY, text).status == "unparsed"


def test_polarity_kept_in_suggestion_and_evidence():
    text = "  No safety surveillance is planned. "
    s = read(SAFETY, text)
    assert s.verify(text) and s.polarity == "negated" and s.modality == "planned"
    assert s.value == "absent" and s.raw[s.start:s.end] == text.strip()
    assert suggest(SAFETY, text.replace("surveillance", "surveilance"))[0].value == "absent"
    assert read(SAFETY, None).status == "missing"
    assert read(ATTRIBUTION, "Previous studies used paired observations.").value == "previous"
    assert read(ATTRIBUTION, "This trial used paired observations.").value == "current"
    assert read(ATTRIBUTION, "They used paired observations.").value is None


def test_independent_source_and_provenance():
    answer = resolve(A, [B, B], cutoff=NOW)
    assert answer["refs"] == [B.ref] and answer["value"] == "female"
    assert answer["evidence"][A.ref]["reading"]["raw"] == A.raw
    assert answer["evidence"][A.ref]["reading"]["value"] is None
    assert answer["evidence"][B.ref]["reading"]["raw"] == B.raw
    assert resolve(A, [replace(B, raw="male")], cutoff=NOW)["status"] == "ambiguous"
    assert resolve(replace(A, raw="male"), [B], cutoff=NOW)["status"] == "conflict"
    with pytest.raises(ValueError):
        resolve(A, [B, replace(B, raw="male")], cutoff=NOW)


@pytest.mark.parametrize("override", [
    dict(lineage="one"), dict(origin="model"), dict(origin="derived"), dict(document="doc1", path="other"),
    dict(start=date(2026, 10, 1)), dict(start=date(2025, 1, 1), end=NOW),
    dict(raw="femle"), dict(field="comparison.pairing"), dict(raw=None),
    *[dict(scope=replace(SCOPE, **{field: "other"})) for field in Scope.__annotations__],
])
def test_no_confirmation_from_ineligible_source(override):
    answer = resolve(A, [replace(B, **override)], cutoff=NOW)
    assert answer["value"] is None and not answer["refs"] and answer["excluded"]


def test_distinct_conflict_sources_no_vote():
    c = replace(B, document="doc3", raw="male", lineage="three")
    x = resolve(A, [B, B, c], cutoff=NOW)
    assert x == resolve(A, [c, B], cutoff=NOW)
    assert x["status"] == "conflict" and x["value"] is None and set(x["refs"]) == {B.ref, c.ref}
    assert resolve(A, [B, replace(c, lineage=A.lineage)], cutoff=NOW)["status"] == "conflict"
    with pytest.raises(ValueError):
        resolve(replace(A, origin="model"), [B], cutoff=NOW)


def test_constraints_require_explicit_scope_and_compatible_counts():
    a = replace(A, field="plan.allocation", origin="reviewed_field", raw="90 total in 3 equal arms")
    b = replace(B, field="plan.allocation", raw="30 per arm")
    assert check_plan(a, b, cutoff=NOW)["status"] == "compatible"
    assert check_plan(b, replace(a, raw="99 total in 3 equal arms"), cutoff=NOW)["status"] == "conflict"
    assert check_plan(b, replace(a, raw="99 total in 3 arms"), cutoff=NOW)["status"] == "unparsed"
    assert check_plan(replace(a, field="plan.monitoring", raw="validated monitoring=absent"),
                      replace(b, field="plan.monitoring", raw="No monitoring planned"), cutoff=NOW)["status"] == "compatible"
    with pytest.raises(ValueError):
        check_plan(a, replace(b, scope=replace(SCOPE, arm="C")), cutoff=NOW)


def test_changed_baseline_stops(tmp_path):
    p = tmp_path / "previous"
    p.write_bytes(b"{}")
    with pytest.raises(ValueError, match="baseline"):
        support_p1.report(p)


def test_competing_edits_do_not_silently_select_a_value():
    observed = replace(A, raw="emale")
    answer = resolve(observed, [], cutoff=NOW)
    assert answer["status"] == "ambiguous" and answer["value"] is None
    assert {s["value"] for s in answer["suggestions"]} == {"female", "male"}
    assert answer["evidence"][observed.ref]["reading"]["status"] == "unparsed"
    assert resolve(observed, [replace(B, lineage=observed.lineage)], cutoff=NOW)["status"] == "ambiguous"
    for label in ("female", "male"):
        confirmed = resolve(observed, [replace(B, raw=label)], cutoff=NOW)
        assert confirmed["value"] == label and confirmed["refs"] == [B.ref]
