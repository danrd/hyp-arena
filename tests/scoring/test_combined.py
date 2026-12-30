"""Order and interface of the experimental assembly. Invented rows, no weights and no gates."""
from dataclasses import replace
from pathlib import Path
import re
from unittest.mock import patch

import pytest

from hyparena.card.models import Claim, ClaimVerification
from hyparena.scoring import combined, participants, rules_v3, rules_v32, rules_v4, rules_v5
from hyparena.tools import compounds
from scripts.validation import combined_order_grid as grid

STEP = grid.load()
CASES = grid.manifest(STEP)
REAL_CHECK, REAL_VIEW = combined._check, combined.view


@pytest.fixture(autouse=True)
def offline():
    with patch.object(compounds, "lookup", return_value=None):
        yield


def test_manifest_is_complete():
    limits = STEP["acceptance"]
    assert len(CASES) == limits["cases"] + limits["from_revision_1"] + limits["mirrored"] + limits["neighbour_grid"]


@pytest.mark.parametrize("name", CASES)
def test_frozen_case(name):
    assert grid.check(STEP, CASES[name]) == []


# ---------------------------------------------------------------- wrong orders and rules

def _admit(record, side, reason=""):
    return "admitted", side, record.model_copy(deep=True), reason, ()


def _patched(**changes):
    def build(*args):
        with patch.multiple(combined, **changes):
            return combined.assemble(*args)
    return build


def _rewrite(rule):
    """Change finished decisions. `rule` returns a new decision or None."""
    def build(*args):
        result = combined.assemble(*args)
        return replace(result, decisions=tuple(rule(d, result) or d for d in result.decisions))
    return build


def _choice_first(*args):
    refused = {d.path for d in combined.assemble(*args).decisions if d.stage == "applicability"}
    early = _patched(_check=lambda record, side, claim, **_: _admit(record, side))(*args)
    return replace(early, decisions=tuple(replace(d, outcome="refused", reason="late") if d.path in refused else d
                                          for d in early.decisions))


def _late_identity(*args):
    refused = {d.path for d in combined.assemble(*args).decisions if d.stage == "applicability"}

    def late(claims, *rest):
        bare = []
        for i, cv in enumerate(claims):
            bare.append(cv.model_copy(update={side: [
                r.model_copy(update=dict(cohort_or_trial_id="", reports_trial="")) if f"claims[{i}].{side}[{n}]" in refused else r
                for n, r in enumerate(getattr(cv, side))] for side in combined.SIDES}))
        return REAL_VIEW(bare, *rest)
    return _patched(view=late)(*args)


def _background_unchecked(record, side, claim, **kw):
    return _admit(record, side) if claim.id == "b1" else REAL_CHECK(record, side, claim, **kw)


def _revoked_as_indirect(record, side, claim, **kw):
    result = REAL_CHECK(record, side, claim, **kw)
    return _admit(record, side) if result[3] == "other_outcome" else result


def _by_design(d, result):
    designs = {v.unit: v.record.design for v in result.votes}
    primary = set(designs.values()) - {"review", "meta_analysis"}
    if d.outcome == "vote" and ((designs[d.unit] == "meta_analysis" and "rct" in primary)
                                or (designs[d.unit] == "review" and primary)):
        return replace(d, outcome="refused", reason="neighbour_design")


def _chain(d, result):
    dropped = {x.unit for x in result.decisions if x.reason == "confirmed_overlap"}
    if d.outcome == "vote" and any(r.state == "overlap" and d.unit in (r.a, r.b) and {r.a, r.b} & dropped
                                   and not any(d.unit in x.by for x in result.decisions if x.unit in (r.a, r.b))
                                   for r in result.view.topology.relations):
        return replace(d, outcome="refused", reason="confirmed_overlap")


def _quarantine(d, result):
    if any(u.key == d.unit and len(u.study_ids) > 1 for u in result.view.topology.index.units):
        return replace(d, outcome="refused", reason="id_conflict")


def _null_refused(record, side, claim, **kw):
    result = REAL_CHECK(record, side, claim, **kw)
    if result[3] == "class_transfer_counterevidence" and record.effect == "no_effect":
        return "refused", side, record, "transfer_not_verified", ("direction",)
    return result


