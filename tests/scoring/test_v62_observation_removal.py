"""Canonical spec §5.11. Source and observation withdrawals must differ."""
from copy import deepcopy
from dataclasses import replace

import pytest

from hyparena.card.models import ClaimVerification, EvidenceRecord, ProposedAlternative
from scripts.validation import independence_grid as pilot
from scripts.validation.observation_removal import Links, replay, snapshot_id, without
from scripts.validation.publication_sensitivity import Snapshot, evaluate


def fixture(copies=1, reverse=False, omit=None):
    card = pilot.eg.make_base_card()
    first = card.claims[0]
    card.claims.extend([
        first.model_copy(deep=True, update=dict(id="c2", primary=False,
            qualifiers=dict(species="human", measure="grip strength"))),
        first.model_copy(deep=True, update=dict(id="b1", role="premise", link=None, part="premise",
            primary=False, chain_role="background", chain_roles=["background"])),
    ])
    cvs = [ClaimVerification(id=c.id, search_state="searched_with_records") for c in card.claims]
    alt = ClaimVerification(id="a1")
    a, (_, other) = pilot.pair("null", 160, "second_report")
    a = dict(a, outcome_measure="walking speed")
    other = dict(other, outcome_measure="walking speed")
    b = dict(pilot.pair("support", 160, "copy")[0], outcome_measure="grip strength",
             quote="A different finding for grip strength.")
    if omit != "A":
        cvs[0].counterevidence = [EvidenceRecord(**a) for _ in range(copies)] + [EvidenceRecord(**other)]
        cvs[2].evidence = [EvidenceRecord(**dict(a, relation_to_claim="direct_support"))]
        alt.evidence = [EvidenceRecord(**dict(a, relation_to_claim="direct_support")) for _ in range(copies)]
    if omit != "B":
        cvs[1].evidence = [EvidenceRecord(**b)]
        alt.evidence.append(EvidenceRecord(**b))
    if reverse:
        alt.evidence.reverse()
        cvs[0].counterevidence.reverse()
    card.proposed_alternatives = [ProposedAlternative(
        id="a1", subject={"label": "training"}, relation="promotes", object={"label": "mobility"},
        support_pmids=["95000001"])]
    raw = Snapshot(card, cvs, {"a1": alt}, search_log={"c1": dict(state="with_records", n_found=8)})
    return raw


def annotations(raw, copies, reverse):
    rows = {f"claims[0].counterevidence[{i}]": "A" for i in range(copies + 1)}
    rows["claims[1].evidence[0]"] = "B"
    rows["claims[2].evidence[0]"] = "A"
    for i in range(copies + 1):
        rows[f"alternatives[a1].evidence[{i}]"] = "B" if i == (0 if reverse else copies) else "A"
    return Links(snapshot_id(raw), rows, {"proposed_alternatives[0].support_pmids[0]": frozenset({"A", "B"})})


@pytest.mark.parametrize("copies", [1, 2, 5])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("target", ["A", "B"])
def test_remove_only_annotated_observation(copies, reverse, target):
    raw = fixture(copies, reverse)
    links = annotations(raw, copies, reverse)
    frozen = deepcopy(raw)
    expected = fixture(copies, reverse, target)
    child, paths = without(raw, links, target)
    assert child == expected
    assert len(paths) == (2 * copies + 2 if target == "A" else 2)
    result, removed = replay(raw, links, target)
    assert (result, removed) == replay(raw, links, target)
    assert result == evaluate(expected) and removed == paths
    assert result.score["gate"] == ("pass" if target == "A" else "filtered")
    assert len(result.packet) == (1 if target == "A" else 2)
    assert all(("grip strength" in paper["text"]) == (target == "A") for paper in result.packet)
    assert raw == frozen


def test_remove_exclusive_citation_and_keep_shared_one():
    raw = fixture()
    raw.card.proposed_alternatives[0].support_pmids.append("95000002")
    links = annotations(raw, 1, False)
    links.citations["proposed_alternatives[0].support_pmids[1]"] = frozenset({"A"})
    child, paths = without(raw, links, "A")
    assert child.card.proposed_alternatives[0].support_pmids == ["95000001"]
    assert paths[-1] == "proposed_alternatives[0].support_pmids[1]"


