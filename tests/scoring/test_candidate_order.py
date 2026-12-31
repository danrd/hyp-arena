"""T15 at the scoring boundary of the pipeline, on the invented combined assembly grid."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from hyparena.scoring import combined, rules_v4, v62_candidate
from scripts.validation import combined_order_grid as grid

STEP = grid.load()
CASES = grid.manifest(STEP)


def _score(args, *, ordered=True):
    card, claims, alts, plan, statements, precision, readings, criticality = args
    if ordered:
        claims, alts, positions = v62_candidate.ordered_verifications(claims, alts)
        before = grid.rows_of(args)
        after = grid.rows_of((card, claims, alts))
        assert len(before) == len(after)
        assert {positions[path] for path in after} == set(before)
        assert all(row is before[positions[path]] for path, row in after.items())
    return v62_candidate.evaluate_candidate(
        card, claims, alts, participant_plan=plan, statements=statements, precision=precision,
        readings=readings, criticality=criticality, include_sensitivity=True,
    ).as_dict()


@pytest.mark.parametrize("name", CASES)
def test_candidate_replay_order_and_routing(name):
    args, _ = grid.inputs(STEP, CASES[name])
    _check_replay(args)


def test_two_d6_copies_keep_distinct_parents_when_routing_order_changes():
    args, _ = grid.inputs(STEP, CASES["d6_beside_disjoint"])
    _, claims, _, plan, _, precision, readings, _ = args
    first, = claims[1].evidence
    second = first.model_copy(deep=True, update={"record_id": "PMID:98000003",
                                                "cohort_or_trial_id": "NCT00000003",
                                                "lab_or_cohort": "synthetic D"})
    claims[1].evidence.append(second)
    plan[second.record_id] = dict(source_ref="synthetic D", observation="od", blocks=["D"])
    precision[second.record_id] = dict(state="informative", source_ref="synthetic D")
    for cid in ("c1", "b1"):
        readings[cid][second.record_id] = readings[cid][first.record_id].copy()
    trace = _score(args)["layer1_summary"]["decision_trace"]
    assert (trace["n_inputs"], trace["n_copies"], len(trace["rows"])) == (3, 2, 5)
    copies = [row for row in trace["rows"] if row["parent_path"]]
    assert len({row["parent_path"] for row in copies}) == 2
    assert {row["reference"] for row in copies} == {first.record_id, second.record_id}
    _check_replay(args)


def _check_replay(args):
    original = grid.snapshot(args)
    card, claims, alts, *rest = args
    base = _score(args)
    assert base["layer1_summary"]["decision_trace"]["balanced"]
    assert _score(args) == base
    # Keep card.claims (the chain) fixed. Only reverse the traversal of evidence.
    def reversed_rows(cv):
        return cv.model_copy(update={side: getattr(cv, side)[::-1] for side in
                                     ("evidence", "counterevidence", "no_stance")})

    rows = [reversed_rows(cv) for cv in claims]
    reversed_alts = {k: reversed_rows(cv) for k, cv in alts.items()}
    assert _score((card, rows, reversed_alts, *rest)) == base
    assert _score((card, claims[::-1], alts, *rest)) == base
    assert _score((card, claims, dict(reversed(alts.items())), *rest)) == base

    snapshot = combined._d6_readings
    with patch.object(combined, "_d6_readings", lambda rows: snapshot(rows)[::-1]):
        assert _score(args) == base

    route = rules_v4._route_background_null_trials_to_outcome

    def twice(*args, **kwargs):
        routed = route(*args, **kwargs)
        assert not route(*args, **kwargs)
        return routed

    with patch.object(rules_v4, "_route_background_null_trials_to_outcome", twice):
        assert _score(args) == base
    assert grid.snapshot(args) == original

    # Changing positional labels must not change what the raw scorer computes.
    raw = _score(args, ordered=False)
    for key in base.keys() - {"layer1_summary"}:
        assert raw[key] == base[key], key