def _unbar(label):
    def build(*args):
        result = combined.assemble(*args)
        return replace(result, votes=tuple(replace(v, barred=tuple(b for b in v.barred if b != label)) for v in result.votes))
    return build


WRONG = {
    "indirect_null_refused": _patched(_check=_null_refused),
    "d6_exempt_from_precision": _rewrite(lambda d, _: replace(d, outcome="vote", reason="", questions=(), by=())
                                         if " -> " in d.path and "null_precision" in d.questions else None),
    "indirect_null_as_refutation": _unbar("indirect"),
    "imprecise_null_as_refutation": _unbar("insufficient_precision"),
    "only_minus_weakened": _rewrite(lambda d, _: replace(d, questions=()) if d.side == "evidence" else None),
    "choice_before_applicability": _choice_first,
    "identity_after_applicability": _late_identity,
    "routes_before_applicability": _patched(_check=_background_unchecked),
    "choice_before_routes": _rewrite(lambda d, _: replace(d, outcome="vote", reason="") if d.outcome == "repeat"
                                     and " -> " in d.path else None),
    "silent_target_cleared": _patched(_silent=lambda *_: False),
    "revoked_direct_as_indirect": _patched(_check=_revoked_as_indirect),
    "summary_displaced_by_design": _rewrite(_by_design),
    "dropped_one_displaces": _rewrite(_chain),
    "two_ids_quarantined": _rewrite(_quarantine),
}


def test_every_wrong_rule_is_implemented():
    assert WRONG.keys() == STEP["must_catch"].keys()


@pytest.mark.parametrize("name,case", [(n, c) for n, cases in STEP["must_catch"].items() for c in cases])
def test_wrong_rules_are_caught(name, case):
    assert "expected" in grid.check(STEP, CASES[case], WRONG[name])


# ---------------------------------------------------------------- interface

def run(name):
    args, alias = grid.inputs(STEP, CASES[name])
    return args, combined.assemble(*args), alias


def test_handoff_is_marked_and_private():
    args, result, _ = run("d6_beside_disjoint")
    claims, _ = result.verifications()
    own, copied = sorted(claims[0].counterevidence, key=lambda r: r._routed_from_background)
    assert own._gate_eligible and not copied._gate_eligible and copied.relation_to_claim == "related"
    assert own._study_key != copied._study_key and {own._pool_key, copied._pool_key} == {""}
    assert not claims[0].no_stance and all(r._study_key is None for r in grid.rows_of(args).values())
    own.quote = "changed"
    assert result.verifications()[0][0].counterevidence != claims[0].counterevidence


def test_open_question_blocks_the_handoff():
    _, result, _ = run("K12")
    with pytest.raises(ValueError, match="overlap_choice"):
        result.verifications()


def test_indirect_null_has_no_gate_role_on_either_route():
    for name in ("transfer_informative", "d6_informative", "transfer_plus"):
        _, result, _ = run(name)
        claims, _ = result.verifications()
        (row,) = claims[0].evidence + claims[0].counterevidence
        assert row.relation_to_claim == "related" and not row._gate_eligible


@pytest.mark.parametrize("name", ["transfer_insufficient", "d6_insufficient", "plus_insufficient", "direct_insufficient"])
def test_size_of_the_weakening_is_not_chosen(name):
    _, result, _ = run(name)
    assert result.votes and not result.undecided
    with pytest.raises(ValueError, match="precision_weakening"):
        result.verifications()


@pytest.mark.parametrize("name", ["transfer_informative", "transfer_unmarked", "d6_unmarked"])
def test_marks_are_never_derived_from_the_record(name):
    (args, alias), seen = grid.inputs(STEP, CASES[name]), []
    for n, reported in ((4, ""), (100000, "SMD 0.00 (-0.01 to 0.01)")):
        for r in grid.rows_of(args).values():
            r.n_total, r.effect_reported = n, reported
        seen.append(grid.project(combined.assemble(*args), args, alias))
    assert seen[0] == seen[1]


