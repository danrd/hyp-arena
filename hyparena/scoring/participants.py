"""P1b: reconcile readings, then select at most one estimate per dependency block.

Only explicit, source-backed assignments may establish disjointness. No
participant identities are needed: labels refer to disjoint sets, not people.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from hyparena.card.models import ClaimVerification, EvidenceRecord
from hyparena.scoring import rules_v3, study_identity

POLICY = "participants"
VERSION = "v6.2-p1b"


class Assignment(BaseModel):
    """Observation and population labels share a namespace throughout a card."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)
    source_ref: str = Field(min_length=1)
    observation: str = Field(min_length=1)
    blocks: frozenset[str] = frozenset()  # empty = unknown, never 'no participants'
    priority: int = Field(default=0, ge=0, strict=True)
    pool: str = ""  # compatible estimand, comparator and time; empty forbids pooling

    @field_validator("observation", "source_ref", "pool")
    @classmethod
    def no_placeholder(cls, value):
        if value.casefold() in {"?", "unknown"}:
            raise ValueError("Placeholder is not an identifier")
        return value

    @field_validator("blocks")
    @classmethod
    def valid_labels(cls, blocks):
        if any(s.casefold() in {"", "?", "unknown"} for s in blocks):
            raise ValueError("Use an empty list for unknown membership")
        return blocks


Plan = TypeAdapter(dict[str, Assignment])


def reference(r: EvidenceRecord) -> str:
    """An explicit row reference distinguishes estimates within one document."""
    row = r.fields.get("result_ref")
    return r.record_id if row is None else f"{r.record_id}#{row}"


@dataclass
class Entry:
    record: EvidenceRecord
    side: str
    assignment: Assignment
    study: str | None

    @property
    def obs(self):
        return self.assignment.observation

    @property
    def summary(self):
        return self.record.design in {"review", "meta_analysis"}

    @property
    def order(self):
        r = self.record
        return (r._routed_from_background, self.summary, r.report_type != "primary_study",
                reference(r), r.model_dump_json())


def relation(a: Entry, b: Entry) -> str:
    x, y = a.assignment.blocks, b.assignment.blocks
    if x and y:
        return "shared" if x & y else "disjoint"
    if a.study is not None and a.study == b.study:
        return "shared"
    return "unknown"


def _conflict(entries: list[Entry]) -> bool:
    # The input contract requires canonical orientation and units. Do not
    # compare free-text formatting or infer an effect from sample size.
    def differs(values):
        return len({v for v in values if v not in (None, "", "unknown")}) > 1

    # D6 assigns a side at routing time. It cannot contradict a reading at the
    # destination, but its source measurements must still agree with that reading.
    return (differs(e.side for e in entries if e.side != "no_stance" and not e.record._routed_from_background)
            or differs(e.record.effect for e in entries)
            or differs(e.record.n_total for e in entries)
            or differs(e.record.effect_d for e in entries)
            or differs(e.record.effect_percent for e in entries)
            or differs(e.assignment.blocks for e in entries if e.assignment.blocks)
            or differs(e.assignment.pool for e in entries)
            or differs(e.assignment.priority for e in entries))


def components(rows: list[Entry], separate: bool):
    """Connected components including possible edges only in the main calculation."""
    pending = {e.obs: e for e in rows}
    while pending:
        block = [pending.pop(min(pending))]
        for a in block:
            for name, b in list(pending.items()):
                edge = relation(a, b)
                if edge == "shared" or (edge == "unknown" and not separate):
                    block.append(pending.pop(name))
        yield sorted(block, key=lambda e: e.obs)


