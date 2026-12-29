"""F5 diagnostics for v6.2a. A search event and a scored group have different units."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from hyparena.card.models import Claim, ClaimVerification, HypothesisCard
from hyparena.scoring import applicability, rules_v3 as r3, rules_v32 as r32, rules_v4


class SearchEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    state: Literal["not_run", "failed", "empty", "with_records", "unknown"]
    n_found: int | None = Field(default=None, ge=0)
    partial_errors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent_count(self):
        if self.state in {"not_run", "empty"} and self.n_found:
            raise ValueError("An empty or unstarted search cannot have hits")
        if self.state == "with_records" and self.n_found == 0:
            raise ValueError("A search with records cannot have zero hits")
        return self


SearchLog = TypeAdapter(dict[str, SearchEvent])
_OLD_STATES = {"searched_with_records": "with_records", "searched_empty": "empty"}


def _balance(f: float, a: float, applicable: int) -> str:
    if f == a:
        if f > 0:
            return "balanced_conflict"
        return "no_vote" if applicable else "no_applicable_evidence"
    return "for" if f > a else "against"


def _votes(claim: Claim, cv: ClaimVerification, background: bool, excluded: Counter) -> dict:
    """Use exactly the scorer's grouping and unrounded arithmetic on each side."""
    sides = []
    groups = set()
    n_voting = 0
    for against, records in ((False, cv.evidence), (True, cv.counterevidence)):
        eligible = [r for r in records if not background or r._gate_eligible]
        excluded["background_ineligible"] += len(records) - len(eligible)
        weights = r32.group_weights(eligible, claim, against, v34=True)
        for group, values in weights.items():
            n = sum(value > 0 for value in values)
            excluded["zero_weight"] += len(values) - n
            if n:
                groups.add(group)
                n_voting += 1
                excluded["same_group"] += n - 1
        sides.append(r32.fold_weights(weights))
    f, a = sides
    return dict(F=f, A=a, group_ids=sorted(groups), n_voting=n_voting)


def by_claim(card: HypothesisCard, raw: list[ClaimVerification], prepared: list[ClaimVerification],
             checks: applicability.Checks, identity_trace: list[dict], log: dict[str, SearchEvent]) -> dict:
    before = {cv.id: cv for cv in raw}
    after = {cv.id: cv for cv in prepared}
    exclusions = defaultdict(Counter)
    for event in identity_trace:
        if event["path"].startswith("claims[") and event["reason"] == "id_conflict":
            exclusions[event["claim_id"]]["id_conflict"] += 1
    for event in checks.trace:
        reason = event["reason"]
        if event["side"] != "D6" and reason != "gate_unverified" and not reason.startswith("class_transfer_"):
            exclusions[event["claim_id"]][reason] += 1

    report = {}
    links = {c.id for c in r3.chain(card)}
    with r32.method(v36=True):
        for cl in card.claims:
            cid = cl.id
            original = before.get(cid)
            old_state = original.search_state if original else None
            event = log.get(cid) or SearchEvent(state=_OLD_STATES.get(old_state, "unknown"))
            n_input = (len(original.evidence) + len(original.counterevidence) + len(original.no_stance)
                       if original else 0)
            cv = after.get(cid) or ClaimVerification(id=cid)
            n_routed = sum(r._routed_from_background for r in cv.counterevidence)
            n_applicable = checks.admitted.get(cid, 0) + n_routed
            excluded = exclusions[cid]
            excluded["stage_filter"] += checks.stage_filtered.get(cid, 0)
            excluded["review_overlap"] += n_applicable - len(cv.evidence) - len(cv.counterevidence)
            background = rules_v4._is_pure_background(cl)
            if cid not in links and not background:
                excluded["outside_chain"] += len(cv.evidence) + len(cv.counterevidence)
                votes = dict(F=0.0, A=0.0, group_ids=[], n_voting=0)
            else:
                votes = _votes(cl, cv, background, excluded)
            refuted = (r3.strong_refutation(cv, cl, r32.VARIANT_BASE, r32.REFUTATION_MIN_POWER)
                       if cid in links and not background else None)
            report[cid] = dict(
                search_state=event.state, original_search_state=old_state,
                n_found=event.n_found, partial_errors=event.partial_errors,
                n_input=n_input, n_routed=n_routed, n_applicable=n_applicable,
                excluded_by_reason={k: v for k, v in excluded.items() if v},
                rejected_transfer_comparators=dict(checks.transfer_comparators.get(cid, {})),
                balance=_balance(votes["F"], votes["A"], n_applicable),
                strong_refutation=refuted, **votes,
            )
    return report


def _status(item: dict) -> str:
    if item["balance"] == "no_applicable_evidence" and not item["n_input"]:
        state = item["search_state"]
        if state != "with_records":
            return "searched_empty" if state == "empty" else state
    return {"for": "supported", "against": "contradicted"}.get(item["balance"], item["balance"])


def attach(summary: dict, report: dict, background_refuted: bool) -> None:
    """Change only the opt-in display. A role can span multiple differently assessed claims."""
    summary["by_claim"] = report
    for name in ("background_gate", "mechanism", "novel_contribution", "outcome"):
        bucket = summary[name]
        states = {_status(report[cid]) for cid in bucket["claim_ids"]}
        if states:
            bucket["status"] = next(iter(states)) if len(states) == 1 else "mixed"
            bucket["has_contradiction"] = "contradicted" in states
    summary["background_gate"]["gate_ok"] = not background_refuted
    summary["contradicted_flag"] = any(summary[k]["has_contradiction"]
                                       for k in ("background_gate", "novel_contribution", "outcome"))
