"""Experimental assembly of the v6.2 checks in the agreed order. Not a scoring policy.

identity -> applicability on the target claim -> background selection -> D6 ->
selection on the other claims. Stops before weights and gates, and no engine
module calls it. Whatever the agreed rules do not settle is `undecided` and
blocks the handoff. Contract: specs/scoring/v62-combined-acceptance-2026-12-30-r4.yaml
to -r11.yaml.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import combinations
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard
from hyparena.normalization.group_topology import Statement
from hyparena.scoring import applicability, field_state, participants, rules_v4
from hyparena.scoring.record_topology import View, view

SIDES = ("evidence", "counterevidence", "no_stance")


class Precision(BaseModel):
    """An external judgement about one estimate. Never derived here, a margin is not approved."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)
    state: Literal["informative", "insufficient"]
    source_ref: str = Field(min_length=1)


Marks = TypeAdapter(dict[str, Precision])


@dataclass(frozen=True)
class Decision:
    path: str                      # input row, for a D6 copy "origin -> claim"
    claim_id: str
    unit: str
    stage: str                     # applicability | selection
    outcome: str                   # vote | repeat | silent | refused | undecided | technical | reference
    reason: str = ""
    side: str = ""                 # side of the vote, after the applicability check
    details: tuple[str, ...] = ()
    by: tuple[str, ...] = ()       # units responsible for a refusal or question
    questions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Route:
    path: str
    claim_id: str                  # target, or the background claim when no target was found
    reason: str                    # routed, or why not


@dataclass(frozen=True)
class Vote:
    path: str
    place: str                     # "claims[i]" or "alternatives[name]"
    side: str
    unit: str
    record: EvidenceRecord = field(repr=False)   # private copy
    barred: tuple[str, ...] = ()   # why it cannot be a strict refutation or block one
    gaps: tuple[str, ...] = ()     # fields without information that the claim does not need


@dataclass(frozen=True)
class Fields:
    """Match fields of one row or D6 copy against its target claim, with the sources searched."""
    path: str
    claim_id: str
    states: tuple[field_state.FieldState, ...]


@dataclass(frozen=True)
class Assembly:
    view: View
    decisions: tuple[Decision, ...]
    routes: tuple[Route, ...]
    votes: tuple[Vote, ...]
    unmatched_marks: tuple[str, ...] = ()        # precision marks without a record
    fields: tuple[Fields, ...] = ()
    unmatched_readings: tuple[tuple[str, str], ...] = ()   # (claim, reference) without a row or copy
    unmatched_criticality: tuple[str, ...] = ()            # claims without a verification
    overruled_marks: tuple[tuple[str, str], ...] = ()      # (claim, field) wrongly called not essential, without effect
    insufficient: frozenset[str] = frozenset()             # units with an external mark of insufficient precision
    _claims: tuple[ClaimVerification, ...] = field(repr=False, default=())
    _alternatives: tuple[tuple[str, ClaimVerification], ...] = field(repr=False, default=())

    @property
    def undecided(self) -> tuple[Decision, ...]:
        return tuple(d for d in self.decisions if d.outcome == "undecided")

    @property
    def open(self) -> tuple[Decision, ...]:
        """Undecided rows and votes whose weight is an open question."""
        return tuple(d for d in self.decisions if d.questions)

    @property
    def technical(self) -> tuple[Decision, ...]:
        """Rows to be recovered from the source before anything can be said about them."""
        return tuple(d for d in self.decisions if d.outcome == "technical")

    @property
    def references(self) -> tuple[Decision, ...]:
        """Kept without a contribution: the available sources say nothing about a match."""
        return tuple(d for d in self.decisions if d.outcome == "reference")

    @property
    def unattested(self) -> tuple[str, ...]:
        """Votes with an `exact` intervention that may be the default of the reader."""
        exact = {f.path for f in self.fields for s in f.states
                 if s.field == "intervention" and s.value == "exact" and not s.attested}
        return tuple(v.path for v in self.votes if v.path in exact)

    def row(self, path: str) -> EvidenceRecord:
        """Private copy of an input row as it was read, with recovered values and without unresolved ones."""
        place, side, index = re.fullmatch(r"(.+)\.(\w+)\[(\d+)\]", path).groups()
        places = {f"claims[{i}]": cv for i, cv in enumerate(self._claims)}
        places |= {f"alternatives[{name}]": cv for name, cv in self._alternatives}
        states = next((f.states for f in self.fields if f.path == path), ())
        return field_state.fill(getattr(places[place], side)[int(index)],
                                {s.field: s.value for s in states if s.state != "known" or s.origin == "recovered"})

    def verifications(self) -> tuple[list[ClaimVerification], dict[str, ClaimVerification]]:
        """Voting rows in the form the engine reads. An open question never becomes a silent choice."""
        if self.open:
            raise ValueError(f"Open questions: {[(d.path, d.questions) for d in self.open]}")
        if self.technical or self.unattested:
            raise ValueError(f"To recover: {[(d.path, d.details) for d in self.technical]}, "
                             f"not attested as exact: {list(self.unattested)}")

        def build(cv, place):
            rows = defaultdict(list)
            for v in self.votes:
                if v.place == place:
                    r = v.record.model_copy(deep=True)
                    r._study_key = "unit:" + v.unit
                    r._pool_key = ""           # joint reading of several nulls is not approved
                    r._gate_eligible = r._gate_eligible and not v.barred
                    rows[v.side].append(r)
            return cv.model_copy(update={side: rows[side] for side in SIDES})

        return ([build(cv, f"claims[{i}]") for i, cv in enumerate(self._claims)],
                {name: build(cv, f"alternatives[{name}]") for name, cv in self._alternatives})


