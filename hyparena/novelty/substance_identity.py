"""Substance identity decided by code: the same ChEMBL molecule family or the same InChIKey connectivity block.

Convention registry: specs/conventions/judgement-conventions-2026-12-13.yaml, `substance_identity`.
Two names are the same substance when they resolve to the same ChEMBL parent / any shared ChEMBL form, or to the
same first 14 characters of the InChIKey (salts, hydrates, stereo-unspecified forms, code and brand names that
PubChem resolves). Code decides identity only; the class relation stays with the reader (`same_class`).

Open in the registry (code abstains, the reader's label is kept):
  - vitamin D forms (ergocalciferol vs cholecalciferol: same substance or same class?);
  - combinations (A+B vs A: "partial match for A" is proposed, not decided);
  - natural extracts without a structure (they do not resolve, so they stay with the reader anyway).

Reference data: hyparena/novelty/data/substance_ids.json (scripts/validation/build_novelty_vocab.py), built from the
PubChem / ChEMBL resolver cache (scripts/validation/agent_classes.py). Names missing from it are "unresolved".
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

DATA = Path(__file__).resolve().parent / "data" / "substance_ids.json"

SAME = "same"
DIFFERENT = "different"
OPEN = "open"

# substance_identity.open: forms whose identity is not decided (code abstains)
OPEN_GROUPS: tuple[tuple[frozenset[str], str], ...] = (
    (frozenset({"ergocalciferol", "cholecalciferol", "vitamin d", "vitamin d2", "vitamin d3", "calcifediol",
                "calcitriol", "alfacalcidol", "paricalcitol"}), "vitamin D forms"),
)
_SPLIT = re.compile(r"\s*(?:\+|/|&|,|\band\b|\bwith\b|\bplus\b)\s*")
_DASHES = str.maketrans({c: "-" for c in "‐‑‒–—−"})


def norm(name: Any) -> str:
    s = str(name or "").translate(_DASHES).strip().lower()
    return re.sub(r"\s+", " ", s)


def components(name: Any) -> list[str]:
    return [p for p in (x.strip() for x in _SPLIT.split(norm(name))) if p]


class Index:
    """Name -> canonical substance id: names linked by a shared ChEMBL id or InChIKey block form one substance."""

    def __init__(self, data: Optional[dict] = None) -> None:
        d = data if data is not None else json.loads(DATA.read_text(encoding="utf-8"))
        names: dict[str, dict] = {norm(k): v for k, v in d["names"].items()}
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)

        for n, r in names.items():
            keys = [f"chembl:{c}" for c in r.get("chembl") or []] + ([f"ik14:{r['ik14']}"] if r.get("ik14") else [])
            for k in keys:
                union(f"name:{n}", k)
        self._id = {n: find(f"name:{n}") for n in names}
        # readable canonical id: the ChEMBL parent of any member, else the InChIKey block
        members: dict[str, list[str]] = {}
        for n, root in self._id.items():
            members.setdefault(root, []).append(n)
        self._label = {}
        for root, ns in members.items():
            par = sorted({names[n].get("parent") for n in ns if names[n].get("parent")})
            ik = sorted({names[n].get("ik14") for n in ns if names[n].get("ik14")})
            self._label[root] = par[0] if par else f"IK:{ik[0]}" if ik else root

    def substance_id(self, name: str) -> Optional[str]:
        root = self._id.get(norm(name))
        return self._label[root] if root else None

    def ids(self, name: Any) -> Optional[tuple[str, ...]]:
        """Canonical ids of every component, or None if any component does not resolve."""
        comps = components(name)
        out = [self.substance_id(c) for c in comps]
        if not comps or any(x is None for x in out):
            return None
        return tuple(sorted(set(out)))  # type: ignore[arg-type]


    def names_in_text(self, text: Any) -> list[str]:
        """Resolvable substance names that occur in a text (whole words, longest first, no overlaps)."""
        t = norm(text)
        found: list[tuple[int, int, str]] = []
        for n in sorted(self._id, key=len, reverse=True):
            if len(n) < 3:
                continue
            for m in re.finditer(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", t):
                if not any(a < m.end() and m.start() < b for a, b, _ in found):
                    found.append((m.start(), m.end(), n))
        return [n for _, _, n in sorted(found)]


@lru_cache(maxsize=1)
def default_index() -> Index:
    return Index()


def _open_group(a: str, b: str) -> Optional[str]:
    for g, why in OPEN_GROUPS:
        if any(x in g for x in components(a)) and any(y in g for y in components(b)):
            return why
    return None


def relation(a: Any, b: Any, index: Optional[Index] = None) -> tuple[Optional[str], str]:
    """Identity of two named interventions: SAME, DIFFERENT, OPEN (no owner decision) or None (unresolved)."""
    ix = index or default_index()
    ca, cb = components(a), components(b)
    if not ca or not cb:
        return None, "empty name"
    if ca == cb or sorted(ca) == sorted(cb):
        return SAME, "same name"
    og = _open_group(str(a), str(b))
    ia, ib = ix.ids(a), ix.ids(b)
    if ia is not None and ia == ib:
        return SAME, "same ChEMBL family / InChIKey block: " + "+".join(ia)
    if og:
        return OPEN, "open: " + og
    if ia is None or ib is None:
        return None, "unresolved: " + ", ".join(n for n in ca + cb if ix.substance_id(n) is None)
    if set(ia) & set(ib):
        return OPEN, "open: combination shares a component"
    return DIFFERENT, "different substances"


def claim_agent(reader_term: Any, claim_text: Any, index: Optional[Index] = None) -> tuple[str, str]:
    """The claim's intervention for identity checks: the reader's term, checked against the claim text.

    Returns (name, status). status "text" = the claim text names exactly one substance and the reader's term is that
    substance or does not resolve; "reader" = the claim text names no resolvable substance; "conflict" = the reader's
    term resolves to another substance than the one named in the claim (the name returned is the one in the text)."""
    ix = index or default_index()
    named = ix.names_in_text(claim_text)
    ids = {ix.substance_id(n) for n in named}
    if len(ids) != 1:
        return str(reader_term or ""), "reader"
    text_name = named[0]
    rid = ix.ids(reader_term)
    if rid is not None and rid != (next(iter(ids)),):
        return text_name, "conflict"
    return text_name, "text"


def identity_key(name: Any, index: Optional[Index] = None) -> str:
    """Grouping key for maturity: canonical ids of the components when they all resolve, else the normalised name."""
    ix = index or default_index()
    ids = ix.ids(name)
    if ids is not None:
        return "+".join(ids)
    toks = sorted({re.sub(r"[^a-z0-9]", "", x) for x in components(name)} - {""})
    return "+".join(toks)
