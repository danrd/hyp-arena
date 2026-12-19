"""Scoped declarations for P1. Equality here never establishes a study outcome."""
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Literal

from .keys import TAXON_VERSION, declared_species_id

VERSION = "target-scope-1"
HUMAN = "NCBITaxon:9606"


@dataclass(frozen=True)
class Decision:
    state: Literal["confirmed", "contradicted", "unknown"]
    reason: str

    def __bool__(self):
        raise TypeError("Inspect .state explicitly. An unknown declaration is not a negative.")


@dataclass(frozen=True)
class LevelReview:
    """Caller-reviewed target level, never derived from the experiment system."""
    fingerprint: str
    level: Literal["cellular", "organismal"]


def fingerprint(card):
    snapshot = [VERSION, TAXON_VERSION, card.model_dump(mode="json")]
    raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def compare_species(required, observed):
    left, right = declared_species_id(required), declared_species_id(observed)
    if left is None:
        return Decision("unknown", "unresolved_request")
    if right is None:
        return Decision("unknown", "unresolved_observation")
    if left == right:
        return Decision("confirmed", "same_declared_species")
    return Decision("contradicted", "distinct_declared_species")


def human_target(card):
    """Does the declared PICO population identify humans? Outcome fields can veto, never fill."""
    raw = card.pico.population.taxon
    target = declared_species_id(raw)
    if target is None:
        return Decision("unknown", "unresolved_population")
    outcomes = [claim.qualifiers.get("species") for claim in card.claims
                if claim.role == "outcome" or claim.link == "outcome"]
    codes = {declared_species_id(value) for value in outcomes if value is not None}
    if codes - {target, None}:
        return Decision("unknown", "conflicting_outcome_species")
    if None in codes:
        return Decision("unknown", "unresolved_outcome_species")
    return compare_species(HUMAN, raw)


def cellular_target(card, reviews=()):
    """Classify a single target. Mixed, missing and stale reviews cannot establish a level."""
    pin = fingerprint(card)
    levels = set()
    for review in reviews:
        if not isinstance(review, LevelReview) or review.level not in ("cellular", "organismal"):
            return Decision("unknown", "invalid_review")
        if review.fingerprint != pin:
            return Decision("unknown", "stale_review")
        levels.add(review.level)
    if not levels:
        return Decision("unknown", "missing_review")
    if len(levels) != 1:
        return Decision("unknown", "conflicting_levels")
    if "cellular" in levels:
        return Decision("confirmed", "reviewed_cellular")
    return Decision("contradicted", "reviewed_organismal")
