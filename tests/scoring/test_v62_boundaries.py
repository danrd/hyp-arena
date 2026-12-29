"""Frozen F2/G.7 controls and additional synthetic regression checks."""
from decimal import Decimal
from itertools import product
from unittest.mock import patch

import pytest

from hyparena import prespec
from hyparena.card.models import ClaimVerification
from hyparena.scoring import applicability, rules_v4, rules_v5
from hyparena.scoring.interval_claim import assess_interval
from hyparena.tools import compounds
from scripts.validation import boundary_grid as grid


def decide(low, high, op=">=", target=5, **changes):
    options = dict(operator=op, target=target, scale="difference", orientation="forward")
    return assess_interval(low, high, **(options | changes))


def test_frozen_grid_and_known_historical_prediction_error():
    report = grid.run(prespec.load(grid.SPEC))
    assert len(report["cases"]) == 43
    # The unmodified legacy admission guard downgrades a missing contrast
    # before the raw gate. Preserve the unsuccessful prediction in the report.
    assert report["failures"] == ["gates/unknown_with_id/legacy"]
    original = report["cases"]["gates/unknown_with_id"]
    assert original["legacy"]["gate"] == original["v62a"]["gate"] == "pass"
    assert original["legacy"]["A"] > 0 and original["v62a"]["A"] == 0
    extra = report["exploratory_with_contrast"]
    assert extra["legacy"]["gate"] == "filtered" and extra["v62a"]["gate"] == "pass"


@pytest.mark.parametrize("low,high,options,reason", [
    (None, 5, {}, "missing_interval"),
    (1, None, {}, "missing_interval"),
    (5, 6, {"target": None}, "missing_target"),
    (5, 6, {"orientation": "unknown"}, "unknown_orientation"),
    (5, 6, {"scale": "unknown"}, "unknown_scale"),
    (5, 6, {"rounding_ambiguous": True}, "ambiguous_rounding"),
    (5, 6, {"operator": "=="}, "unsupported_operator"),
    (1, 2, {"operator": "abs_lt", "scale": "ratio"}, "unsupported_operator"),
    (-1, 2, {"operator": "abs_lt", "target": 0}, "invalid_margin"),
    (5, 4, {"orientation": "reverse"}, "unordered_interval"),
    (0, 5, {"scale": "ratio", "orientation": "reverse"}, "nonpositive_ratio"),
    (1, 2, {"scale": "ratio", "target": -1}, "nonpositive_ratio"),
    (0, float("inf"), {}, "invalid_number"),
    (0, Decimal("NaN"), {}, "invalid_number"),
    (True, 5, {}, "invalid_number"),
    (1, "n/a", {}, "invalid_number"),
    (4, 10, {}, "direction_only"),
])
def test_abstention_is_explicit(low, high, options, reason):
    decision = decide(low, high, **options)
    assert (decision.sign, decision.reason) == (0, reason)


def test_mirrored_scale_and_reversed_group_order_are_distinct():
    mirror = {">=": "<=", ">": "<", "<": ">", "<=": ">="}
    for lo, hi, t, op in product(range(-2, 3), range(-2, 3), range(-2, 3), mirror):
        if lo > hi:
            continue
        direct = decide(lo, hi, op, t)
        assert decide(-hi, -lo, op, t, orientation="reverse") == direct
        assert decide(-hi, -lo, mirror[op], -t) == direct


def test_reciprocal_comparison_does_not_round_to_a_threshold():
    earlier = "0.33333333333333333333333333333333333333"
    result = decide(2, 3, ">", earlier, scale="ratio", orientation="reverse")
    assert result.sign == 1


@pytest.mark.parametrize("family", ["intervals", "gates", "routing"])
def test_missing_or_repeated_cases_fail(family):
    spec = prespec.load(grid.SPEC)
    spec[family][1] = spec[family][0]
    with pytest.raises(ValueError, match="controls"):
        grid.run(spec)
    spec[family].pop()
    with pytest.raises(ValueError, match="controls"):
        grid.run(spec)


def multiple_outcomes():
    card = grid.pilot.eg.make_base_card()
    c1 = card.claims[0]
    c2 = c1.model_copy(update=dict(id="c2", primary=False, qualifiers=dict(species="human", measure="grip strength")))
    bg = c1.model_copy(update=dict(id="b1", role="premise", link=None, part="premise", primary=False,
                                  chain_role="background", chain_roles=["background"]))
    card.claims = [bg, c1, c2]
    base = grid.pilot.pair("null", 80, "copy")[0]
    r = dict(base, relation_to_claim="direct_support", outcome_measure="walking speed")
    s = dict(r, outcome_measure=" GRIP   STRENGTH ", quote=f"{grid.pilot.eg.DRUG} had no effect on grip strength versus placebo.")
    return card, [ClaimVerification(id="b1", evidence=[r, s]), ClaimVerification(id="c1"), ClaimVerification(id="c2")]


def test_d6_distinct_measures_in_same_article_and_repeated_route():
    card, cvs = multiple_outcomes()
    checks = applicability.Checks()
    route = rules_v4._route_background_null_trials_to_outcome
    assert len(route(card, cvs, checks=checks)) == 2
    assert [len(cv.counterevidence) for cv in cvs] == [0, 1, 1]
    assert not route(card, cvs, checks=checks)
    assert [len(cv.counterevidence) for cv in cvs] == [0, 1, 1]


def test_missing_destination_cannot_redirect_to_first_link():
    card, cvs = multiple_outcomes()
    cvs[0].evidence.pop(0)
    with patch.object(compounds, "lookup", return_value=None):
        out = rules_v5.evaluate(card, cvs[:2], policy_id="v62a")
    assert not out.routed_contradicting_alt_pmids
    assert out.chain_summary["by_claim"]["c1"]["n_routed"] == 0
    assert any(e["reason"] == "missing_target_verification" and e["target_id"] == "c2"
               for e in out.applicability_trace)


def test_historical_first_destination_is_reproducible():
    with patch.object(compounds, "lookup", return_value=None):
        for rev, expected in [(False, "c1"), (True, "c2")]:
            result = grid.route_case(("walking speed", "grip strength"), "", rev, policy="legacy")
            assert result["targets"] == [expected]
