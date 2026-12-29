"""Partial T15. The same paper may be a precedent even when screened out of I."""
from unittest.mock import patch

import pytest

from hyparena import prespec
from hyparena.alternatives.alternatives_v3 import publication_id
from hyparena.novelty import novelty_v52 as novelty
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation import alternative_routes as grid


def fixture(name, copies=1):
    case, = [c for c in prespec.load(grid.SPEC)["cases"] if c[0] == name]
    return grid.fixture(case, copies)


def test_matrix_and_controls_that_must_change():
    result = grid.run(prespec.load(grid.SPEC))
    assert len(result["cases"]) == 144
    assert result["failures"] == []
    cases = result["originals"]
    assert cases["null_direct"]["I"] == cases["bare_evidence"]["I"] == 0
    assert cases["independent"]["I"] == cases["distinct"]["I"] > 0
    assert cases["positive"]["gate"] == "pass"
    assert cases["null_direct"]["gate"] == "filtered"
    assert cases["positive"]["I"] < cases["shared_positive"]["I"]


@pytest.mark.parametrize("key", ["cases", "copies", "runs"])
def test_matrix_requires_all_controls(key):
    spec = prespec.load(grid.SPEC)
    spec[key][1] = spec[key][0]
    with pytest.raises(ValueError, match="controls"):
        grid.run(spec)


@pytest.mark.parametrize("raw", ["NCT95000001", "PMCID:95000001", "XPMID:95000001", "95 000001",
                                 "PMID:95000001.", "９５０００００１", "PMID:1 PMID:2", ""])
def test_no_repairs_or_substring_matches(raw):
    assert not publication_id(raw)


def test_explicit_and_untyped_numbers_are_different():
    assert publication_id("  pmid: 95000001 ", source="PMC") == "95000001"
    assert publication_id("95000001", source="PubMed") == "95000001"
    assert not publication_id("95000001", source="DrugAge")
    card, cvs, alts = fixture("bare_evidence")
    with patch.object(compounds, "lookup", return_value=None):
        assert rules_v5.evaluate(card, cvs, alts).I > 0  # legacy requires the literal PMID: prefix
        assert rules_v5.evaluate(card, cvs, alts, policy_id="v62a").I == 0
        alts["a1"].evidence[0].source = "DrugAge"
        assert rules_v5.evaluate(card, cvs, alts, policy_id="v62a").I > 0


def test_screen_only_declared_direct_counterevidence():
    card, cvs, alts = fixture("lowercase_evidence", copies=2)
    card.proposed_alternatives[0].support_pmids = ["95000002"]
    with patch.object(compounds, "lookup", return_value=None):
        result = rules_v5.evaluate(card, cvs, alts, policy_id="v62a")
    assert result.I > 0 and not result.routed_contradicting_alt_pmids


def test_mixed_aliases_remove_only_contradicting_support():
    card, cvs, alts = fixture("distinct", copies=5)
    for record, variant in zip(alts["a1"].evidence, ["95000001", "PMID: 95000001", "pmid:95000001"]):
        record.record_id = variant
    with patch.object(compounds, "lookup", return_value=None):
        result = rules_v5.evaluate(card, cvs, alts, policy_id="v62a")
        baseline = rules_v5.evaluate(*fixture("independent"), policy_id="v62a")
    assert result.I == baseline.I > 0
    assert result.routed_contradicting_alt_pmids == {"a1": ["95000001"]}
    assert len(alts["a1"].evidence) == 6


def test_novelty_keeps_relative_annotations_and_verified_precedent():
    card, cvs, alts = fixture("shared")
    alts["a1"].evidence[1].qualifiers_match["intervention_match"] = "class"
    reverse = dict(reversed(alts.items()))
    original = novelty._packet_from_live(cvs, reverse)
    assert original == novelty._packet_from_live(cvs, reverse, policy_id="legacy")
    assert "intervention_match_by_slot" not in original[1]
    packet = novelty._packet_from_live(cvs, reverse, policy_id="v62a")
    assert packet == novelty._packet_from_live(cvs, alts, policy_id="v62a")
    assert packet[1]["intervention_match"] == ""
    assert packet[1]["intervention_match_by_slot"] == {"alt:a1": ["class"], "alt:a2": ["exact"]}
    assert packet[0]["slots"] == ["c1", "alt:a1"]
    assert packet[0]["text"] == cvs[0].counterevidence[0].quote
    with patch("hyparena.card.llm.ask", return_value=(grid.SIGNALS, None)) as ask:
        result = novelty.assess_novelty_v52(None, card, cvs, reverse, policy_id="v62a", biblio_fn=False)
    assert ask.call_args.kwargs["variables"]["papers"] == packet
    assert result["total_gap"] == 0 and result["n_papers_checked"] == 2


def test_unknown_packet_policy_rejected_before_model():
    with patch("hyparena.card.llm.ask") as ask, pytest.raises(ValueError, match="packet policy"):
        novelty.assess_novelty_v52(None, *fixture("shared"), policy_id="unknown")
    ask.assert_not_called()
