"""F5. The search record precedes scoring, even when the last usable vote disappears."""
from unittest.mock import patch

import pytest

from hyparena.card.models import ClaimVerification
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation import independence_grid as grid


@pytest.fixture(autouse=True)
def offline():
    with patch.object(compounds, "lookup", return_value=None):
        yield


def score(*, log=None, card=None, **fields):
    cv = ClaimVerification(id="c1", **fields)
    return rules_v5.evaluate(card or grid.eg.make_base_card(), [cv], policy_id="v62a",
                             search_log={"c1": log} if log else None)


def report(result):
    return result.chain_summary["by_claim"]["c1"]


def test_search_with_records_survives_identity_and_applicability_rejections():
    good = grid.pair("support", 160, "copy")[0]
    result = score(search_state="searched_with_records", evidence=[
        dict(good, reports_trial="NCT00000002"), dict(good, species="mouse"),
        dict(good, flags=["retracted"]), dict(good, relation_to_claim="related"),
    ])
    item = report(result)
    assert item["search_state"] == "with_records" and item["n_found"] is None
    assert item["n_input"] == 4 and item["n_applicable"] == item["n_voting"] == 0
    assert item["excluded_by_reason"] == dict(id_conflict=1, species_mismatch=1, unusable=1, transfer_not_verified=1)
    assert result.chain_summary["outcome"]["status"] == item["balance"] == "no_applicable_evidence"
    assert result.coverage == 0


@pytest.mark.parametrize("old,new", [
    ("unchecked", "unknown"), (None, "unknown"), ("searched_empty", "empty"),
    ("searched_with_records", "with_records"),
])
def test_old_search_flags_are_not_counts(old, new):
    item = report(score(search_state=old))
    assert item["search_state"] == new and item["n_found"] is None


@pytest.mark.parametrize("state", ["failed", "not_run", "empty"])
def test_logged_search_states_stay_distinct(state):
    log = dict(state=state, n_found=0 if state == "empty" else None)
    item = report(score(log=log))
    assert item["search_state"] == state and item["n_found"] == log["n_found"]


def test_log_does_not_change_weights_or_legacy():
    rec = grid.pair("support", 160, "copy")[0]
    result = score(evidence=[rec], log=dict(state="with_records", n_found=9, partial_errors=["timeout"]))
    item = report(result)
    assert item["n_found"] == 9 and item["partial_errors"] == ["timeout"]
    assert item["n_input"] == item["n_applicable"] == item["n_voting"] == 1
    assert result.links == score(evidence=[rec]).links
    card = grid.eg.make_base_card()
    assert "by_claim" not in rules_v5.evaluate(card, []).chain_summary
    with pytest.raises(ValueError):
        rules_v5.evaluate(card, [], search_log={})
    with pytest.raises(ValueError):
        score(log=dict(state="empty", n_found=4))


def test_review_and_duplicate_accounting():
    row = grid.pair("support", 160, "copy")[0]
    result = score(evidence=[row, row, dict(row, design="meta_analysis", cohort_or_trial_id="NCT00000003")])
    item = report(result)
    assert item["n_applicable"] == 3 and item["n_voting"] == 1
    assert item["group_ids"] == ["registry:" + grid.TRIAL]
    assert item["excluded_by_reason"] == {"review_overlap": 1, "same_group": 1}
    assert round(item["F"], 3) == result.links["c1"][3] and item["A"] == 0


def test_relation_filter_cannot_silently_discard_a_transfer():
    row = dict(grid.pair("support", 160, "copy")[0], relation_to_claim="related", system="in_vitro",
               qualifiers_match=dict(intervention_match="class", species="yes", comparator="yes"))
    result = score(no_stance=[row], search_state="searched_with_records")
    assert report(result)["excluded_by_reason"] == {"stage_filter": 1}
    assert report(result)["n_applicable"] == 0


def test_against_weight_is_not_necessarily_refutation():
    weak = grid.pair("null", 80, "copy")[0]
    for n, expected in [(80, False), (500, True)]:
        result = score(counterevidence=[dict(weak, n_total=n)])
        item = report(result)
        assert item["balance"] == "against" and item["strong_refutation"] is expected
        assert (result.gate == "filtered") is expected


