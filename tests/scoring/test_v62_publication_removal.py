"""One paper can appear in several roles. No edits to the search history."""
from copy import deepcopy
from unittest.mock import patch

import pytest

from hyparena import prespec
from scripts.validation import publication_grid as grid
from scripts.validation.publication_sensitivity import UnresolvedSource, evaluate, sensitivity, withdraw


def fixture(name, copies=1):
    case, = [c for c in prespec.load(grid.SPEC)["cases"] if c[0] == name]
    return grid.fixture(case, copies)


def test_frozen_source_grid():
    report = grid.run(prespec.load(grid.SPEC))
    assert len(report["cases"]) == 48 and not report["failures"]
    cases = report["cases"]
    assert cases["transfer/1"]["claims"]["c1"]["F"]["delta"] < 0
    assert cases["d6/1"]["claims"]["c1"]["n_routed"]["delta"] == -1
    assert cases["second_route/1"]["claims"]["c1"]["n_routed"]["after"] == 1
    assert cases["second_report/1"]["claims"]["c1"]["n_voting"]["after"] == 1
    assert cases["direct_null/1"]["chain_transition"] == "to_zero"
    assert cases["unblock/1"]["chain_transition"] == "sign_reversal"
    assert cases["alternative/1"]["I_basis"] == ["literature_supported", "proposed_prior_fallback"]
    assert cases["alternative_retained/1"]["I_basis"] == ["literature_supported"] * 2
    assert cases["absent/1"]["reason"] == "absent"


@pytest.mark.parametrize("key", ["cases", "copies"])
def test_missing_or_duplicate_manifest_entry(key):
    spec = prespec.load(grid.SPEC)
    spec[key][1] = spec[key][0]
    with pytest.raises(ValueError, match="controls"):
        grid.run(spec)


@pytest.mark.parametrize("target", ["", "PMID:", "NCT00000001", "PMID:1 PMID:2", "95 000001"])
def test_no_fuzzy_id(target):
    with pytest.raises(ValueError, match="complete PMID"):
        fixture("support").without(target)


def test_all_roles_and_repeated_raw_references():
    raw = fixture("all_sides", 5)
    raw.alternatives["a2"] = raw.alternatives["a1"]
    child, paths = raw.without(grid.PMID)
    assert len(paths) == len(set(paths)) == 45
    assert "alternatives[a2].no_stance[4]" in paths
    assert child.publications() == ["95000002"]
    child.claims[0].evidence[0].flags.append("test")
    assert not raw.claims[0].evidence[-1].flags
    assert raw.card.proposed_alternatives[0].support_pmids == grid.FORMS


def test_recompute_with_all_witnesses_and_no_search_changes():
    raw = fixture("pooled")
    frozen = deepcopy(raw)
    with patch("hyparena.card.llm.ask", side_effect=AssertionError):
        report = sensitivity(raw)
    assert report == sensitivity(raw)
    assert raw == frozen
    assert report["n_checked"] == 2 and not report["skipped"]
    assert report["maxima"]["chain_state"]["witnesses"] == ["95000001", "95000002"]
    assert report["maxima"]["coverage"]["absolute_delta"] == 0
    for entry in report["scenarios"].values():
        assert entry["gate_transition"] == ["filtered", "pass"]
        assert entry["rank"] is entry["novelty_score"] is None
        assert entry["metrics"]["chain_state"]["delta"] == 0.2318
    child, _ = withdraw(raw, "95000001")
    search = child.search()["c1"]
    assert search["partial_errors"] == ["timeout"] and search["n_found"] == 7


def test_no_observations_is_not_a_zero_effect_estimate():
    out = sensitivity(fixture("support", 0))
    assert not out["scenarios"] and not out["skipped"]
    assert out["maxima"]["coverage"] == dict(absolute_delta=None, witnesses=[])


@pytest.mark.parametrize("fields,reason", [
    ({"linked_pmid": "95000002"}, "conflicting_pmids"),
    ({"source": "ClinicalTrials.gov", "record_id": "NCT00000001", "linked_pmid": grid.PMID}, "uncertain_link"),
    ({"record_id": "PMID:95000002", "primary_record": "PMID:95000001"}, "dependent_primary_record"),
])
def test_unresolved_source_abstains_without_partial_removal(fields, reason):
    raw = fixture("two_outcomes")
    row = raw.claims[1].evidence[0]
    raw.claims[1].evidence[0] = row.model_copy(update=fields)
    frozen = deepcopy(raw)
    out = sensitivity(raw)
    assert out["skipped"][grid.PMID] == reason
    assert grid.PMID not in out["scenarios"]
    assert raw == frozen


def test_foreign_number_is_not_a_pmid_and_packet_collision_is_visible():
    raw = fixture("support")
    cv = raw.claims[0]
    cv.evidence.append(cv.evidence[0].model_copy(update=dict(record_id=grid.PMID, source="DrugAge")))
    child, _ = raw.without(grid.PMID)
    assert len(child.claims[0].evidence) == 1
    assert child.claims[0].evidence[0].source == "DrugAge"
    with pytest.raises(UnresolvedSource, match="packet_id_collision"):
        withdraw(raw, grid.PMID)


def test_removing_article_does_not_remove_registry_with_matching_trial_id():
    raw = fixture("direct_null")
    raw.unposted_trials = [dict(nct_id=grid.pilot.TRIAL, brief_title="Independent registry entry")]
    before = evaluate(raw)
    after, report = withdraw(raw, grid.PMID, before)
    assert len(before.packet) == 2 and report["packet_changed"]
    assert [row["source_id"] for row in after.packet] == [grid.pilot.TRIAL]
