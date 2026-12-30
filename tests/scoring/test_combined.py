"""Order and interface of the experimental assembly. Invented rows, no weights and no gates."""
from dataclasses import replace
from pathlib import Path
import re
from unittest.mock import patch

import pytest

from hyparena.card.models import Claim, ClaimVerification
from hyparena.scoring import combined, field_state, participants, rules_v3, rules_v32, rules_v4, rules_v5
from hyparena.tools import compounds
from scripts.validation import combined_order_grid as grid

STEP = grid.load()
CASES = grid.manifest(STEP)
REAL_CHECK, REAL_VIEW, REAL_FIELD = combined._check, combined.view, field_state._one


@pytest.fixture(autouse=True)
def offline():
    with patch.object(compounds, "lookup", return_value=None):
        yield


def test_manifest_is_complete():
    limits, new = STEP["acceptance"], STEP["state_limits"]
    assert new["earlier"] == limits["cases"] + limits["from_revision_1"] + limits["mirrored"] + limits["neighbour_grid"]
    last = STEP["critical_limits"]
    assert last["earlier"] == new["earlier"] + new["cases"] + new["mirrored"]
    core = STEP["core_limits"]
    assert core["earlier"] == last["earlier"] + last["cases"] + last["mirrored"]
    assert len(CASES) == core["earlier"] + core["cases"] + core["mirrored"]


@pytest.mark.parametrize("kind", STEP["refused_inputs"])
def test_refused_reading(kind):
    assert grid.refused(kind)


@pytest.mark.parametrize("kind", STEP["refused_marks"])
def test_refused_criticality(kind):
    assert grid.refused_mark(kind)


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


def _field_rule(rule):
    def build(*args):
        with patch.object(field_state, "_one", lambda *a: rule(REAL_FIELD(*a), *a)):
            return combined.assemble(*args)
    return build


def _match(s, *_):
    best = dict(grid.READ_FOR_OUTCOME)[s.field]
    return s if s.state == "known" else replace(s, state="known", value=best, relation="match", origin="recovered", attested=True)


def _any_search(s, name, record, reading):
    if s.state == "technical" and reading and any(a.field == name and a.outcome == "no_information" for a in reading.attempts):
        return replace(s, state="no_information")
    return s


def _recovered_wins(s, name, record, reading):
    if s.state != "conflict":
        return s
    value = next(a.value for a in reading.attempts if a.field == name and a.value)
    return replace(s, state="known", value=value, origin="recovered", attested=True)


def _as(outcome, *kinds, side=None):
    return _rewrite(lambda d, _: replace(d, outcome=outcome) if d.outcome in kinds and side in (None, d.side) else None)


def _marks(rule):
    """Assemble with other criticality marks. `rule` gets the marks of the case."""
    return lambda *args: combined.assemble(*args[:7], rule(args[7]))


def _all_marked(state):
    """Every field without a mark gets one."""
    mark = dict(state=state, source_ref="guess")
    return _marks(lambda given: {c: {f: given.get(c, {}).get(f, mark) for f in field_state.CONTEXT} for c in ("c1", "b1", "a1")})


def _shared(given):
    merged = {f: m for c in sorted(given, reverse=True) for f, m in given[c].items()}
    return {c: merged for c in ("c1", "b1", "a1")}


def _excused(*kinds):
    """A not essential field counts as not_applicable whatever is known about it."""
    def build(*args):
        free = {f for fields in args[7].values() for f, m in fields.items() if m["state"] == "not_essential"}
        return _field_rule(lambda s, *_: replace(s, state="known", value="n/a", relation="not_applicable", problem="",
                                                 origin="recovered", attested=True)
                           if s.field in free and (s.state in kinds or s.relation in kinds) else s)(*args)
    return build


def _core_optional(*args):
    with patch.object(field_state, "CORE", ()):
        return combined.assemble(*args)


def _core_open(d, _):
    core = d.outcome == "reference" and any(x.split(":")[0] in field_state.CORE for x in d.details)
    return replace(d, outcome="undecided", questions=("core_field_criticality",)) if core else None


