"""Synthetic regressions for the agreed subset of G/H. No live literature or rankings."""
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


def row(i=1, finding="support", n=160, **changes):
    record = grid.pair(finding, n, "copy")[0]
    pmid = f"PMID:9700000{i}"
    return dict(record, record_id=pmid, lab_or_cohort=pmid, cohort_or_trial_id="") | changes


def score(*, card=None, bg=None, policy="v62a", **sides):
    card = card or grid.eg.make_base_card()
    cvs = [ClaimVerification(id="c1", **sides)]
    if bg:
        card = card.model_copy(deep=True)
        card.claims.append(card.claims[0].model_copy(update=dict(
            id="b1", role="premise", link=None, part="premise", primary=False,
            chain_role="background", chain_roles=["background"])))
        cvs.append(ClaimVerification(id="b1", **bg))
    return rules_v5.evaluate(card, cvs, policy_id=policy)


@pytest.mark.parametrize("trial", ["ISRCTN00000001", "SYNTH Trial"])
@pytest.mark.parametrize("field", ["reports_trial", "cohort_or_trial_id"])
def test_case_and_field_do_not_make_a_second_trial(trial, field):
    a = row(1, "null", 80, reports_trial=trial)
    b = row(2, "null", 80, **{field: " " + trial.lower() + " "})
    one = score(counterevidence=[a])
    two = score(counterevidence=[a, b])
    assert one.links == two.links and two.gate == "pass"
    assert len({item["group_key"] for item in two.identity_trace}) == 1
    assert score(counterevidence=[a, row(2, "null", 80, reports_trial="ISRCTN00000002")]).gate == "filtered"


@pytest.mark.parametrize("flag", ["retracted", "retracted_pubmed"])
def test_unusable_primary_cannot_erase_summary_or_route_from_background(flag):
    summary = row(1, n=5000, design="meta_analysis")
    bad = row(2, n=20, flags=[flag])
    alone = score(evidence=[summary])
    result = score(evidence=[bad, summary])
    assert result.links == alone.links and result.coverage == 1
    assert result.reviews_deduplicated == 0
    bg = row(3, "null", flags=[flag], relation_to_claim="direct_support")
    assert not score(bg=dict(evidence=[bg])).routed_contradicting_alt_pmids


def test_background_reviews_are_resolved_before_gate():
    primary = row(1, "null", 80)
    summary = row(2, "null", 80, design="meta_analysis")
    both = score(bg=dict(counterevidence=[primary, summary]))
    assert both.gate == score(bg=dict(counterevidence=[primary])).gate == "pass"
    assert both.reviews_deduplicated == 1
    assert score(bg=dict(counterevidence=[row(1, "null", 500)])).gate_reason == "refuted_background"


@pytest.mark.parametrize("field", ["species", "species_match"])
@pytest.mark.parametrize("side,rel", [
    ("evidence", "direct_support"), ("counterevidence", "direct_contradiction"),
    ("counterevidence", None), ("counterevidence", "related"), ("no_stance", "related"),
])
def test_m6_on_both_sides(field, side, rel):
    mouse = row(finding="null" if side == "counterevidence" else "support", species="mouse",
                design="animal", qualifiers_match={"intervention_match": "exact", field: "no"},
                relation_to_claim=rel)
    result = score(**{side: [mouse]})
    assert result.coverage == 0 and result.gate == "pass" and result.links["c1"][3:] == [0, 0]
    assert any(t["reason"] == "species_mismatch" for t in result.applicability_trace)


def test_mouse_claim_keeps_its_own_study():
    card = grid.eg.make_base_card()
    card.claims[0].object.label = card.claims[0].qualifiers["species"] = "mouse"
    assert score(card=card, evidence=[row(design="animal", species="mouse")]).coverage == 1


