"""Read-only v6.2 audit of one finding against a supplied source snapshot.

A local phrase is not proof of the comparator, endpoint, design or orientation.
Do not pass these lexical candidates straight to the scorer. Offsets refer to
the original text in Unicode code points, with an exclusive end.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re

from hyparena.card.models import EvidenceRecord
from hyparena.normalization.evidence import Span, Window, digest


@dataclass(frozen=True)
class ReportedInterval:
    kind: str
    statistic: str
    estimate: str
    lower: str
    upper: str
    estimate_span: Span
    lower_span: Span
    upper_span: Span


@dataclass(frozen=True)
class Audit:
    source_sha256: str | None
    quote_status: str
    quote_span: Span | None
    contrast_status: str
    contrast_span: Span | None
    comparison: str
    comparison_quote_status: str
    comparison_quote_span: Span | None
    ci_status: str
    interval: ReportedInterval | None = None
    n_only: bool = False


_MARKER = re.compile(r"\b(?:CIs?|confidence\s+intervals?)\b", re.I)
_LEVEL = re.compile(r"(?<![\w.,+−-])95\s*%\s*$")
_NUMBER = r"[+−-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_POINT = re.compile(
    r"\b(?P<label>mean difference|standardized mean difference|MD|SMD|HR|OR|RR|"
    r"hazard ratio|odds ratio|risk ratio|relative risk)\s*(?:(?:=|:|\bof\b)\s*)?"
    rf"(?P<estimate>{_NUMBER})\s*(?P<delimiter>[,;(\[])\s*$", re.I,
)
_BOUNDS = re.compile(
    rf"\s*(?::\s*)?(?:(?P<opening>[\[(])\s*)?(?P<lower>{_NUMBER})"
    rf"(?P<sep>\s+to\s+|\s*[,;–]\s*)(?P<upper>{_NUMBER})"
    r"(?![\w%/±+−–-]|[.,][0-9])", re.I,
)
_RATIOS = {"hr": "HR", "hazard ratio": "HR", "or": "OR", "odds ratio": "OR",
           "rr": "RR", "risk ratio": "RR", "relative risk": "RR"}
_TRANSFORM = re.compile(r"\b(?:log(?:10|2)?|ln|logarithm(?: of)?)\s*[-(]?\s*$", re.I)
_MORE = re.compile(r"(?:(?:[,;–-]|to\b|or\b|and\b)\s*)?[+−-]?(?:[0-9]|\.[0-9])", re.I)
_CLOSING = {"[": "]", "(": ")"}


def _span(location: dict) -> Span | None:
    if "start" not in location:
        return None
    return location["start"], location["end"]


def _number(text: str) -> str:
    return text.replace("−", "-")


def _consistent(numbers: dict[str, str], result: ReportedInterval) -> bool:
    expected = {"ci_low": result.lower, "ci_high": result.upper, result.kind: result.estimate}
    for name in ("ci_low", "ci_high", "smd", "difference", "ratio"):
        if name not in numbers:
            continue
        raw = numbers[name].strip()
        if name not in expected or not re.fullmatch(_NUMBER, raw):
            return False
        if Decimal(_number(raw)) != Decimal(expected[name]):
            return False
    return True


def _extract(quote: str, offset: int, numbers: dict[str, str]) -> tuple[str, ReportedInterval | None]:
    markers = list(_MARKER.finditer(quote))
    if not markers:
        return "no_ci", None
    if len(markers) > 1 or markers[0][0].lower().endswith("s"):
        return "ambiguous_ci", None
    marker = markers[0]
    level = _LEVEL.search(quote, 0, marker.start())
    if not level:
        return "level_unverified", None
    pair = _BOUNDS.match(quote, marker.end())
    if not pair:
        return "malformed_ci", None
    lo, hi = pair["lower"], pair["upper"]
    # A compact comma can also be a decimal separator or digit grouping.
    if pair["sep"] == "," and not ("." in lo and "." in hi):
        return "malformed_ci", None
    tail = quote[pair.end():].lstrip()
    if closing := _CLOSING.get(pair["opening"]):
        if not tail.startswith(closing):
            return "malformed_ci", None
        tail = tail[1:].lstrip()
    elif _MORE.match(tail):
        return "malformed_ci", None
    if Decimal(_number(lo)) > Decimal(_number(hi)):
        return "reversed_bounds", None
    point = _POINT.search(quote, 0, level.start())
    if (not point or (point["label"].lower() == "or" and point["label"] != "OR")
            or _TRANSFORM.search(quote, 0, point.start())):
        return "bounds_only", None
    if (closing := _CLOSING.get(point["delimiter"])) and not tail.startswith(closing):
        return "malformed_ci", None
    label = point["label"].lower()
    if label in _RATIOS:
        kind = "ratio"
        ratio_kind = numbers.get("ratio_kind", "").strip().lower()
        if ratio_kind and _RATIOS.get(ratio_kind) != _RATIOS[label]:
            return "field_conflict", None
    else:
        kind = "smd" if label in {"smd", "standardized mean difference"} else "difference"
        if numbers.get("ratio_kind"):
            return "field_conflict", None

    def span(match: re.Match, name: str) -> Span:
        return offset + match.start(name), offset + match.end(name)

    statistic = _RATIOS.get(label, "SMD" if kind == "smd" else "MD")
    result = ReportedInterval(
        kind, statistic, _number(point["estimate"]), _number(lo), _number(hi),
        span(point, "estimate"), span(pair, "lower"), span(pair, "upper"),
    )
    if kind == "ratio" and min(Decimal(result.lower), Decimal(result.estimate)) <= 0:
        return "nonpositive_ratio", None
    if not Decimal(result.lower) <= Decimal(result.estimate) <= Decimal(result.upper):
        return "estimate_outside", None
    if not _consistent(numbers, result):
        return "field_conflict", None
    return "explicit_pair", result


def audit(record: EvidenceRecord, source: str | None, *, expected_sha256: str | None = None) -> Audit:
    """Check one saved record against its abstract. Never import an interval from another quote."""
    sha = digest(source) if source else None

    def unverified(reason: str) -> Audit:
        return Audit(sha, reason, None, "unverified_quote", None, record.comparison,
                     "unverified_quote", None, "unverified_quote")

    if not source:
        return unverified("source_missing")
    if expected_sha256 is not None and sha != expected_sha256:
        return unverified("snapshot_mismatch")
    section = (0, len(source))
    location = Window(section, section).locate(source, record.quote)
    if location["status"] != "local":
        return unverified(location["status"])
    quote_span = (location["start"], location["end"])
    window = Window(section, quote_span)
    contrast = window.locate(source, record.actual_contrast)
    # v23 stores a description in actual_contrast. Audit the separate verbatim
    # field independently, without using it to fill or reinterpret that description.
    fragment = record.weight_quotes.get("comparison")
    if fragment and fragment.location != "abstract":
        support = {"status": "other_location"}
    else:
        support = window.locate(source, fragment.text if fragment else None)
    state, interval = "not_finding", None
    if record.quote_role == "finding":
        state, interval = _extract(record.quote, quote_span[0], record.effect_numbers)
        if state == "no_ci" and _MARKER.search(source):
            state = "elsewhere"
    n_only = (state in {"no_ci", "elsewhere"} and record.effect == "no_effect"
              and (record.n_total or 0) > 0 and not {"ci_low", "ci_high"}.intersection(record.effect_numbers)
              and not _MARKER.search(record.effect_reported))
    return Audit(sha, "local", quote_span, contrast["status"], _span(contrast),
                 record.comparison, support["status"], _span(support), state, interval, n_only)