@dataclass
class _Reading:
    path: str
    side: str
    record: EvidenceRecord
    routed_from: _Status | None = None     # selection result of the origin on its background claim
    gaps: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Status:
    outcome: str
    reason: str = ""
    by: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()


@dataclass
class _Candidate:
    """Admitted readings of one unit on one claim, the retained one first."""
    entries: list[tuple[_Reading, participants.Entry]]
    marks: frozenset[str] = frozenset()

    @property
    def indirect(self) -> bool:
        return self.entries[0][0].record.relation_to_claim == "related"

    @property
    def precision_question(self) -> str | None:
        """An indirect null counts if it is informative, whichever way it came."""
        record = self.entries[0][0].record
        null = self.side != "no_stance" and self.indirect and record.effect not in applicability.DIRECTIONS
        return "null_precision" if null and len(self.marks) != 1 else None

    @property
    def barred(self) -> tuple[str, ...]:
        imprecise = self.side == "counterevidence" and "insufficient" in self.marks
        return tuple(name for name, on in (("indirect", self.indirect), ("insufficient_precision", imprecise)) if on)

    @property
    def side(self) -> str:
        return self.entries[0][0].side

    @property
    def routed(self) -> bool:
        """The retained reading is a D6 copy: the unit has no voting reading of its own."""
        return self.entries[0][0].routed_from is not None

    @property
    def priority(self) -> int:
        return min(e.assignment.priority for _, e in self.entries)

    @property
    def conflict(self) -> bool:
        return participants._conflict([e for _, e in self.entries])


def _check(record: EvidenceRecord, side: str, claim: Claim, *, alternative: bool = False,
           upstream: set[str] | None = None) -> tuple[str, str, EvidenceRecord, str, tuple[str, ...]]:
    """(state, side, record, reason, details). The checks themselves are those of v62a, one row at a time."""
    if alternative and applicability.species_mismatch(record, claim.model_copy(update={"role": "outcome"})):
        return "undecided", side, record, "species_mismatch", ("alternative_species",)
    checks = applicability.Checks()
    direction = rules_v4._expected_claim_direction(claim)
    out = checks.apply(ClaimVerification(id=claim.id, **{side: [record]}), claim, direction)
    event = checks.trace[-1] if checks.trace else {}
    reason, details = event.get("reason", ""), tuple(event.get("failed_checks", ()))
    if (details == ("direction",) and record.effect == "no_effect" and direction in applicability.DIRECTIONS
            and "direction_mismatch" not in record.flags):
        # Every condition of the class transfer holds and the effect is a null.
        if side == "evidence":
            return "refused", side, record, "sign_conflict", ()
        kept = record.model_copy(deep=True)
        kept._gate_eligible = False
        out, reason, details = out.model_copy(update={"counterevidence": [kept]}), "class_transfer_counterevidence", ()
    for target in ("evidence", "counterevidence"):
        for kept in getattr(out, target):
            # The stage filter runs on claims only, as in the engine.
            if not alternative and not rules_v4._filter_records_v4(
                    [kept], claim, against=target == "counterevidence", upstream_pmids=upstream):
                return "refused", target, kept, "stage_filter", ()
            return "admitted", target, kept, reason, details
    if reason == "transfer_not_verified" and "same_outcome" in details:
        reason = "other_outcome"
    return "refused", side, record, reason, details