@pytest.mark.parametrize("direction,opposite", [("increase", "decrease"), ("decrease", "increase")])
@pytest.mark.parametrize("design", ["rct", "meta_analysis"])
def test_mislabeled_sign_cannot_filter_or_block(direction, opposite, design):
    card = grid.eg.make_base_card()
    card.claims[0].qualifiers["direction"] = direction
    wrong = row(n=12, design=design, effect=direction, relation_to_claim="direct_contradiction")
    assert score(card=card, counterevidence=[wrong]).gate == "pass"
    valid = dict(wrong, effect=opposite)
    assert score(card=card, counterevidence=[valid]).gate == "filtered"
    assert score(card=card, counterevidence=[valid], evidence=[row(2, effect=opposite)]).gate == "filtered"
    assert score(card=card, counterevidence=[valid], evidence=[row(2, effect=direction)]).gate == "pass"


def test_trial_label_does_not_supply_missing_comparison():
    bad = row(1, "null", 500, comparison="unknown", reports_trial=grid.TRIAL)
    assert score(counterevidence=[bad]).gate == "pass"
    assert score(counterevidence=[bad, row(2, "null", 80)]).gate == "pass"


def related(**changes):
    return dict(row(2, relation_to_claim="related", qualifiers_match={
        "intervention_match": "same_class", "species": "yes", "comparator": "yes", "population": "yes",
    }), **changes)


def test_only_verified_class_transfer_is_recovered_symmetrically():
    for effect, side, index in [("increase", "evidence", 3), ("decrease", "counterevidence", 4)]:
        r = related(effect=effect)
        result = score(no_stance=[r])
        assert result.links["c1"][index] > 0 and result.gate == "pass"
        assert result.links == score(**{side: [r]}).links
        for bad in (dict(r, outcome_match="other"), dict(r, comparison="unknown"),
                    dict(r, qualifiers_match={"intervention_match": "class"}), dict(r, effect="unknown")):
            assert score(no_stance=[bad]).coverage == 0
    null = row(1, "null", 500)
    plus = score(no_stance=[related()], counterevidence=[null])
    assert plus.links["c1"][3] > 0 and plus.gate == "filtered"


def test_policy_is_local_and_leaves_historical_output_untouched():
    cv = ClaimVerification(id="c1", counterevidence=[row(1, "null", 500)], evidence=[related()])
    card = grid.eg.make_base_card()
    before = rules_v5.evaluate(card, [cv]).as_dict()
    candidate = rules_v5.evaluate(card, [cv], policy_id="v62a")
    assert candidate.method_version == "v6.2a" and candidate.policy_id == "v62a"
    assert before["gate"] == "pass" and candidate.gate == "filtered"
    assert rules_v5.evaluate(card, [cv]).as_dict() == before
    assert "applicability_trace" not in before and cv.evidence[0]._gate_eligible


def test_identity_pilot_same_inputs():
    from hyparena import prespec
    spec = prespec.load(grid.SPEC)
    result = grid.run(spec["identity_pilot"], "v62a")
    assert result["input_sha256"] == spec["identity_pilot_result"]["input_sha256"]
    assert len(result["pairs"]) == 24 and result["failed_pairs"] == 0


def test_m6_d6_is_checked_at_destination():
    bg = row(1, "null", species="rat", relation_to_claim="direct_support")
    result = score(bg=dict(evidence=[bg]))
    assert result.coverage == 0 and not result.routed_contradicting_alt_pmids
    assert any(t["side"] == "D6" for t in result.applicability_trace)
    assert score(bg=dict(evidence=[dict(bg, species="human")])).links["c1"][4] > 0


def test_unverified_direction_cannot_be_used_as_a_gate_shortcut():
    card = grid.eg.make_base_card()
    card.claims[0].relation = "other"
    minus = row(effect="decrease", relation_to_claim="direct_contradiction")
    assert score(card=card, counterevidence=[minus]).gate == "pass"
    bad_plus = row(2, "null", relation_to_claim="direct_support")
    assert score(evidence=[bad_plus], counterevidence=[minus]).gate == "filtered"


def test_rejected_direct_label_never_becomes_a_class_transfer():
    raw = related(relation_to_claim="direct_support")
    result = score(evidence=[raw])
    assert result.coverage == 0
    assert result.applicability_trace[0]["failed_checks"] == ["original_related"]
    raw = related()
    del raw["qualifiers_match"]["comparator"]
    result = score(no_stance=[raw])
    assert result.coverage == 0
    assert result.applicability_trace[0]["failed_checks"] == ["comparator"]