def test_reject_incomplete_stale_and_ambiguous_links():
    raw = fixture()
    links = annotations(raw, 1, False)
    key = next(iter(links.citations))
    for bad in [replace(links, rows={}), replace(links, citations={}),
                replace(links, citations={key: frozenset({"missing"})}),
                replace(links, rows={**links.rows, "claims[1].evidence[0]": ["A","B"]}),
                replace(links, rows={**links.rows, "extra": "A"})]:
        with pytest.raises(ValueError):
            without(raw, bad, "A")
    raw.claims[0].counterevidence.reverse()
    with pytest.raises(ValueError, match="Stale"):
        without(raw, links, "A")


@pytest.mark.parametrize("copies", [1, 2, 5])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("independent", [False, True])
def test_group_removal(copies, reverse, independent):
    from scripts.validation.observation_removal import without_group

    raw = fixture(copies, reverse)
    links = annotations(raw, copies, reverse)
    expected_card = raw.card.model_copy(deep=True)
    expected_card.proposed_alternatives[0].support_pmids = []
    expected = Snapshot(expected_card,
                        [ClaimVerification(id=c.id, search_state="searched_with_records") for c in raw.claims],
                        {"a1": ClaimVerification(id="a1")}, search_log=deepcopy(raw.search_log))
    rows = dict(links.rows)
    if independent:
        other = pilot.pair("support", 160, "independent")[1][1]
        other.update(record_id="PMID:95000003", lab_or_cohort="PMID:95000003")
        for snap in (raw, expected):
            snap.claims[0].evidence.append(EvidenceRecord(**other))
        rows["claims[0].evidence[0]"] = "C"
    links = replace(links, rows=rows, snapshot_id=snapshot_id(raw))
    original = deepcopy(raw)
    child, paths = without_group(raw, links, frozenset({"A", "B"}))
    assert len(paths) == 2 * copies + 5
    assert child == expected
    result = evaluate(child)
    assert result == evaluate(expected)
    assert result.search() == evaluate(raw).search()
    assert result.score["chain_summary"]["by_claim"]["c1"]["n_voting"] == int(independent)
    assert len(result.packet) == int(independent)
    assert original == raw


def test_group_refuses_partial_match():
    from scripts.validation.observation_removal import without_group

    raw = fixture()
    links = annotations(raw, 1, False)
    for targets in (frozenset(), frozenset({"A", "missing"})):
        with pytest.raises(ValueError, match="Unknown"):
            without_group(raw, links, targets)


@pytest.mark.parametrize("count", [1, 2, 3])
@pytest.mark.parametrize("copies", [1, 2])
def test_minimum_group_removal(count, copies):
    from scripts.validation.observation_removal import gate_sensitivity

    raw = Snapshot(pilot.eg.make_base_card(), [ClaimVerification(id="c1")])
    base = pilot.pair("null", 160, "copy")[0]
    rows, groups = {}, {}
    records = raw.claims[0].counterevidence
    for i in range(1, count + 1):
        groups[f"g{i}"] = frozenset({f"o{i}"})
        for j in range(copies):
            pid = f"PMID:950000{i}{j}"
            rows[f"claims[0].counterevidence[{len(records)}]"] = f"o{i}"
            records.append(EvidenceRecord(**dict(base, record_id=pid, lab_or_cohort=pid,
                                                  cohort_or_trial_id=f"NCT{i:08}")))
    links = Links(snapshot_id(raw), rows, {})
    frozen = deepcopy(raw)
    result = gate_sensitivity(raw, links, groups)
    assert result == gate_sensitivity(raw, links, dict(reversed(groups.items())))
    assert result["gate"] == "filtered" and result["checked"] == count * (count + 1) // 2
    assert result["minimum"] == (count if count <= 2 else None)
    assert result["witnesses"] == ([sorted(groups)] if count <= 2 else [])
    assert result["status"] == ("changed" if count <= 2 else "no_change_through_two")
    for run in result["scenarios"]:
        assert len(run["removed"]) == len(run["groups"]) * copies
        assert (run["gate"] == "pass") == (len(run["groups"]) == count)
    assert raw == frozen


def test_incomplete_or_overlapping_partition_cannot_claim_a_minimum():
    from scripts.validation.observation_removal import gate_sensitivity

    raw = fixture()
    links = annotations(raw, 1, False)
    for groups in ({"x": frozenset("A")}, {"x": frozenset("AB"), "y": frozenset("B")}):
        with pytest.raises(ValueError):
            gate_sensitivity(raw, links, groups)
