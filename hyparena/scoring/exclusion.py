"""Agreed part of the exclusion rule on an assembled hypothesis. Experimental, imported by no engine module.

One predicate serves a necessary background premise and a required link: a
direct, applicable and sufficiently precise finding against, and no admitted
direct finding for. Margins, intervals, necessity and weights come from the
caller with their source, nothing is derived or defaulted. What is not agreed
stays an open question. Contract: specs/scoring/v62-combined-acceptance-2026-12-30-r11.yaml
and -r12.yaml.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from hyparena.card.models import Claim, EvidenceRecord, HypothesisCard
from hyparena.scoring import rules_v3 as r3, rules_v4
from hyparena.scoring.combined import Assembly
from hyparena.scoring.interval_claim import assess_interval

LABEL = {"evidence": "direct_support", "counterevidence": "direct_contradiction"}


class _Given(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True, allow_inf_nan=False)
    source_ref: str = Field(min_length=1)


class Margin(_Given):
    """What the claim asserts about the effect. An example parameter, no value is approved."""
    operator: Literal[">=", ">", "<=", "<", "abs_lt"]
    value: Decimal
    measure: str = Field(min_length=1)          # for example smd
    kind: Literal["difference", "ratio"] = "difference"


class Estimate(_Given):
    """Closed interval of one estimate, with its order of groups relative to the claim."""
    lower: Decimal
    upper: Decimal
    orientation: Literal["forward", "reverse"]
    measure: str = Field(min_length=1)
    kind: Literal["difference", "ratio"] = "difference"

    @model_validator(mode="after")
    def _interval(self):
        if self.lower > self.upper or (self.kind == "ratio" and self.lower <= 0):
            raise ValueError("Not an interval of this kind")
        return self


class Necessity(_Given):
    state: Literal["necessary", "not_necessary"]


class Balance(_Given):
    """Summed weights of the two sides as computed elsewhere. Only a warning depends on them."""
    plus: Decimal = Field(ge=0)
    minus: Decimal = Field(ge=0)


Margins = TypeAdapter(dict[str, Margin])
Estimates = TypeAdapter(dict[str, Estimate])
Necessities = TypeAdapter(dict[str, Necessity])
Balances = TypeAdapter(dict[str, Balance])


@dataclass(frozen=True)
class Finding:
    """One vote as this stage sees it."""
    path: str
    claim_id: str
    unit: str
    side: str
    n_total: int | None
    direct: bool
    failed: tuple[str, ...]         # why it is not direct
    gaps: tuple[str, ...]           # documented gaps of the vote
    precision: str = ""             # direct minus only: excludes | insufficient | open
    detail: str = ""                # reason of the interval check, or the open question
    questions: tuple[str, ...] = () # about its role as a ground, its precision included


@dataclass(frozen=True)
class ClaimResult:
    claim_id: str
    role: str                       # link | background | other
    refutation: str                 # refuted | not_refuted | undecided, the same predicate for every role
    outcome: str                    # excluded | not_excluded | undecided
    questions: tuple[str, ...] = ()
    refuting: tuple[tuple[str, int | None], ...] = ()   # (path, N) of sufficient findings against
    blocking: tuple[tuple[str, int | None], ...] = ()   # (path, N) of direct findings for
    blocked_by_direct_plus: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Exclusion:
    claims: tuple[ClaimResult, ...]
    findings: tuple[Finding, ...]
    unmatched: tuple[tuple[str, str], ...] = ()         # (input, key) without a claim or record

    @property
    def outcome(self) -> str:
        """Evidence only. `not_excluded` does not pass any other check of the hypothesis."""
        seen = {c.outcome for c in self.claims}
        return next((o for o in ("excluded", "undecided") if o in seen), "not_excluded")


def _role(claim: Claim) -> str:
    if rules_v4._is_pure_background(claim):
        return "background"
    # The links whose refutation filters in the present engine (rules_v3.evaluate).
    required = claim.role in ("outcome", "mechanism") or claim.link in ("engagement", "pathway", "effect", "step", "outcome")
    return "link" if required else "other"


def _not_direct(record: EvidenceRecord, side: str, unread: bool = False) -> tuple[str, ...]:
    """Same checks for both signs. `unread`: fields may be missing because they are still to be resolved."""
    checks = {
        "relation": record.relation_to_claim == LABEL.get(side),
        "context": r3.context_level(record) == "exact",
        "outcome": record.outcome_match == "same" or (unread and not record.outcome_match),
        "design": r3.record_design(record) in r3.TOP_DESIGNS,
        "comparison": record.comparison == "between_groups",
        "usable": r3.usable(record, "v3.1"),
        "gate_role": record._gate_eligible,
    }
    return tuple(name for name, passed in checks.items() if not passed)


def _precision(margin: Margin | None, intervals: set[Estimate]) -> tuple[str, str]:
    """(state, detail) of a finding against: excludes | insufficient | open."""
    if not margin or not intervals:
        return "open", "null_precision"
    if len({(e.lower, e.upper, e.orientation, e.measure, e.kind) for e in intervals}) > 1:
        return "open", "interval_conflict"
    e = next(iter(intervals))
    if (e.measure, e.kind) != (margin.measure, margin.kind):
        return "open", "measure_mismatch"
    found = assess_interval(e.lower, e.upper, operator=margin.operator, target=margin.value, scale=e.kind,
                            orientation=e.orientation)
    return ("excludes" if found.sign == -1 else "insufficient"), found.reason


@dataclass(frozen=True)
class _Pending:
    """A row without a decision that could still refute or block."""
    side: str
    questions: frozenset[str]
    excludes: bool = False


def _predicate(findings: list[Finding], pending: list[_Pending], nulls: set[str],
               any_choice: bool) -> tuple[str, set[str]]:
    """(refutation, questions). A question is asked only if its answer can change the result.

    `nulls`: paths of inconclusive nulls. `any_choice`: whichever overlapping estimate is chosen, it refutes.
    """
    def questions(items):
        return set().union(*(x.questions for x in items))

    minus = [f for f in findings if f.direct and f.side == "counterevidence"]
    plus = [f for f in findings if f.direct and f.side == "evidence"]
    if any(not f.questions for f in plus):
        return "not_refuted", set()
    refuting = any(f.precision == "excludes" and not f.questions for f in minus) or any_choice
    if not refuting:
        asked = questions([f for f in minus if f.precision != "insufficient"] + [p for p in pending if p.side == "counterevidence"])
        pool = [f for f in minus if f.path in nulls]
        if len(pool) > 1:
            asked |= {"null_pooling"} | questions(pool)
        if not asked:
            return "not_refuted", set()
    else:
        asked = set()
    asked |= questions(plus + [p for p in pending if p.side == "evidence"])
    return ("undecided", asked) if asked else ("refuted", set())


def evaluate(card: HypothesisCard, assembly: Assembly, *, margins: dict | None = None, estimates: dict | None = None,
             necessity: dict | None = None, balance: dict | None = None) -> Exclusion:
    """Whether the evidence excludes the hypothesis, as far as the rules are agreed. Inputs are not modified.

    `margins`, `necessity` and `balance` are given by claim ID, `estimates` by record reference.
    """
    margins, estimates = Margins.validate_python(margins or {}), Estimates.validate_python(estimates or {})
    necessity, balance = Necessities.validate_python(necessity or {}), Balances.validate_python(balance or {})
    units = {u.key: u for u in assembly.view.topology.index.units}
    unknown = {frozenset((r.a, r.b)) for r in assembly.view.topology.relations if r.state == "unknown"}

    # An interval describes the estimate, so it holds for all its reports.
    unit_of = {path: u.key for u in units.values() for path in u.parents}
    intervals = defaultdict(set)
    for p in assembly.view.places:
        if p.reference in estimates:
            intervals[unit_of[p.path]].add(estimates[p.reference])

    decisions, votes = defaultdict(list), defaultdict(list)
    claim_of = {}
    for d in assembly.decisions:
        if not d.path.startswith("alternatives["):
            decisions[d.claim_id].append(d)
            claim_of[d.path] = d.claim_id
    for v in assembly.votes:
        if v.path in claim_of:
            votes[claim_of[v.path]].append(v)

    results, findings = [], []
    for claim in sorted(card.claims, key=lambda c: c.id):
        margin, rows = margins.get(claim.id), decisions[claim.id]
        # Estimates admitted on the claim, whatever became of them in the selection.
        present = {d.unit for d in rows if d.outcome in ("undecided", "technical")
                   or (d.stage == "selection" and d.reason != "extraction_conflict")}

        def ground(unit, gaps=()):
            """Open questions about a direct estimate as a ground for or against an exclusion."""
            unclear = any(frozenset((unit, other)) in unknown for other in present - {unit})
            return {q for q, on in (("gap_role", gaps), ("unclear_overlap_gate", unclear),
                                    ("multiple_study_ids", len(units[unit].study_ids) > 1)) if on}

        def precision(unit):
            return ("insufficient", "marked") if unit in assembly.insufficient else _precision(margin, intervals[unit])

        found, nulls = [], set()
        for v in votes[claim.id]:
            failed = _not_direct(v.record, v.side) + (("indirect",) if "indirect" in v.barred else ())
            state, detail, questions = "", "", set() if failed else ground(v.unit, v.gaps)
            if v.side == "counterevidence" and not failed:
                state, detail = precision(v.unit)
                if state == "open":
                    questions.add(detail)
                if detail == "inconclusive" and v.record.effect == "no_effect":
                    nulls.add(v.path)
            found.append(Finding(v.path, claim.id, v.unit, v.side, v.record.n_total, not failed, failed, v.gaps,
                                 state, detail, tuple(sorted(questions))))
        findings += found

        pending = {}
        for d in rows:
            if d.outcome not in ("undecided", "technical") or " -> " in d.path:    # a D6 copy is indirect
                continue
            side = d.side or d.path.rsplit(".", 1)[1].partition("[")[0]
            if side not in LABEL or _not_direct(assembly.row(d.path), side, unread=d.stage == "applicability"):
                continue
            questions, state = set(d.questions or ("pending_recovery",)) | ground(d.unit), ""
            if side == "counterevidence":
                state, detail = precision(d.unit)
                if state == "insufficient":
                    continue
                if state == "open":
                    questions.add(detail)
            pending[d.unit] = _Pending(side, frozenset(questions), excludes=state == "excludes")
        # An open choice between overlapping estimates does not matter if each of them refutes.
        by = {d.unit: set(d.by) for d in rows if d.outcome == "undecided"}

        def settled(unit):
            group, todo = set(), {unit}
            while todo:
                group |= todo
                todo = set().union(*(by.get(u, ()) for u in todo)) - group
            return all(u in pending and pending[u].excludes and pending[u].questions == {"overlap_choice"} for u in group)

        any_choice = any(settled(u) for u in pending)
        refutation, questions = _predicate(found, list(pending.values()), nulls, any_choice)
        role = _role(claim)
        outcome = {"refuted": "excluded", "not_refuted": "not_excluded"}.get(refutation, "undecided")
        if role == "background" and outcome != "not_excluded":
            if claim.id not in necessity:
                outcome = "undecided"
                questions.add("premise_necessity")
            elif necessity[claim.id].state == "not_necessary":
                outcome = "not_excluded"
        elif role == "other":
            outcome = "not_excluded"
        refuting = tuple((f.path, f.n_total) for f in found if f.precision == "excludes")
        blocking = tuple((f.path, f.n_total) for f in found if f.direct and f.side == "evidence")
        weights = balance.get(claim.id)
        outweighed = weights is not None and weights.minus > weights.plus and outcome != "excluded"
        results.append(ClaimResult(claim.id, role, refutation, outcome, tuple(sorted(questions)), refuting, blocking,
                                   refutation == "not_refuted" and bool(refuting and blocking),
                                   ("outweighed_without_refutation",) if outweighed else ()))

    ids, refs = {c.id for c in card.claims}, {p.reference for p in assembly.view.places}
    unmatched = [(name, key) for name, given, known in (("margins", margins, ids), ("necessity", necessity, ids),
                                                        ("balance", balance, ids), ("estimates", estimates, refs))
                 for key in given if key not in known]
    return Exclusion(tuple(results), tuple(sorted(findings, key=lambda f: f.path)), tuple(sorted(unmatched)))