class Reduction:
    """One local calculation. No policy state is shared between calls."""

    def __init__(self, plan, *, separate=False, choice=None):
        self.plan = Plan.validate_python(plan)
        self.separate = separate
        self.choice = choice  # (claim_id, observation), one intervention at a time
        self.choices = set()
        self.trace = []
        self.dropped_reviews = 0

    def _entry(self, record, side):
        ref = reference(record)
        info = self.plan.get(ref)
        if info is None:
            # Merge only exact repeats. A PMID is not an observation identifier.
            digest = hashlib.sha256(json.dumps(record.model_dump(), sort_keys=True).encode()).hexdigest()
            info = Assignment(source_ref=ref or "unattributed", observation=f"unmapped:{digest}")
        # D6 copies may already carry a *background component* key. Recover
        # the study from the original fields when comparing at a new target.
        study, _ = study_identity.resolve(record)
        if not record.cohort_or_trial_id and not record.reports_trial:
            study = "document:" + record.record_id
        return Entry(record, side, info, study)

    def reduce(self, cv: ClaimVerification) -> ClaimVerification:
        groups = defaultdict(list)
        for side in ("evidence", "counterevidence", "no_stance"):
            for r in getattr(cv, side):
                if not rules_v3.usable(r, "v3.1"):
                    continue
                # A promoted row also remains in no_stance in the old reader.
                # Retain an explicitly mapped but uninformative target (F3).
                # An unrelated row must not displace a valid estimate.
                if side == "no_stance" and (
                    reference(r) not in self.plan or r.relation_to_claim == "irrelevant"
                    or r.outcome_match == "other"
                    or r.qualifiers_match.get("intervention_match") in {"no", "different", "none", "other"}
                ):
                    continue
                e = self._entry(r, side)
                groups[e.obs].append(e)

        def log(reason, rows, **details):
            self.trace.append(dict(claim_id=cv.id, reason=reason,
                                   observations=[e.obs for e in rows],
                                   parent_ids=[reference(e.record) for e in rows],
                                   sources=[e.assignment.source_ref for e in rows],
                                   blocks=[sorted(e.assignment.blocks) for e in rows],
                                   priorities=[e.assignment.priority for e in rows], **details))

        rows = []
        for obs, readings in sorted(groups.items()):
            readings.sort(key=lambda e: (e.side == "no_stance", e.order))
            if _conflict(readings):
                log("extraction_conflict", readings)
                continue
            if len(readings) > 1:
                log("one_observation", readings, retained=reference(readings[0].record))
            retained = readings[0]
            # Complete a repeated estimate from concordant source-backed
            # declarations only. Missing fields are not evidence of conflict.
            blocks = next((e.assignment.blocks for e in readings if e.assignment.blocks), frozenset())
            pool = next((e.assignment.pool for e in readings if e.assignment.pool), "")
            retained.assignment = retained.assignment.model_copy(update={"blocks": blocks, "pool": pool})
            rows.append(retained)

        # Resolve summaries before building components. A review covering A
        # and B must not join two otherwise disjoint primary trials.
        primaries = [e for e in rows if not e.summary]
        summaries = [e for e in rows if e.summary]
        excluded = set()
        uncertain = set()
        for review in summaries:
            overlap = [e for e in primaries if relation(e, review) != "disjoint"]
            if not overlap:
                continue
            possible = [e for e in overlap if relation(e, review) == "unknown"]
            if self.separate:
                overlap = [e for e in overlap if relation(e, review) == "shared"]
                if not overlap:
                    continue
            elif possible:
                uncertain.update(e.obs for e in [review, *possible])
            key = (cv.id, review.obs)
            self.choices.add(key)
            if self.choice == key:
                excluded.update(e.obs for e in overlap)
                log("summary_instead", [review, *overlap])
            else:
                excluded.add(review.obs)
                self.dropped_reviews += 1
                log("summary_overlap", [review, *overlap], possible=[e.obs for e in possible])

        kept = {"evidence": [], "counterevidence": []}
        for block in components([e for e in rows if e.obs not in excluded], self.separate):
            priority = min(e.assignment.priority for e in block)
            best = [e for e in block if e.assignment.priority == priority]
            unknown = any(not e.assignment.blocks or e.obs in uncertain for e in block)
            bridged = any(relation(a, b) == "disjoint" for a, b in combinations(block, 2))
            if len(best) > 1:
                self.choices.update((cv.id, e.obs) for e in best)
                picked = [e for e in best if self.choice == (cv.id, e.obs)]
                if not picked:
                    log("ambiguous_estimate", block, bridged_disjoint=bridged, unknown=unknown)
                    continue
                best = picked
            e = best[0]
            if e.side == "no_stance":
                log("target_without_vote", block, target=e.obs)
                continue
            r = e.record.model_copy()
            r._study_key = "component:" + json.dumps([x.obs for x in block])
            r._gate_eligible = r._gate_eligible and (self.separate or not unknown)
            r._pool_key = e.assignment.pool
            kept[e.side].append(r)
            log("selected", block, target=e.obs, side=e.side, unknown=unknown,
                bridged_disjoint=bridged, gate_eligible=r._gate_eligible,
                pool=r._pool_key, n=r.n_total, group=r._study_key)
        return cv.model_copy(update=kept)
