"""Overlap of the groups behind records: overlap, disjoint or unknown, with reasons.

Works on the units of `record_links`. A relation depends on its own two units
only: nothing is inferred through a third one, so an unknown neighbour cannot
remove an established relation and overlap is not transitive. Offline, no
choice of an estimate, no counts and no scoring.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import combinations

from .record_links import PLACEHOLDERS, Index, Row, index

STATES = ("overlap", "disjoint")


@dataclass(frozen=True)
class Membership:
    """Complete set of labels of disjoint groups behind one row. Empty = explicitly unknown.

    Labels share a namespace throughout one call and must not identify people.
    """
    path: str
    blocks: frozenset[str]
    source_ref: str


@dataclass(frozen=True)
class Statement:
    """What a source says about the groups of two rows."""
    a: str
    b: str
    state: str                     # overlap | disjoint
    source_ref: str


@dataclass(frozen=True)
class Reason:
    kind: str
    values: tuple[str, ...] = ()   # common labels, studies
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class Group:
    unit: str
    state: str                     # known | missing | conflict
    blocks: tuple[str, ...]        # only when known
    declared: tuple[tuple[str, tuple[str, ...], str], ...]   # path, labels, source, all kept
    flags: tuple[str, ...]
    self_statements: tuple[tuple[str, str], ...]   # state, source, about two rows of this unit


@dataclass(frozen=True)
class Relation:
    a: str
    b: str
    state: str                     # overlap | disjoint | unknown
    conflict: bool
    reasons: tuple[Reason, ...]


@dataclass(frozen=True)
class Topology:
    index: Index
    groups: tuple[Group, ...]          # one per unit, same order
    relations: tuple[Relation, ...]    # every pair of units

    def confirmed_disjoint(self, keys: Iterable[str]) -> bool:
        """Whether every pair of these units is confirmed disjoint. Unknown is not enough."""
        keys = set(keys)
        if keys - {g.unit for g in self.groups}:
            raise ValueError("Unknown unit")
        return all(r.state == "disjoint" for r in self.relations if r.a in keys and r.b in keys)


def _label(value: str, name: str) -> str:
    text = value.strip()
    if not text or text.casefold() in PLACEHOLDERS:
        raise ValueError(f"{name} {value!r} is empty or a placeholder")
    return text


def _groups(idx: Index, memberships: list[Membership], own: dict) -> tuple[Group, ...]:
    declared = defaultdict(set)
    unit_of = {path: u.key for u in idx.units for path in u.parents}
    for m in memberships:
        if isinstance(m.blocks, str):
            raise TypeError("blocks is a collection of labels")
        blocks = tuple(sorted({_label(b, "group label") for b in m.blocks}))
        declared[unit_of[m.path]].add((m.path, blocks, _label(m.source_ref, "source_ref")))
    groups = []
    for unit in idx.units:
        marks = tuple(sorted(declared[unit.key]))
        # An undeclared copy is completed by a declared one. Different sets are not reconciled.
        known = {blocks for _, blocks, _ in marks if blocks}
        state = "missing" if not known else "known" if len(known) == 1 else "conflict"
        said = tuple(sorted(own.get(unit.key, ())))
        flags = [name for name, on in (("membership_conflict", state == "conflict"),
                                       ("disjoint_from_itself", any(s == "disjoint" for s, _ in said))) if on]
        groups.append(Group(unit.key, state, next(iter(known)) if state == "known" else (), marks, tuple(flags), said))
    return tuple(groups)


def relate(a: Group, b: Group, said: Iterable[tuple[str, str]] = (), basis: Iterable[str] = ()) -> Relation:
    """`said` holds (state, source) of statements, `basis` the evidence of `record_links`."""
    reasons, marks = [], set()
    if a.state == b.state == "known":
        common = tuple(sorted(set(a.blocks) & set(b.blocks)))
        sources = tuple(sorted({s for g in (a, b) for _, blocks, s in g.declared if blocks}))
        marks.add("overlap" if common else "disjoint")
        reasons.append(Reason("membership_shared" if common else "membership_disjoint", common, sources))
    for state in ("missing", "conflict"):
        found = [g for g in (a, b) if g.state == state]
        if found:
            reasons.append(Reason(f"membership_{state}", (),
                                  tuple(sorted({s for g in found for _, _, s in g.declared}))))
    by_state = defaultdict(set)
    for state, source in said:
        by_state[state].add(source)
    for state, sources in by_state.items():
        marks.add(state)
        reasons.append(Reason(f"statement_{state}", (), tuple(sorted(sources))))
    basis = list(basis)
    plain = [x for x in ("same_publication", "same_unverified_text") if x in basis]
    studies = tuple(sorted(set(basis) - set(plain)))
    if studies:
        reasons.append(Reason("shared_study", studies))
    reasons.extend(Reason(x) for x in plain)
    # No mark outranks another. A contradiction confirms nothing.
    conflict = len(marks) > 1 or "conflict" in (a.state, b.state)
    state = "unknown" if conflict or not marks else marks.pop()
    return Relation(a.unit, b.unit, state, conflict, tuple(sorted(reasons, key=lambda r: r.kind)))


def topology(rows: Iterable[Row], memberships: Iterable[Membership] = (),
             statements: Iterable[Statement] = ()) -> Topology:
    """All units and the relation of every pair. The result does not depend on input order."""
    idx = index(rows)
    memberships, statements = list(memberships), list(statements)
    unit_of = {path: u.key for u in idx.units for path in u.parents}
    if missing := {m.path for m in memberships} - unit_of.keys():
        raise ValueError(f"Membership of unknown rows: {sorted(missing)}")
    said, own = defaultdict(set), defaultdict(set)
    for s in statements:
        if s.state not in STATES:
            raise ValueError(f"A statement is one of {STATES}, not {s.state!r}")
        if s.a == s.b or {s.a, s.b} - unit_of.keys():
            raise ValueError(f"A statement needs two known rows: {s.a}, {s.b}")
        entry = (s.state, _label(s.source_ref, "source_ref"))
        a, b = unit_of[s.a], unit_of[s.b]
        if a == b:
            own[a].add(entry)
        else:
            said[frozenset((a, b))].add(entry)
    groups = _groups(idx, memberships, own)
    links = {frozenset((p.a, p.b)): p.basis for p in idx.pairs}
    relations = tuple(relate(a, b, said.get(k := frozenset((a.unit, b.unit)), ()), links[k])
                      for a, b in combinations(groups, 2))
    return Topology(idx, groups, relations)
