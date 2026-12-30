"""Read-only view of engine records as units and group relations (method-evolution.md, section 3.1 I).

No policy calls it. It attaches no keys to records, drops nothing and decides
nothing about sides, weights or gates. In particular `identity_only` keeps its
own handling of two registrations.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from hyparena.card.models import ClaimVerification, EvidenceRecord
from hyparena.normalization.group_topology import Membership, Statement, Topology, topology
from hyparena.normalization.record_links import Row
from hyparena.scoring.participants import Plan, reference

IDENTIFIERS = ("cohort_or_trial_id", "reports_trial")
# How a row relates to one claim is not a property of the row: the same reading
# used for two claims stays one unit. Everything else must agree for a copy.
CLAIM_FIELDS = {"relation_to_claim", "qualifiers_match", "outcome_match"}
ROUTING_FLAGS = {"routed_from_background_null"}


@dataclass(frozen=True)
class Place:
    path: str          # as in study_identity.prepare
    claim_id: str
    side: str          # evidence | counterevidence | no_stance
    reference: str     # as in the P1b plan


@dataclass(frozen=True)
class View:
    topology: Topology
    places: tuple[Place, ...]
    unmatched: tuple[str, ...]     # references of the plan and statements without a record


def _content(record: EvidenceRecord) -> dict:
    data = record.model_dump(mode="json", exclude=CLAIM_FIELDS | set(IDENTIFIERS))
    data["flags"] = sorted(set(data["flags"]) - ROUTING_FLAGS)
    if isinstance(data.get("fields"), dict):
        data["fields"] = {k: v for k, v in data["fields"].items() if not str(k).startswith("match_state:")}
    return data


def view(claims: Iterable[ClaimVerification], alternatives: dict[str, ClaimVerification] | None = None,
         participant_plan: dict | None = None, statements: Iterable[Statement] = ()) -> View:
    """`statements` name records by `reference`, and hold for every row with that reference."""
    plan = Plan.validate_python(participant_plan or {})
    sources = [(f"claims[{i}]", cv) for i, cv in enumerate(claims)]
    sources += [(f"alternatives[{name}]", cv) for name, cv in (alternatives or {}).items()]
    rows, places, memberships, paths = [], [], [], defaultdict(list)
    for prefix, cv in sources:
        for side in ("evidence", "counterevidence", "no_stance"):
            for i, record in enumerate(getattr(cv, side)):
                path, ref = f"{prefix}.{side}[{i}]", reference(record)
                info = plan.get(ref)
                rows.append(Row(path, record.record_id, {f: getattr(record, f) for f in IDENTIFIERS},
                                result_ref=str(record.fields.get("result_ref", "")),
                                observation=info.observation if info else "", content=_content(record)))
                places.append(Place(path, cv.id, side, ref))
                paths[ref].append(path)
                if info:
                    memberships.append(Membership(path, info.blocks, info.source_ref))
    statements = list(statements)
    if same := [s.a for s in statements if s.a == s.b]:
        raise ValueError(f"A statement needs two references: {same}")
    unmatched = (plan.keys() | {r for s in statements for r in (s.a, s.b)}) - paths.keys()
    said = [Statement(a, b, s.state, s.source_ref) for s in statements
            for a in paths.get(s.a, ()) for b in paths.get(s.b, ())]
    return View(topology(rows, memberships, said), tuple(sorted(places, key=lambda p: p.path)), tuple(sorted(unmatched)))
