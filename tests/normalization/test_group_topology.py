"""Group relations on invented labels. No scoring."""
from dataclasses import replace

import pytest

from hyparena.normalization import group_topology as gt
from scripts.validation import group_topology_grid as grid

STEP = grid.load()
CASES = grid.manifest(STEP)


@pytest.mark.parametrize("name", CASES)
def test_frozen_case(name):
    assert grid.check(CASES[name], STEP) == []


@pytest.mark.parametrize("kind", STEP["refused_inputs"])
def test_refused_input(kind):
    assert grid.refused(kind)


def test_unknown_is_not_enough_for_a_set():
    result = gt.topology(*grid.inputs(CASES["unknown_between"]))
    key = {grid.alias(u.parents[0]): u.key for u in result.index.units}
    assert result.confirmed_disjoint([key["a"], key["c"]])
    assert not result.confirmed_disjoint(key.values())
    with pytest.raises(ValueError):
        result.confirmed_disjoint(["absent"])


def test_sources_of_contradictory_marks_are_kept():
    result = gt.topology(*grid.inputs(CASES["statement_against_labels"]))
    assert {(r.kind, r.sources) for x in result.relations if x.conflict for r in x.reasons} == {
        ("membership_shared", ("source of a", "source of common")), ("statement_disjoint", ("statement 0",)),
        ("membership_disjoint", ("source of a", "source of c")), ("statement_overlap", ("statement 1",))}


def _change(rule):
    def build(*args):
        result = gt.topology(*args)
        return replace(result, relations=tuple(replace(r, state=rule(r, result)) for r in result.relations))
    return build


def _closure(states, target):
    """Wrong: connected components over the given states."""
    def rule(r, result):
        near = {r.a}
        while more := {k for x in result.relations if x.state in states
                       for k in (x.a, x.b) if {x.a, x.b} & near} - near:
            near |= more
        return target if r.b in near else r.state
    return rule


def _first_mark(r, result):
    kinds = [x.kind for x in r.reasons]
    if not r.conflict:
        return r.state
    return "disjoint" if any(k.endswith("_disjoint") for k in kinds) else "overlap"


WRONG = {
    "connected_components": _closure({"overlap", "unknown"}, "overlap"),
    "unknown_as_disjoint": lambda r, _: "disjoint" if r.state == "unknown" else r.state,
    "different_study_as_disjoint": lambda r, _: "disjoint" if r.state == "unknown" and not any(
        x.kind == "shared_study" for x in r.reasons) else r.state,
    "shared_study_as_overlap": lambda r, _: "overlap" if any(x.kind == "shared_study" for x in r.reasons) else r.state,
    "transitive_disjoint": _closure({"disjoint"}, "disjoint"),
    "first_mark_wins": _first_mark,
}


def test_every_wrong_rule_is_implemented():
    assert WRONG.keys() == STEP["must_catch"].keys()


@pytest.mark.parametrize("name,case", [(n, c) for n, cases in STEP["must_catch"].items() for c in cases])
def test_wrong_rules_are_caught(name, case):
    assert "expected" in grid.check(CASES[case], STEP, _change(WRONG[name]))