_BEST = {"outcome": "same", "species": "yes", "population": "yes", "comparator": "yes"}


def _check_fields(record: EvidenceRecord, side: str, claim: Claim, states: tuple[field_state.FieldState, ...],
                  plan: dict, critical: dict | None = None, **kw,
                  ) -> tuple[str, str, EvidenceRecord, str, tuple[str, ...], tuple[str, ...]]:
    """`_check` with recovered values, or the state of a row that cannot be checked yet. Adds the questions."""
    record = field_state.fill(record, {s.field: s.value for s in states if s.origin == "recovered"})
    left = field_state.verdict(states, critical)
    gaps = _gaps(states)
    if left is None:
        state, at, kept, reason, details = _check(field_state.fill(record, dict.fromkeys(gaps, "")), side, claim, **kw)
        if state == "undecided":
            return state, at, kept, reason, (), details
        if not gaps or state == "admitted" or _silent(kept, reason, plan):
            return state, at, kept, reason, details, ()
        # Refused as it stands. Only because of the gap, or anyway?
        left = "undecided", "open_question", tuple(s.label for s in states if s.field in gaps), ("transfer_criticality",)
    # No recovery is needed for a row that is refused whatever its unresolved fields turn out to be.
    names = {s.field for s in states if s.state != "known"}
    refusals = []
    for intervention in ("exact", "class") if "intervention" in names else ("",):
        best = {n: v for n, v in _BEST.items() if n in names} | ({"intervention": intervention} if intervention else {})
        filled = field_state.fill(record, best)
        state, _, _, reason, details = _check(filled, side, claim, **kw)
        if state == "refused" and not _silent(filled, reason, plan):
            refusals.append((reason, details))
        else:
            outcome, reason, details, questions = left
            return outcome, side, record, reason, details, questions
    return "refused", side, record, *refusals[0], ()


def _gaps(states: tuple[field_state.FieldState, ...]) -> tuple[str, ...]:
    return tuple(s.field for s in states if s.state == "no_information")


def _check_copy(states: tuple[field_state.FieldState, ...], critical: dict | None = None,
                ) -> tuple[str, str, tuple[str, ...], tuple[str, ...]] | None:
    """A D6 copy against the outcome. None = it may enter the selection, still as indirect."""
    known = {s.field: s.value for s in states if s.state == "known"}
    if known.get("outcome", "same") != "same":
        return "refused", "other_outcome", ("same_outcome",), ()
    failed = tuple(n for n in field_state.FIELDS if (n in field_state.CONTEXT and known.get(n) == "no") or (
        n == "intervention" and known.get(n, "exact") not in ("exact", "class", "same_class")))
    if failed:
        return "refused", "transfer_not_verified", failed, ()
    # As for a class transfer: an indirect row needs species and control, whatever the mark says.
    if (left := field_state.verdict(states, critical)) or not {"species", "comparator"} & set(_gaps(states)):
        return left
    return "undecided", "open_question", tuple(s.label for s in states if s.state != "known"), ("transfer_criticality",)


def _silent(record: EvidenceRecord, reason: str, plan: dict) -> bool:
    """A planned but uninformative target, as defined in P1b."""
    return (reason == "no_vote" and participants.reference(record) in plan
            and record.relation_to_claim != "irrelevant" and record.outcome_match != "other"
            and record.qualifiers_match.get("intervention_match") not in {"no", "different", "none", "other"})


