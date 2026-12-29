"""Diagnostic F2 arithmetic only. No default margin, inference from N, vote or gate.

The caller supplies a closed interval and a target in the same units for the
same estimand, with design, interval type and level already checked. Orientation
refers only to the order of the reported groups relative to the claim.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Literal

Number = int | float | str | Decimal


@dataclass(frozen=True)
class IntervalDecision:
    sign: Literal[-1, 0, 1]
    reason: str


def _exact(value: Number) -> Fraction:
    # Preserve decimal boundaries under reciprocation, including non-terminating inverses.
    x = Decimal(str(value))
    if not x.is_finite():
        raise ValueError("Non-finite interval input")
    return Fraction(x)


def assess_interval(
    lower: Number | None,
    upper: Number | None,
    *,
    operator: str,
    target: Number | None,
    scale: str,
    orientation: str,
    rounding_ambiguous: bool = False,
) -> IntervalDecision:
    """Compare the whole interval to the stated target, never a point estimate.

    abs_lt means |difference| < target. A ratio is supplied on its original
    positive scale. Ordering there is identical to log ordering without
    round-off at equality. A reversed contrast never changes the claim itself.
    """
    if scale not in ("difference", "ratio"):
        return IntervalDecision(0, "unknown_scale")
    if orientation not in ("forward", "reverse"):
        return IntervalDecision(0, "unknown_orientation")
    if operator not in (">=", ">", "<=", "<", "abs_lt") or (scale == "ratio" and operator == "abs_lt"):
        return IntervalDecision(0, "unsupported_operator")
    if target is None:
        return IntervalDecision(0, "missing_target")
    if lower is None or upper is None:
        return IntervalDecision(0, "missing_interval")
    if rounding_ambiguous:
        return IntervalDecision(0, "ambiguous_rounding")
    try:
        lo, hi, t = map(_exact, (lower, upper, target))
    except (InvalidOperation, ValueError):
        return IntervalDecision(0, "invalid_number")
    if lo > hi:
        return IntervalDecision(0, "unordered_interval")
    if scale == "ratio" and (lo <= 0 or t <= 0):
        return IntervalDecision(0, "nonpositive_ratio")
    if orientation == "reverse":
        lo, hi = (-hi, -lo) if scale == "difference" else (1 / hi, 1 / lo)

    if operator == "abs_lt":
        if t <= 0:
            return IntervalDecision(0, "invalid_margin")
        supports, excludes = -t < lo and hi < t, lo >= t or hi <= -t
    else:
        # Mirroring the inequality changes the target too, unlike reversing groups.
        neutral = 1 if scale == "ratio" else 0
        if operator in ("<", "<="):
            lo, hi, t, neutral = -hi, -lo, -t, -neutral
        if operator in (">=", "<="):
            supports, excludes = lo >= t, hi < t
        else:
            supports, excludes = lo > t, hi <= t
        if not supports and not excludes and lo > neutral:
            return IntervalDecision(0, "direction_only")
    if supports:
        return IntervalDecision(1, "supports")
    if excludes:
        return IntervalDecision(-1, "excludes")
    return IntervalDecision(0, "inconclusive")
