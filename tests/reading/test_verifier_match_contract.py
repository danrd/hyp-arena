"""Tests for verifier.py match-field contract (#v62-i5): no silent default to exact,
and distinct preservation of missing / empty / unknown / invalid states."""
from __future__ import annotations

from pathlib import Path
import yaml

from hyparena.card.models import EvidenceRecord, HypothesisCard
from hyparena.reading import verifier
from hyparena.scoring import field_state, v62_candidate
from hyparena.tools import pubmed


def _resveratrol_card() -> HypothesisCard:
    p = Path(__file__).parents[1] / "fixtures" / "cards" / "ex5_resveratrol_endpoint.yaml"
    return HypothesisCard.model_validate(yaml.safe_load(p.read_text(encoding="utf-8"))["card"])


def _stub_verify(monkeypatch, record_payload: dict, abstract_text: str | None = None):
    abs_obj = {
        "pmid": "1",
        "title": "Resveratrol extends lifespan in mice.",
        "year": "2020",
        "pubtypes": ["Journal Article"],
        "abstract": abstract_text or "Resveratrol significantly extends median lifespan of mice by 12%.",
        "first_author": "X",
        "journal": "J",
    }
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1"])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": abs_obj})
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    monkeypatch.setattr(verifier, "ask", lambda *a, **k: ({"records": [record_payload]}, "fake"))
    card = _resveratrol_card()
    return card, verifier.verify_claim(None, "google", frozenset(), card.claims[0], card)


def test_missing_intervention_match_is_not_defaulted_to_exact(monkeypatch):
    """#v62-i5: When the reader omits intervention_match, do NOT silently write 'exact'."""
    payload = {
        "pmid": "1",
        "quote": "Resveratrol significantly extends median lifespan of mice by 12%.",
        "quote_role": "finding",
        "stance": "supports",
        "effect": "increase",
        "endpoint": "lifespan",
        "species": "mouse",
        "qualifiers_match": {"species": "yes", "population": "yes", "comparator": "yes"},
    }
    card, cv = _stub_verify(monkeypatch, payload)
    rec = cv.evidence[0]
    assert "intervention_match" not in rec.qualifiers_match
    assert rec.fields["match_state:intervention_match"] == "missing"

    # Layer 1 field_state sees it as technical:missing rather than known:exact
    states = {s.field: s for s in field_state.resolve(rec, None)}
    assert (states["intervention"].state, states["intervention"].problem) == ("technical", "missing")

    # And Layer 2 v62_candidate flags u_inputs >= 0.50 on chain_state rather than taking intervention as exact
    rec_for_eval = rec.model_copy(update={"comparison": "between_groups", "design": "animal", "n_total": 80})
    cv_eval = cv.model_copy(update={"evidence": [rec_for_eval]})
    res = v62_candidate.evaluate_candidate(card, [cv_eval])
    assert res.coverage == 1.0
    assert res.axes["chain_state"].u_inputs >= 0.50
    assert any("intervention" in r for r in res.axes["chain_state"].reasons)


def test_unknown_and_invalid_qualifiers_are_kept_distinct(monkeypatch):
    """#v62-i5: unknown, empty, and invalid values in qualifiers_match and intervention_match are not dropped."""
    payload = {
        "pmid": "1",
        "quote": "Resveratrol significantly extends median lifespan of mice by 12%.",
        "quote_role": "finding",
        "stance": "supports",
        "effect": "increase",
        "endpoint": "lifespan",
        "species": "mouse",
        "intervention_match": "unknown",
        "qualifiers_match": {
            "species": "yes",
            "population": "unknown",
            "comparator": "partial",
            "dose": "",
        },
    }
    _, cv = _stub_verify(monkeypatch, payload)
    rec = cv.evidence[0]
    assert rec.qualifiers_match["intervention_match"] == "unknown"
    assert rec.qualifiers_match["population"] == "unknown"
    assert rec.qualifiers_match["comparator"] == "partial"
    assert rec.qualifiers_match["dose"] == ""
    assert rec.fields["match_state:intervention_match"] == "unknown"
    assert rec.fields["match_state:population"] == "unknown"
    assert rec.fields["match_state:comparator"] == "invalid:partial"
    assert rec.fields["match_state:dose"] == "empty"

    states = {s.field: s for s in field_state.resolve(rec, None)}
    assert states["intervention"].state == "unconfirmed"
    assert states["population"].state == "unconfirmed"
    assert (states["comparator"].state, states["comparator"].problem) == ("technical", "invalid")
    assert states["species"].state == "known"


def test_v18_outcome_match_preserves_missing_empty_unknown_invalid():
    """#v62-i5 (line 295): v18_fields keeps missing / empty / unknown / invalid distinct via match_field_states."""
    cases = [
        ({}, {}, ("technical", "missing"), "missing"),
        ({"outcome_match": ""}, {}, ("technical", "empty"), "empty"),
        ({"outcome_match": "unknown"}, {}, ("unconfirmed", ""), "unknown"),
        ({"outcome_match": "partial"}, {}, ("technical", "invalid"), "invalid:partial"),
        ({"outcome_match": "same"}, {}, ("known", ""), "given"),
    ]
    for r_in, paper_in, expected_fs, expected_ms in cases:
        rec = EvidenceRecord(
            source="PubMed",
            record_id="PMID:1",
            quote="Resveratrol increased lifespan.",
            qualifiers_match={"intervention_match": "exact", "species": "yes", "population": "yes", "comparator": "yes"},
        )
        verifier.v18_fields(rec, r_in, paper_in, "Resveratrol increased lifespan.")
        assert rec.fields["match_state:outcome_match"] == expected_ms
        st = {s.field: s for s in field_state.resolve(rec, None)}["outcome"]
        assert (st.state, st.problem) == expected_fs