def _select(candidates: dict[str, _Candidate], related: Callable[[str, str], str],
            waiting: dict[str, tuple[_Status, int]] | None = None) -> dict[str, _Status]:
    """Agreed displacement only. Design is not read, and only a standing unit displaces another one."""
    waiting = waiting or {}        # rows of this claim that cannot be checked yet, with their priority
    status = {u: _Status("refused", "extraction_conflict") for u, c in candidates.items() if c.conflict}
    rest = candidates.keys() - status.keys()
    for priority in sorted({candidates[u].priority for u in rest}):
        peers, asks = [], {}
        for u in sorted(k for k in rest if candidates[k].priority == priority):
            drops, asked = defaultdict(set), defaultdict(set)
            origins = {r.routed_from for r, _ in candidates[u].entries}
            if None not in origins:        # known here only through D6
                for origin in origins:
                    if origin.outcome == "refused":
                        for v in origin.by or (u,):
                            asked["d6_dropped_origin"].add(v)
                    if origin.outcome == "undecided":
                        for q in origin.questions:
                            asked[q].update(origin.by)
            elif candidates[u].routed and candidates[u].entries[-1][0].side == "no_stance":
                asked["silent_and_routed"].add(u)
            if question := candidates[u].precision_question:
                asked[question].add(u)
            for v, (known, at) in waiting.items():
                state = related(u, v)
                if known.outcome == "reference":
                    if state == "overlap" and at < priority:
                        asked["reference_target"].add(v)
                elif state != "disjoint" and at <= priority:
                    for q in known.questions or ("pending_recovery",):
                        asked[q].add(v)
            for v, known in status.items():
                state = related(u, v)
                if state == "disjoint" or candidates[v].priority > priority:
                    continue
                if known.reason == "extraction_conflict":
                    asked["conflicting_target"].add(v)
                elif known.outcome == "undecided":
                    for q in known.questions:
                        asked[q].add(v)
                elif known.outcome == "silent":
                    if state == "overlap":
                        drops["lower_priority"].add(v)
                    else:
                        asked["silent_unclear"].add(v)
                elif known.outcome == "vote":
                    if state == "overlap":
                        drops["confirmed_overlap"].add(v)
                    elif "no_stance" in (candidates[u].side, candidates[v].side):
                        asked["silent_unclear"].add(v)
                    elif candidates[u].side == candidates[v].side:
                        drops["unclear_overlap"].add(v)
                    else:
                        asked["opposite_unclear"].add(v)
            reason = next((r for r in ("confirmed_overlap", "lower_priority", "unclear_overlap") if r in drops), None)
            if reason:
                asks[u] = _Status("refused", reason, tuple(sorted(drops[reason])))
            else:
                peers.append((u, asked))
        for (u, asked_u), (v, asked_v) in combinations(peers, 2):
            state, sides = related(u, v), {candidates[u].side, candidates[v].side}
            if state == "disjoint":
                continue
            names = (("overlap_choice",) if state == "overlap" else ("silent_unclear",) if "no_stance" in sides
                     else ("opposite_unclear",) if len(sides) > 1 else ("presumed_disjoint", "overlap_choice"))
            for name in names:
                asked_u[name].add(v)
                asked_v[name].add(u)
        for u, asked in peers:
            by = tuple(sorted(set().union(*asked.values()))) if asked else ()
            silent = candidates[u].side == "no_stance"
            asks[u] = (_Status("undecided", "open_question", by, tuple(sorted(asked))) if asked
                       else _Status("silent", "target_without_vote") if silent
                       # The row counts, how much an imprecise estimate is weakened is open for both signs.
                       else _Status("vote", questions=("precision_weakening",) if "insufficient" in candidates[u].marks else ()))
        status.update(asks)
    return status


def _d6_readings(rows: list[_Reading]) -> list[_Reading]:
    """Snapshot the admitted background rows before routing copies."""
    return [r for r in rows if r.side == "evidence"]


