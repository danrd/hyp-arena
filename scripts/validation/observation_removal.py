"""Offline F5 diagnostic. Use only on a fully annotated, immutable raw snapshot."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from typing import Mapping

from pydantic import TypeAdapter

from scripts.validation.publication_sensitivity import SIDES, Snapshot, evaluate

_SERIALIZER = TypeAdapter(Snapshot)


def snapshot_id(raw: Snapshot) -> str:
    """Bind positional annotations to the exact ordered, serialized input."""
    return sha256(_SERIALIZER.dump_json(raw)).hexdigest()


@dataclass(frozen=True)
class Links:
    snapshot_id: str
    # Each evidence row represents exactly one observation. Citation parents
    # are alternatives (OR): any surviving observation preserves that citation.
    rows: Mapping[str, str]
    citations: Mapping[str, frozenset[str]]


def _valid(name):
    return isinstance(name, str) and name.strip() == name and name not in ("", "?", "unknown", "n/a")


def without(raw: Snapshot, links: Links, target: str) -> tuple[Snapshot, list[str]]:
    return without_group(raw, links, frozenset({target}))


def without_group(raw: Snapshot, links: Links, targets: frozenset[str]) -> tuple[Snapshot, list[str]]:
    """Remove an externally supplied group atomically, without guessing its membership."""
    if snapshot_id(raw) != links.snapshot_id:
        raise ValueError("Stale snapshot")
    if not all(_valid(v) for v in links.rows.values()):
        raise ValueError("Expected one observation ID per row")
    known = set(links.rows.values())
    if not isinstance(targets, frozenset) or not targets or not targets <= known:
        raise ValueError("Unknown observation")
    if raw.posted_trials or raw.unposted_trials:
        raise ValueError("Registry dependencies not annotated")
    child = deepcopy(raw)
    seen, cited, removed = set(), set(), []
    for (prefix, source), (_, cv) in zip(raw.verifications(), child.verifications(), strict=True):
        for side in SIDES:
            kept = []
            for i, row in enumerate(getattr(source, side)):
                path = f"{prefix}.{side}[{i}]"
                if path in seen or path not in links.rows:
                    raise ValueError("Ambiguous or missing row path")
                if row.primary_record:
                    raise ValueError("Primary record dependency not annotated")
                seen.add(path)
                if links.rows[path] in targets:
                    removed.append(path)
                else:
                    kept.append(row)
            setattr(cv, side, deepcopy(kept))
    if seen != links.rows.keys():
        raise ValueError("Extra row path")
    for i, alt in enumerate(raw.card.proposed_alternatives):
        kept = []
        for j, pmid in enumerate(alt.support_pmids):
            path = f"proposed_alternatives[{i}].support_pmids[{j}]"
            parents = links.citations.get(path)
            if not isinstance(parents, frozenset) or not parents or not parents <= known:
                raise ValueError("Missing or unknown citation parents")
            cited.add(path)
            if parents - targets:
                kept.append(pmid)
            else:
                removed.append(path)
        child.card.proposed_alternatives[i].support_pmids = kept
    if cited != links.citations.keys():
        raise ValueError("Extra citation path")
    return child, removed


def replay(raw: Snapshot, links: Links, target: str):
    child, removed = without(raw, links, target)
    result = evaluate(child)
    if result.search() != evaluate(raw).search():
        raise AssertionError("Search history changed")
    return result, removed


def gate_sensitivity(raw: Snapshot, links: Links, groups: Mapping[str, frozenset[str]]) -> dict:
    """Exhaustive up to pairs, only for a supplied complete partition of the observations."""
    from itertools import combinations

    known = set(links.rows.values())
    assigned = set()
    for key, members in groups.items():
        if not _valid(key) or not isinstance(members, frozenset) or not members or assigned & members:
            raise ValueError("Expected distinct, nonempty groups")
        assigned.update(members)
    if not assigned or assigned != known:
        raise ValueError("Incomplete group partition")
    original = evaluate(raw)
    gate = original.score["gate"]
    runs = []
    for size in (1, 2):
        for ids in combinations(sorted(groups), size):
            targets = frozenset.union(*(groups[i] for i in ids))
            child, paths = without_group(raw, links, targets)
            after = evaluate(child)
            if after.search() != original.search():
                raise AssertionError("Search history changed")
            runs.append(dict(groups=list(ids), gate=after.score["gate"], reason=after.score["gate_reason"],
                             removed=paths))
    flips = [r["groups"] for r in runs if r["gate"] != gate]
    minimum = min(map(len, flips), default=None)
    return dict(gate=gate, checked=len(runs), scenarios=runs, minimum=minimum,
                witnesses=[ids for ids in flips if len(ids) == minimum],
                status="changed" if flips else ("unchanged" if len(groups) <= 2 else "no_change_through_two"))
