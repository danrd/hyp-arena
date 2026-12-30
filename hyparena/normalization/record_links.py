"""Study links, provenance and unambiguous repeats of records. Offline, no scoring.

A unit is one record or estimate and is the only thing that may be counted.
It keeps every valid study ID any of its rows names, so one unit may be linked
to several studies. A shared study ID links units, it never merges them, and
the absence of a link is `unknown`, never independence.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
import hashlib
from itertools import combinations
import json
import re

from .keys import key

PLACEHOLDERS = {"?", "unknown"}
_PMID = re.compile(r"PMID:[ ]*([0-9]+)", re.ASCII | re.IGNORECASE)


@dataclass(frozen=True)
class Row:
    """One input row. `path` is its position in the caller's input and is never interpreted.

    `identifiers` holds only fields attributed to the study that supplied the
    record, never IDs found in a quotation. `content` is the JSON value of the
    rest of the row, without the identifiers, and serves only to recognise copies.
    """
    path: str
    record_id: str
    identifiers: Mapping[str, str] = field(default_factory=dict)
    result_ref: str = ""     # explicit row of a table or registry entry within the publication
    observation: str = ""    # explicit label of one estimate, shared by its reports
    content: object = None


@dataclass(frozen=True)
class Link:
    """One raw identifier, or one item of an explicit list, with the outcome of reading it."""
    path: str
    field: str
    raw: str
    item: str
    study_id: str | None
    status: str
    rule: str
    transforms: tuple[str, ...]


@dataclass(frozen=True)
class Unit:
    key: str
    parents: tuple[str, ...]       # paths of all rows, sorted
    record_ids: tuple[str, ...]    # verbatim
    study_ids: tuple[str, ...]
    links: tuple[Link, ...]
    flags: tuple[str, ...]


@dataclass(frozen=True)
class Pair:
    a: str
    b: str
    state: str                     # linked | unknown
    basis: tuple[str, ...]


@dataclass(frozen=True)
class Index:
    units: tuple[Unit, ...]        # one contribution each
    pairs: tuple[Pair, ...]        # every pair of units
    by_study: dict[str, tuple[str, ...]]   # lookup only: a unit with two studies occurs twice, do not sum


def publication(record_id: str) -> str:
    """A complete prefixed PMID in one spelling, otherwise the trimmed literal."""
    text = record_id.strip()
    match = _PMID.fullmatch(text)
    return f"PMID:{match[1]}" if match else text


def _read(path: str, name: str, raw: str) -> list[Link]:
    def link(item, parsed):
        return Link(path, name, raw, item, parsed.value, parsed.status, parsed.rule, parsed.transforms)

    whole = key("registry", raw)
    if whole.value is None and re.search("[;,]", raw):
        # Split only when an item is a complete ID. Commas also occur in study names.
        items = [part.strip() for part in re.split("[;,]", raw) if part.strip()]
        parsed = [key("registry", item) for item in items]
        if any(p.value for p in parsed):
            return [link(item, p) for item, p in zip(items, parsed)]
    return [] if whole.status == "missing" else [link(raw.strip(), whole)]


def _label(value: str, name: str) -> str:
    text = value.strip()
    if text.casefold() in PLACEHOLDERS:
        raise ValueError(f"{name} {value!r} is a placeholder, leave it empty")
    return text


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def index(rows: Iterable[Row]) -> Index:
    """Group repeats and keep all study links. The result does not depend on row order."""
    rows = sorted(rows, key=lambda r: r.path)
    if len({r.path for r in rows}) != len(rows):
        raise ValueError("Every row needs its own path")

    # Merge keys never contain identifiers: copies that name different studies
    # are still one record, and the links are united instead.
    parent = list(range(len(rows)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen, member = {}, []
    for i, row in enumerate(rows):
        pub = publication(row.record_id)
        if not pub:
            raise ValueError(f"{row.path}: empty record_id")
        ref, label = _label(row.result_ref, "result_ref"), _label(row.observation, "observation")
        content = _digest(row.content)
        member.append((pub, ref, label, content))
        keys = [("copy", pub, ref, content)]
        if ref:
            keys.append(("result", pub, ref))
        if label:
            keys.append(("observation", label))
        for k in keys:
            parent[root(i)] = root(seen.setdefault(k, i))

    groups = defaultdict(list)
    for i in range(len(rows)):
        groups[root(i)].append(i)

    units, facts = [], {}
    for ids in groups.values():
        members = sorted({member[i] for i in ids})
        links = tuple(link for i in ids for name in sorted(rows[i].identifiers)
                      for link in _read(rows[i].path, name, rows[i].identifiers[name]))
        labels = {m[2] for m in members if m[2]}
        flags = [name for name, on in (("content_differs", len({m[3] for m in members}) > 1),
                                       ("label_conflict", len(labels) > 1)) if on]
        unit = Unit(key=_digest(members), parents=tuple(rows[i].path for i in ids),
                    record_ids=tuple(sorted({rows[i].record_id for i in ids})),
                    study_ids=tuple(sorted({x.study_id for x in links if x.study_id})),
                    links=links, flags=tuple(flags))
        units.append(unit)
        facts[unit.key] = ({m[0] for m in members},
                           {" ".join(x.item.casefold().split()) for x in links if not x.study_id})
    units.sort(key=lambda u: u.key)

    pairs = []
    for a, b in combinations(units, 2):
        shared = sorted(set(a.study_ids) & set(b.study_ids))
        basis = list(shared)
        if facts[a.key][0] & facts[b.key][0]:
            basis.append("same_publication")
        if facts[a.key][1] & facts[b.key][1]:
            basis.append("same_unverified_text")
        pairs.append(Pair(a.key, b.key, "linked" if shared else "unknown", tuple(basis)))

    by_study = defaultdict(list)
    for unit in units:
        for study in unit.study_ids:
            by_study[study].append(unit.key)
    return Index(tuple(units), tuple(pairs), {s: tuple(by_study[s]) for s in sorted(by_study)})