def test_equal_rounded_weights_are_not_a_conflict_unless_equal_before_rounding():
    # N=300 or above saturates positive precision. Very large N saturates null power.
    plus = grid.pair("support", 300, "copy")[0]
    minus = dict(grid.pair("null", 5000, "copy")[0], cohort_or_trial_id="NCT00000002")
    exact = score(evidence=[plus], counterevidence=[minus])
    assert report(exact)["balance"] == "balanced_conflict"
    assert exact.chain_summary["outcome"]["status"] == "balanced_conflict"
    assert exact.coverage == 1 and report(exact)["n_voting"] == 2
    close = score(evidence=[plus], counterevidence=[dict(minus, n_total=800)])
    assert close.links["c1"][3:] == [1, 1]
    assert report(close)["F"] > report(close)["A"] and report(close)["balance"] == "for"


def test_role_with_different_search_outcomes_is_mixed():
    card = grid.eg.make_base_card()
    card.claims.append(card.claims[0].model_copy(update=dict(id="c2", primary=False)))
    result = score(card=card, search_state="searched_empty")
    assert result.chain_summary["outcome"]["status"] == "mixed"
    assert result.chain_summary["by_claim"]["c2"]["search_state"] == "unknown"


def test_rejected_transfers_separate_missing_and_different_comparators():
    row = dict(grid.pair("support", 160, "copy")[0], relation_to_claim="related")
    attempts = [dict(row, qualifiers_match=qm) for qm in [
        {}, {"comparator": "no"}, {"comparator_match": "n/a"},
        {"comparator": "yes", "comparator_match": "no"},
    ]]
    item = report(score(no_stance=attempts))
    assert item["excluded_by_reason"] == {"transfer_not_verified": 4}
    assert item["rejected_transfer_comparators"] == {"absent": 1, "no": 1, "n/a": 1, "conflict": 1}


def background_score(record):
    card = grid.eg.make_base_card()
    bg = card.claims[0].model_copy(update=dict(id="b1", role="premise", link=None, part="premise",
                                               chain_role="background", chain_roles=["background"], primary=False))
    card.claims.append(bg)
    cvs = [ClaimVerification(id="b1", evidence=[record]), ClaimVerification(id="c1", search_state="searched_empty")]
    return rules_v5.evaluate(card, cvs, policy_id="v62a")


def test_routed_finding_is_not_a_search_hit():
    row = dict(grid.pair("null", 160, "copy")[0], relation_to_claim="direct_support")
    item = report(background_score(row))
    assert item["search_state"] == "empty" and item["n_input"] == 0
    assert item["n_routed"] == item["n_applicable"] == item["n_voting"] == 1
    assert item["balance"] == "against" and not item["strong_refutation"]


def test_background_admitted_without_a_gate_vote():
    row = dict(grid.pair("support", 160, "copy")[0], relation_to_claim=None)
    summary = background_score(row).chain_summary
    item = summary["by_claim"]["b1"]
    assert item["balance"] == "no_vote" and item["n_applicable"] == 1 and item["n_voting"] == 0
    assert item["excluded_by_reason"] == {"background_ineligible": 1}
    assert summary["background_gate"]["gate_ok"]


def with_missing_step():
    card = grid.eg.make_base_card()
    card.claims.append(card.claims[0].model_copy(update=dict(
        id="step", role="mechanism", link="pathway", primary=False, required_for_balance=True,
        chain_role="mechanism", chain_roles=["mechanism", "novel_contribution"])))
    return card


@pytest.mark.parametrize("finding,side", [("support", "evidence"), ("null", "counterevidence")])
def test_covered_balance_keeps_original_slots_and_signs(finding, side):
    data = {side: [grid.pair(finding, 160, "copy")[0]]}
    full = score(**data)
    partial = score(card=with_missing_step(), **data)
    assert partial.coverage_counts == (1, 2)
    assert partial.chain_state_covered == full.chain_state_covered == full.chain_state
    assert partial.chain_state == pytest.approx(full.chain_state / 2 if finding == "support" else full.chain_state,
                                                abs=0.0001)
    slots = partial.as_dict()["chain_summary"]["balance_slots"]
    assert len(slots) == 2 and sum(s["state"] is not None for s in slots) == 1
    assert next(s for s in slots if s["claim_ids"] == ["step"])["state"] is None


def test_no_coverage_is_distinct_from_a_balanced_conflict():
    assert score().chain_state_covered is None
    plus = grid.pair("support", 300, "copy")[0]
    minus = dict(grid.pair("null", 5000, "copy")[0], cohort_or_trial_id="NCT00000002")
    equal = score(evidence=[plus], counterevidence=[minus])
    assert equal.chain_state_covered == 0 and equal.coverage == 1
    assert "chain_state_covered" not in rules_v5.evaluate(grid.eg.make_base_card(), []).as_dict()