def test_marks_need_a_source_and_unused_ones_are_listed():
    args, _ = grid.inputs(STEP, CASES["transfer_unmarked"])
    for bad in (dict(state="informative", source_ref=" "), dict(state="unknown", source_ref="t"), dict(state="informative")):
        with pytest.raises(ValueError):
            combined.assemble(*args[:5], {"PMID:1": bad})
    result = combined.assemble(*args[:5], {"PMID:1": dict(state="informative", source_ref="t")})
    assert result.unmatched_marks == ("PMID:1",) and result.undecided


def test_paper_of_a_link_above_is_no_outcome_prior():
    """The existing stage filter is applied, and named."""
    args, _ = grid.inputs(STEP, CASES["K2_known_b"])
    card, claims, alternatives, plan, *rest = args
    row = claims[0].evidence[0]
    first = card.claims[0]
    card.claims.append(Claim(id="m1", subject=first.subject, relation=first.relation, object=first.object,
                             qualifiers=first.qualifiers, role="mechanism", part="chain"))
    above = ClaimVerification(id="m1", evidence=[row.model_copy(update=dict(
        relation_to_claim="direct_support", qualifiers_match=dict(row.qualifiers_match, intervention_match="exact")))])
    result = combined.assemble(card, [*claims, above], alternatives, plan)
    assert [d.reason for d in result.decisions if d.path == "claims[0].evidence[0]"] == ["stage_filter"]
    assert "claims[2].evidence[0]" in {v.path for v in result.votes}


def test_two_possible_outcomes_give_no_d6_copy():
    args, _ = grid.inputs(STEP, CASES["d6_only"])
    card, claims, alternatives, plan, *rest = args
    card.claims.append(card.claims[0].model_copy(update=dict(id="c2", primary=False)))
    result = combined.assemble(card, [*claims, ClaimVerification(id="c2")], alternatives, plan, *rest)
    assert [r.reason for r in result.routes] == ["ambiguous_target"]
    assert [d.claim_id for d in result.decisions] == ["b1"]


def test_unknown_target_and_repeated_ids():
    args, _ = grid.inputs(STEP, CASES["K9"])
    card, claims, alternatives, plan, *rest = args
    result = combined.assemble(card, [claims[0].model_copy(update=dict(id="absent"))], None, plan)
    assert {d.reason for d in result.decisions} == {"no_target_claim"} and not result.votes
    with pytest.raises(ValueError):
        combined.assemble(card, [claims[0], claims[0]], alternatives, plan)


def test_irrelevant_unread_row_is_no_silent_target():
    args, alias = grid.inputs(STEP, CASES["uninformative_target"])
    args[1][0].no_stance[0].outcome_match = "other"
    result = combined.assemble(*args)
    assert [alias[v.record.record_id] for v in result.votes] == ["secondary"]


def test_without_a_plan_nothing_is_presumed_independent():
    args, _ = grid.inputs(STEP, CASES["K1_without_b"])
    result = combined.assemble(*args[:3])
    assert not result.votes and {d.questions for d in result.undecided} == {("overlap_choice", "presumed_disjoint")}


def test_not_a_policy_and_computes_nothing():
    args, _ = grid.inputs(STEP, CASES["K1"])
    with pytest.raises(ValueError, match="Unknown scoring policy"):
        rules_v5.evaluate(*args[:3], policy_id="combined")
    fail = AssertionError("not to be called")
    with (patch.object(rules_v32, "side_weight", side_effect=fail), patch.object(rules_v3, "strong_refutation", side_effect=fail),
          patch.object(rules_v4, "remove_overlapping_reviews", side_effect=fail),
          patch.object(participants.Reduction, "reduce", side_effect=fail), patch.object(rules_v5, "evaluate", side_effect=fail)):
        for name in CASES:
            combined.assemble(*grid.inputs(STEP, CASES[name])[0])
    package = Path(combined.__file__).parents[1]
    users = [p.name for p in package.rglob("*.py") if p.name != "combined.py"
             and re.search(r"scoring\.combined|hyparena\.scoring import [^\n]*\bcombined\b|from \. import [^\n]*\bcombined\b",
                           p.read_text(encoding="utf-8"))]
    assert users == []