WRONG = {
    "core_mark_obeyed": _core_optional,
    "core_left_open": _rewrite(_core_open),
    "core_unknown_as_match": _field_rule(_match),
    "core_mark_excuses_difference": _excused("differs"),
    "core_mark_excuses_failure": _excused("technical"),
    "core_only_for_minus": lambda *args: (_core_optional if args[1][0].evidence else combined.assemble)(*args),
    "wrong_mark_unreported": lambda *args: replace(combined.assemble(*args), overruled_marks=()),
    "any_gap_is_reference": _marks(lambda given: {c: {f: dict(m, state="essential") for f, m in fields.items()}
                                                  for c, fields in given.items()}),
    "gap_becomes_match": _field_rule(_match),
    "undetermined_as_not_essential": _all_marked("not_essential"),
    "undetermined_as_essential": _all_marked("essential"),
    "mark_excuses_mismatch": _excused("differs"),
    "mark_excuses_failure": _excused("technical"),
    "mark_shared_between_claims": _marks(_shared),
    "only_minus_excused": lambda *args: (_marks(lambda _: {}) if args[1][0].evidence else combined.assemble)(*args),
    "report_with_gap_adds_a_vote": _rewrite(lambda d, _: replace(d, outcome="vote", reason="") if d.outcome == "repeat" else None),
    "absent_as_exact": _field_rule(_match),
    "absent_as_difference": _as("refused", "technical", "reference"),
    "failure_as_absence": _as("reference", "technical"),
    "one_search_is_enough": _field_rule(_any_search),
    "background_match_carried_by_d6": _patched(_check_copy=lambda *_: None),
    "recovered_value_wins": _field_rule(_recovered_wins),
    "only_minus_checked": _patched(_check_fields=lambda record, side, *a, _real=combined._check_fields, **kw: (
        _admit(record, side) + ((),) if side == "evidence" else _real(record, side, *a, **kw))),
    "reference_lost": _as("refused", "reference"),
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


def test_technical_rows_and_default_exact_block_the_handoff():
    for name in ("missing_key", "said_unknown", "d6_not_read", "unattested_exact"):
        with pytest.raises(ValueError, match="To recover"):
            run(name)[1].verifications()
    # A reference is no obstacle and no vote.
    _, result, _ = run("reference_beside_vote")
    claims, _ = result.verifications()
    assert len(claims[0].counterevidence) == len(result.references) == 1


def test_recovered_value_stays_out_of_the_input():
    args, result, _ = run("recovered_match")
    (vote,) = result.votes
    assert vote.record.qualifiers_match["intervention_match"] == "exact"
    assert all("intervention_match" not in r.qualifiers_match for r in grid.rows_of(args).values())
    state = result.fields[0].states[0]
    assert (state.origin, state.problem, state.sources) == ("recovered", "missing", ("s1",))


@pytest.mark.parametrize("name", [n for n, c in CASES.items() if c.get("want", {}).get("overruled")])
def test_wrong_mark_changes_nothing_but_the_report(name):
    args, result, _ = run(name)
    marks = {c: {f: m for f, m in fields.items() if f not in field_state.CORE} for c, fields in args[7].items()}
    without = combined.assemble(*args[:7], marks)
    assert result.overruled_marks and not without.overruled_marks
    assert repr(replace(result, overruled_marks=())) == repr(without)


def test_gap_is_handed_over_as_unknown():
    args, result, _ = run("gap_not_essential")
    claims, _ = result.verifications()
    (row,) = claims[0].counterevidence
    assert not {"population", "population_match"} & row.qualifiers_match.keys()
    state = next(s for s in result.fields[0].states if s.field == "population")
    assert (state.state, state.value, state.relation, state.sources) == ("no_information", "", "", ("s1",))


def test_unknown_word_does_not_survive_as_a_value():
    args, _ = grid.inputs(STEP, CASES["unknown_confirmed"])
    args[7]["c1"]["population"]["state"] = "not_essential"
    (vote,) = combined.assemble(*args).votes
    assert vote.gaps == ("population",) and "population" not in vote.record.qualifiers_match


def test_criticality_is_not_read_from_the_card():
    """Neither qualifiers of the claim nor its role settle it."""
    for qualifiers in ({"species": "human"}, {"species": "human", "population": "older adults"}):
        args, _ = grid.inputs(STEP, CASES["gap_undetermined"])
        args[0].claims[0].qualifiers = qualifiers
        assert [d.questions for d in combined.assemble(*args).undecided] == [("criticality",)]


def test_unused_criticality_is_listed():
    args, _ = grid.inputs(STEP, CASES["all_given"])
    args[7]["absent"] = {"population": dict(state="essential", source_ref="t")}
    assert combined.assemble(*args).unmatched_criticality == ("absent",)


def test_unused_readings_are_listed():
    args, _ = grid.inputs(STEP, CASES["all_given"])
    args[6]["c1"]["PMID:1"] = {}
    assert combined.assemble(*args).unmatched_readings == (("c1", "PMID:1"),)


def test_without_readings_no_exact_is_taken_on_trust():
    args, _ = grid.inputs(STEP, CASES["K1_without_b"])
    result = combined.assemble(*args[:6])
    assert len(result.votes) == len(result.unattested) == 2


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
    assert sorted(users) == ["exclusion.py", "v62_candidate.py"]  # experimental as well; isolated in their own tests
    states = [p.name for p in package.rglob("*.py") if "field_state" in p.read_text(encoding="utf-8")]
    assert sorted(states) == ["combined.py", "v62_candidate.py"]
