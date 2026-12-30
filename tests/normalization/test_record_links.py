"""Study links, provenance and repeats on invented rows. No scoring."""
from collections import defaultdict
from dataclasses import replace

import pytest

from hyparena import prespec
from hyparena.normalization import record_links as rl
from scripts.validation import record_links_grid as grid

SPEC = prespec.load(grid.SPEC)
STEP = SPEC["identity_step"]


def rows(*names):
    return [grid.make(n, STEP["rows"][n]) for n in names]


@pytest.mark.parametrize("name", STEP["cases"])
def test_frozen_case(name):
    assert grid.check(STEP["cases"][name], STEP, rl.index) == []


@pytest.mark.parametrize("kind", STEP["refused_inputs"])
def test_refused_input(kind):
    assert grid.refused(kind, rl.index)


def test_revision_pins_the_first_protocol():
    old = SPEC["amends"]
    assert prespec.digest(open(old["file"]).read()) == old["sha256"]


def test_two_studies_give_two_links_and_one_contribution():
    result = rl.index(rows("both_fields") + [replace(rows("both_fields")[0], path="copy")])
    (unit,) = result.units
    assert unit.study_ids == ("NCT00000001", "NCT00000002") and unit.parents == ("both_fields", "copy")
    assert result.by_study == {s: (unit.key,) for s in unit.study_ids}
    assert len(unit.links) == 4                       # provenance of the copy is kept, its contribution is not


def test_key_ignores_identifiers_and_copies():
    first, second, both = (rl.index(rows(*n)).units[0].key
                           for n in (["first_only"], ["second_only"], ["first_only", "second_only"]))
    assert first == second == both


def _split(result):
    """Wrong: one unit per study ID."""
    units = [replace(u, key=u.key + s, study_ids=(s,)) for u in result.units for s in u.study_ids or ("",)]
    return replace(result, units=tuple(units), pairs=())


def _regroup(data, group):
    """Wrong merging, expressed through labels so that the rest of the code stays real."""
    labels = group(data)
    return rl.index([replace(r, observation=labels[r.path]) for r in data])


def _by_study(data):
    return {r.path: "+".join(rl.index([r]).units[0].study_ids) or r.path for r in data}


def _components(data):
    ids, label = {r.path: set(rl.index([r]).units[0].study_ids) for r in data}, {}
    for path in ids:
        near = {path}
        while more := {q for q in ids if q not in near and any(ids[q] & ids[p] for p in near)}:
            near |= more
        label[path] = min(near)
    return label


def _identifier_key(data):
    parts = defaultdict(list)
    for r in data:
        parts[rl.index([r]).units[0].study_ids].append(r)
    found = [rl.index(p) for p in parts.values()]
    units = [replace(u, key=f"{i}{u.key}") for i, f in enumerate(found) for u in f.units]
    return rl.Index(tuple(units), (), {})


@pytest.mark.parametrize("wrong,case", [
    (lambda d: _split(rl.index(d)), "two_links"),
    (lambda d: _regroup(d, _by_study), "unlabelled_reports"),
    (lambda d: _regroup(d, _components), "link_through_third"),
    (lambda d: rl.index([r for r in d if len(rl.index([r]).units[0].study_ids) < 2]), "two_links"),
    (_identifier_key, "copies_with_different_ids"),
], ids=["count_per_study", "merge_by_study", "connected_components", "drop_two_ids", "identifiers_in_key"])
def test_wrong_rules_are_caught(wrong, case):
    c = STEP["cases"][case]
    try:
        assert grid.summary(wrong(rows(*c["rows"]))) != grid.expected(c)
    except ValueError as error:
        assert "Repeated rows" in str(error)          # the same row counted in two units
