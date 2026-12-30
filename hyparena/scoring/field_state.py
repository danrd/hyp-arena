"""State of each match field of a record against one claim. Experimental, used by `combined` only.

A technical failure, an unconfirmed "unknown" and a confirmed absence of
information are different states, and none of them is a match. Nothing is read
or recovered here: readings and attempts are given with their sources.
Contract: specs/scoring/v62-combined-acceptance-2026-12-30-r7.yaml to -r10.yaml.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from hyparena.card.models import EvidenceRecord
from hyparena.normalization.record_links import PLACEHOLDERS

FieldName = Literal["intervention", "outcome", "species", "population", "comparator"]
Problem = Literal["missing", "empty", "invalid", "extraction_failed", "schema_error"]
CONTEXT = ("species", "population", "comparator")
CORE = ("intervention", "outcome")          # define the claim: always essential, no mark changes that
FIELDS = (*CORE, *CONTEXT)
MATCH = {"intervention": {"exact"}, "outcome": {"same"}} | {f: {"yes"} for f in CONTEXT}
DIFFERS = {
    "intervention": {"dose_differs", "regimen_differs", "class", "same_class", "related_compound", "category",
                     "no", "different", "none", "other"},
    "outcome": {"narrower", "broader", "other"},
} | {f: {"no"} for f in CONTEXT}


def valid(name: str, value: str) -> bool:
    return value in MATCH[name] | DIFFERS[name] or (name in CONTEXT and value == "n/a")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


class FieldReading(_Strict):
    """What is known about the answer itself, before it became a field of the record."""
    state: Literal["given"] | Problem
    value: str = ""                # only with `given`, required if there is no record of its own

    @model_validator(mode="after")
    def _no_value_with_a_problem(self):
        if self.value and self.state != "given":
            raise ValueError("A field with a problem has no value")
        return self


class Attempt(_Strict):
    field: FieldName
    source_ref: str = Field(min_length=1)
    outcome: Literal["value", "clue", "no_information", "failed"]
    value: str = ""
    place: str = ""                # where in the source, for a value or a clue

    @model_validator(mode="after")
    def _found_somewhere(self):
        if (self.outcome == "value") != bool(self.value) or (self.value and not valid(self.field, self.value)):
            raise ValueError(f"{self.outcome} with value {self.value!r} for {self.field}")
        if self.outcome in ("value", "clue") and not self.place:
            raise ValueError("A value or clue names its place in the source")
        return self


class Reading(_Strict):
    """One record against one claim."""
    fields: dict[FieldName, FieldReading] = Field(default_factory=dict)
    available: tuple[str, ...] = ()          # sources that can be searched for this record
    attempts: tuple[Attempt, ...] = ()

    @field_validator("available")
    @classmethod
    def _named(cls, value):
        if any(not s for s in value):
            raise ValueError("Empty source")
        return value

    @model_validator(mode="after")
    def _listed(self):
        if missing := {a.source_ref for a in self.attempts} - set(self.available):
            raise ValueError(f"Attempts on sources that are not listed as available: {sorted(missing)}")
        return self


class Criticality(_Strict):
    """Whether a claim needs a field to be known. A judgement with its basis, never derived here.

    `not_essential` has no effect on a core field, see `overruled`.
    """
    state: Literal["essential", "not_essential"]
    source_ref: str = Field(min_length=1)


Critical = TypeAdapter(dict[str, dict[FieldName, Criticality]])      # claim ID -> field -> judgement
Readings = TypeAdapter(dict[str, dict[str, Reading]])      # claim ID -> record reference -> reading


@dataclass(frozen=True)
class FieldState:
    field: str
    state: str                     # known | technical | unconfirmed | no_information | clue | conflict
    value: str = ""                # only when known
    relation: str = ""             # match | differs | not_applicable
    problem: str = ""              # kept after a recovery as well
    origin: str = ""               # record | reading | recovered
    attested: bool = False         # a reading confirms that the answer was given
    values: tuple[str, ...] = ()   # contradictory values
    sources: tuple[str, ...] = ()  # sources searched for this field

    @property
    def label(self) -> str:
        return ":".join(x for x in (self.field, self.state, self.problem if self.state == "technical" else "") if x)


def _raw(record: EvidenceRecord, name: str) -> set[str | None]:
    if name == "outcome":
        if record.outcome_match:
            return {record.outcome_match}
        st = str((record.fields or {}).get("match_state:outcome_match", ""))
        if st == "empty":
            return {""}
        if st == "unknown":
            return {"unknown"}
        if st.startswith("invalid:"):
            return {st.split(":", 1)[1] or "invalid"}
        return {None}
    keys = ("intervention_match",) if name == "intervention" else (name, f"{name}_match")
    return {record.qualifiers_match[k].strip() for k in keys if k in record.qualifiers_match} or {None}


def _one(name: str, record: EvidenceRecord | None, reading: Reading | None) -> FieldState:
    answer = reading.fields.get(name) if reading else None
    attempts = [a for a in reading.attempts if a.field == name] if reading else []
    sources = tuple(sorted({a.source_ref for a in attempts}))
    problem, unknown, stated = "", False, set()

    raw = set() if record is None else _raw(record, name)
    if answer and answer.state != "given":
        raw, problem = set(), answer.state         # whatever stands in the record is a default, not an answer
    elif answer and answer.value:
        raw.add(answer.value)
    elif record is None:
        problem = "not_read_for_target"
    for value in sorted(raw, key=str):
        if value is None:
            problem = problem or "missing"
        elif not value:
            problem = problem or "empty"
        elif value.casefold() in PLACEHOLDERS:
            unknown = True
        elif valid(name, value):
            stated.add(value)
        else:
            problem = "invalid"
    if stated:
        problem, unknown = "", False
    values = stated | {a.value for a in attempts if a.outcome == "value"}
    if len(values) > 1:
        return FieldState(name, "conflict", problem=problem, values=tuple(sorted(values)), sources=sources)
    if values:
        value = values.pop()
        relation = "match" if value in MATCH[name] else "differs" if value in DIFFERS[name] else "not_applicable"
        origin = "recovered" if not stated else "record" if record is not None else "reading"
        return FieldState(name, "known", value, relation, problem, origin,
                          attested=bool(answer and answer.state == "given") or origin == "recovered", sources=sources)
    if any(a.outcome == "clue" for a in attempts):
        return FieldState(name, "clue", problem=problem, sources=sources)
    searched = {a.source_ref for a in attempts if a.outcome == "no_information"}
    if reading and reading.available and searched == set(reading.available):
        return FieldState(name, "no_information", problem=problem, sources=sources)
    return FieldState(name, "unconfirmed" if unknown and not problem else "technical", problem=problem, sources=sources)


def resolve(record: EvidenceRecord | None, reading: Reading | None) -> tuple[FieldState, ...]:
    """States of all fields. `record` is None when its own fields were read against another claim."""
    return tuple(_one(name, record, reading) for name in FIELDS)


def fill(record: EvidenceRecord, values: dict[str, str]) -> EvidenceRecord:
    """Private copy with the given match fields. An empty value leaves the field out."""
    match = dict(record.qualifiers_match)
    for name, value in values.items():
        if name == "outcome":
            continue
        for key in (name, f"{name}_match"):
            match.pop(key, None)
        if value:
            match["intervention_match" if name == "intervention" else name] = value
    out = record.model_copy(deep=True, update={"qualifiers_match": match})
    if "outcome" in values:
        out.outcome_match = values["outcome"]
    return out


def overruled(critical: Mapping[str, Mapping[str, Criticality]]) -> tuple[tuple[str, str], ...]:
    """(claim ID, field) of marks that call a core field not essential."""
    return tuple(sorted((c, f) for c, marks in critical.items() for f, m in marks.items()
                        if f in CORE and m.state == "not_essential"))


def verdict(states: Iterable[FieldState], critical: Mapping[str, Criticality] | None = None,
            ) -> tuple[str, str, tuple[str, ...], tuple[str, ...]] | None:
    """(outcome, reason, details, questions) of a row with unresolved fields.

    None = nothing is in the way: every field is known, or the claim does not need those
    without information. They stay unknown, a mark never turns them into a match.
    """
    left = [s for s in states if s.state != "known"]
    kinds, details = {s.state for s in left}, tuple(s.label for s in left)
    if kinds & {"technical", "unconfirmed"}:
        return "technical", "needs_recovery", details, ()
    if kinds & {"conflict", "clue"}:
        return "undecided", "open_question", details, tuple(q for k, q in (
            ("conflict", "conflicting_applicability"), ("clue", "partial_applicability")) if k in kinds)
    marks = {"essential" if s.field in CORE else critical[s.field].state if critical and s.field in critical else ""
             for s in left}
    if "essential" in marks:
        return "reference", "no_information", details, ()
    return ("undecided", "open_question", details, ("criticality",)) if "" in marks else None