def assemble(card: HypothesisCard, claims: Iterable[ClaimVerification],
             alternatives: dict[str, ClaimVerification] | None = None, participant_plan: dict | None = None,
             statements: Iterable[Statement] = (), precision: dict | None = None,
             readings: dict | None = None, criticality: dict | None = None) -> Assembly:
    """Decide on every row without computing anything about the hypothesis. Inputs are not modified.

    `precision` holds external marks by record reference, see `Precision`. `readings` holds what is
    known about the match fields, by claim and record reference, see `field_state.Reading`.
    `criticality` says which fields a claim needs, see `field_state.Criticality`.
    """
    claims, alternatives = list(claims), dict(sorted((alternatives or {}).items()))
    if len({cv.id for cv in claims}) != len(claims):
        raise ValueError("Combine repeated verification IDs before assembly")
    plan = participants.Plan.validate_python(participant_plan or {})
    marks = Marks.validate_python(precision or {})
    read = field_state.Readings.validate_python(readings or {})
    needs = field_state.Critical.validate_python(criticality or {})
    by_id = {c.id: c for c in card.claims}
    proposed = {a.id: a for a in card.proposed_alternatives}

    # 1. Identity: all rows, before anything is refused.
    seen = view(claims, alternatives, participant_plan, statements)
    unit_of = {path: u.key for u in seen.topology.index.units for path in u.parents}
    pairs = {frozenset((r.a, r.b)): r.state for r in seen.topology.relations}

    # A mark describes the estimate, so it holds for all its reports.
    marked = defaultdict(set)
    for p in seen.places:
        if p.reference in marks:
            marked[unit_of[p.path]].add(marks[p.reference].state)

    def related(a, b):
        return pairs[frozenset((a, b))]

    def target(cv, alternative):
        if not alternative:
            return by_id.get(cv.id) or cv.claim
        alt = proposed.get(cv.id)
        return cv.claim if alt is None else Claim(id=alt.id, subject=alt.subject, relation=alt.relation,
                                                  object=alt.object, qualifiers=alt.qualifiers)

    places = [(f"claims[{i}]", cv, target(cv, False), False) for i, cv in enumerate(claims)]
    places += [(f"alternatives[{name}]", cv, target(cv, True), True) for name, cv in alternatives.items()]
    background = {place for place, _, cl, alt in places if cl and not alt and rules_v4._is_pure_background(cl)}

    # 2. Applicability, every row against its own target.
    decisions, admitted, checked = [], defaultdict(list), []
    fields, waiting, used = [], defaultdict(dict), set()

    def states_of(path, cv, record, ref):
        used.add((cv.id, ref))
        found = field_state.resolve(record, read.get(cv.id, {}).get(ref))
        fields.append(Fields(path, cv.id, found))
        return found

    def wait(place, unit, record, status):
        """A row that cannot be checked yet still stands before the ones it may displace."""
        info = plan.get(participants.reference(record))
        rank = info.priority if info else 0
        order = ("technical", "undecided", "reference")
        old = waiting[place].get(unit)
        if old is None or (order.index(status.outcome), rank) < (order.index(old[0].outcome), old[1]):
            waiting[place][unit] = (status, rank)

    for place, cv, claim, alt in places:
        for side in SIDES:
            for i, record in enumerate(getattr(cv, side)):
                path = f"{place}.{side}[{i}]"
                states = states_of(path, cv, record, participants.reference(record))
                result = (_check_fields(record, side, claim, states, plan, needs.get(cv.id), alternative=alt) if claim
                          else ("refused", side, record, "no_target_claim", (), ()))
                checked.append((place, cv, claim, alt, path, side, record, states, result))
    # The stage filter needs the papers admitted on the links above the outcome, hence a second reading.
    upstream = {res[2].record_id for place, _, cl, alt, _, _, _, _, res in checked
                if cl and not alt and place not in background and cl.role != "outcome" and cl.link != "outcome"
                and (res[0] == "admitted" or res[3] == "stage_filter")}
    for place, cv, claim, alt, path, side, record, states, result in checked:
        if claim and not alt:
            result = _check_fields(record, side, claim, states, plan, needs.get(cv.id), upstream=upstream)
        state, at, kept, reason, details, questions = result
        if state == "admitted":
            admitted[place].append(_Reading(path, at, kept, gaps=_gaps(states)))
        elif state == "refused" and _silent(kept, reason, plan):
            admitted[place].append(_Reading(path, "no_stance", kept.model_copy(deep=True), gaps=_gaps(states)))
        else:
            decisions.append(Decision(path, cv.id, unit_of[path], "applicability", state, reason,
                                      details=details, questions=questions))
            if reason in ("needs_recovery", "open_question", "no_information"):
                wait(place, unit_of[path], record, _Status(state, reason, questions=questions))

    votes = []

    def choose(place, cv):
        groups = defaultdict(list)
        for r in admitted[place]:
            ref = participants.reference(r.record)
            info = plan.get(ref) or participants.Assignment(source_ref=ref or "unattributed",
                                                            observation="unmapped:" + unit_of[r.path.split(" -> ")[0]])
            groups[unit_of[r.path.split(" -> ")[0]]].append((r, participants.Entry(r.record, r.side, info, None)))
        for rows in groups.values():
            rows.sort(key=lambda x: (x[0].side == "no_stance", x[0].routed_from is not None, bool(x[0].gaps), x[1].order, x[0].path))
        candidates = {u: _Candidate(rows, frozenset(marked[u])) for u, rows in groups.items()}
        status = _select(candidates, related, {u: w for u, w in waiting[place].items() if u not in candidates})
        for u, c in candidates.items():
            for n, (r, _) in enumerate(c.entries):
                s = status[u] if not n or status[u].reason == "extraction_conflict" else _Status("repeat", "one_observation")
                decisions.append(Decision(r.path, cv.id, u, "selection", s.outcome, s.reason, r.side,
                                          by=s.by, questions=s.questions))
                if s.outcome == "vote":
                    votes.append(Vote(r.path, place, r.side, u, r.record, c.barred, r.gaps))
        return status

    # 3. Background first, its result is needed for the copies.
    chosen = {place: choose(place, cv) for place, cv, _, _ in places if place in background}

    # 4. D6 for admitted background rows, one at a time through the existing router.
    outcomes = {cv.id: place for place, cv, cl, alt in places if cl and not alt and place not in background
                and cv.id in by_id and (cl.role == "outcome" or cl.link == "outcome")}
    routes = []
    for place, cv, _, _ in places:
        if place not in background:
            continue
        for r in _d6_readings(admitted[place]):
            checks = applicability.Checks()
            empty = [ClaimVerification(id=cid) for cid in outcomes]
            rules_v4._route_background_null_trials_to_outcome(
                card, [ClaimVerification(id=cv.id, evidence=[r.record]), *empty], result_refs=True, checks=checks)
            routes += [Route(r.path, e["claim_id"], e["reason"]) for e in checks.trace]
            for out in empty:
                for copied in out.counterevidence:
                    copied = copied.model_copy(deep=True)
                    copied._gate_eligible = False
                    routes.append(Route(r.path, out.id, "routed"))
                    path, unit, goal = f"{r.path} -> {out.id}", unit_of[r.path], outcomes[out.id]
                    ref = participants.reference(copied)
                    own = any(unit_of[x.path] == unit for x in admitted[goal] if x.routed_from is None)
                    # Fields of the row were read against the background, so they say nothing here.
                    states = states_of(path, out, None, ref)
                    if not own and (refusal := _check_copy(states, needs.get(out.id))):
                        state, reason, details, questions = refusal
                        decisions.append(Decision(path, out.id, unit, "applicability", state, reason,
                                                  details=details, questions=questions))
                        if state != "refused":
                            wait(goal, unit, copied, _Status(state, reason, questions=questions))
                        continue
                    admitted[goal].append(_Reading(path, "counterevidence", copied, chosen[place][unit], _gaps(states)))

    # 5. Everything else, copies included.
    for place, cv, _, _ in places:
        if place not in background:
            choose(place, cv)
    return Assembly(seen, tuple(sorted(decisions, key=lambda d: d.path)), tuple(sorted(routes, key=lambda r: (r.path, r.claim_id))),
                    tuple(sorted(votes, key=lambda v: v.path)),
                    tuple(sorted(marks.keys() - {p.reference for p in seen.places})),
                    tuple(sorted(fields, key=lambda f: f.path)),
                    tuple(sorted({(c, r) for c, rows in read.items() for r in rows} - used)),
                    tuple(sorted(needs.keys() - {cv.id for _, cv, _, _ in places})), field_state.overruled(needs),
                    frozenset(u for u, states in marked.items() if "insufficient" in states),
                    tuple(claims), tuple(alternatives.items()))
