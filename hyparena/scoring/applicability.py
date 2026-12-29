"""Opt-in v6.2a checks on current reader fields, before grouping and gates."""
from collections import Counter
from dataclasses import dataclass, field

from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord
from hyparena.normalization.keys import key
from hyparena.reading import verifier
from hyparena.scoring import rules_v3 as r3

POLICY = "v62a"
VERSION = "v6.2a"
DIRECTIONS = {"increase", "decrease"}


def human_outcome(claim: Claim) -> bool:
    if claim.role != "outcome" and claim.link != "outcome":
        return False
    species = claim.qualifiers.get("species")
    if species:
        return key("taxon", str(species)).value == "NCBITaxon:9606" or r3.species_key(str(species)) == "human"
    return r3.human_claim(claim)


def species_mismatch(record: EvidenceRecord, claim: Claim) -> bool:
    matches = record.qualifiers_match
    return human_outcome(claim) and (
        matches.get("species") == "no" or matches.get("species_match") == "no"
        or r3.species_key(record.species) in {"mouse", "rat"}
    )


def transfer_failures(record: EvidenceRecord, direction: str | None) -> list[str]:
    """F2 first transfer only. A between-group design alone does not identify the comparator."""
    matches = record.qualifiers_match
    checks = {
        "original_related": record.relation_to_claim == "related",
        "intervention_class": matches.get("intervention_match") in {"class", "same_class"},
        "species": "yes" in (matches.get("species"), matches.get("species_match")),
        "comparator": "yes" in (matches.get("comparator"), matches.get("comparator_match")),
        "compatible_context": "no" not in matches.values(),
        "same_outcome": record.outcome_match == "same" and "direct_outcome_mismatch" not in record.flags,
        "between_groups": record.comparison == "between_groups",
        "finding": record.quote_role == "finding" and bool(record.quote.strip()),
        "direction": (direction in DIRECTIONS and record.effect in DIRECTIONS
                      and "direction_mismatch" not in record.flags),
    }
    return [name for name, passed in checks.items() if not passed]


@dataclass
class Checks:
    trace: list[dict] = field(default_factory=list)
    # Per evaluation, never fed back into a new snapshot. Count copies when
    # inserted, even if a subsequent review filter removes them from voting.
    routed: Counter[str] = field(default_factory=Counter)
    rejected_routes: set[tuple[str, int]] = field(default_factory=set)
    dropped_reviews: int = 0
    admitted: dict[str, int] = field(default_factory=dict)
    stage_filtered: dict[str, int] = field(default_factory=dict)
    transfer_comparators: dict[str, Counter] = field(default_factory=dict)

    def log(self, claim: Claim, record: EvidenceRecord, side: str, reason: str, **details) -> None:
        self.trace.append(dict(claim_id=claim.id, record_id=record.record_id, side=side, reason=reason, **details))

    def reject_route(self, origin: tuple[str, int], claim: Claim, record: EvidenceRecord,
                     reason: str, **details) -> None:
        # Distinguish two findings from the same paper, but not a retry of the same row.
        if origin not in self.rejected_routes:
            self.rejected_routes.add(origin)
            self.log(claim, record, "D6", reason, **details)

    def apply(self, cv: ClaimVerification, claim: Claim, direction: str | None) -> ClaimVerification:
        """Filter before any row can displace a review or another finding. Never reverse a direct label."""
        kept = {"evidence": [], "counterevidence": []}
        for side in ("evidence", "counterevidence", "no_stance"):
            for raw in getattr(cv, side):
                if not r3.usable(raw, "v3.1"):
                    self.log(claim, raw, side, "unusable")
                    continue
                if species_mismatch(raw, claim):
                    self.log(claim, raw, side, "species_mismatch")
                    continue
                record = verifier.enforce_relation_to_claim(raw, claim)
                relation = record.relation_to_claim
                if relation == "related":
                    if failures := transfer_failures(raw, direction):
                        # Missing, explicitly different and unspecified controls
                        # all fail the check but have different audit implications.
                        qm = raw.qualifiers_match
                        values = {qm[k] for k in ("comparator", "comparator_match") if k in qm}
                        state = next(iter(values)) if len(values) == 1 else ("conflict" if values else "absent")
                        self.transfer_comparators.setdefault(claim.id, Counter())[state] += 1
                        self.log(claim, record, side, "transfer_not_verified", failed_checks=failures)
                        continue
                    target = "evidence" if record.effect == direction else "counterevidence"
                    if side not in ("no_stance", target):
                        self.log(claim, record, side, "sign_conflict")
                        continue
                    record._gate_eligible = False
                    kept[target].append(record)
                    self.log(claim, record, side, "class_transfer_" + target)
                    continue
                if side == "no_stance" or relation in ("insufficient", "irrelevant"):
                    self.log(claim, record, side, "no_vote")
                    continue
                against = side == "counterevidence"
                direct = "direct_contradiction" if against else "direct_support"
                if relation is not None and relation != direct:
                    self.log(claim, record, side, "side_conflict")
                    continue
                if (direction in DIRECTIONS and record.effect in DIRECTIONS
                        and (record.effect == direction) == against):
                    self.log(claim, record, side, "sign_conflict")
                    continue
                if record.comparison == "unknown":
                    self.log(claim, record, side, "unknown_comparison")
                    continue
                if (relation != direct or record.effect == "unknown" or "direction_mismatch" in record.flags
                        or (record.effect in DIRECTIONS and direction is None)
                        or (not against and direction in DIRECTIONS and record.effect == "no_effect")):
                    record._gate_eligible = False
                    self.log(claim, record, side, "gate_unverified")
                kept[side].append(record)
        # no_stance has already been processed symmetrically. Do not run legacy positive recovery.
        return cv.model_copy(update=dict(**kept, no_stance=[]))
