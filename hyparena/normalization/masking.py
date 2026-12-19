"""Diagnostic masking roles. No inference from generic blinding or role count."""
from datetime import date
import re
import unicodedata

from . import statements, structured

VERSION = "masking-roles-1"
PATH = "/protocolSection/designModule/designInfo/maskingInfo"
ASSESSOR = "OUTCOMES_ASSESSOR"
COUNTS = {"NONE": 0, "SINGLE": 1, "DOUBLE": 2, "TRIPLE": 3, "QUADRUPLE": 4}
ROLES = frozenset({"PARTICIPANT", "CARE_PROVIDER", "INVESTIGATOR", "OUTCOMES_ASSESSOR"})
_NEGATIVE = {
    "en": r"(?:the )?(?:outcome )?(?:assessors|evaluators) (?:were|are) not (?:masked|blinded)",
    "ru": r"оценщики исходов не были ослеплены",
    "de": r"(?:die )?(?:endpunktprüfer|ergebnisbewerter) (?:waren|sind) nicht (?:verblindet|maskiert)",
    "es": r"(?:los )?evaluadores de resultados no fueron (?:cegados|enmascarados)",
}


def statement(raw):
    """One bounded sentence. The caller verifies location and study assignment."""
    trace = dict(version=VERSION, raw=raw, scoring_eligible=False)
    if raw is None or raw == "":
        return dict(trace, status="missing")
    if not isinstance(raw, str) or not raw.endswith(".") or raw.endswith(".."):
        return dict(trace, status="incomplete")
    parsed = statements.read("masked_role", raw)
    if parsed.status == "resolved":
        role = {"assessors": ASSESSOR, "participants": "PARTICIPANT"}[parsed.value]
        return dict(trace, status="affirmed", role=role, rule=parsed.rule)
    text = unicodedata.normalize("NFC", raw[:-1]).lower()
    for lang, pattern in _NEGATIVE.items():
        if re.fullmatch(pattern, text):
            return dict(trace, status="negated", role=ASSESSOR, rule="mask.not." + lang)
    return dict(trace, status="unparsed")


def roles(mask):
    """Only complete, unambiguous CT.gov role sets. None is distinct from []."""
    if not isinstance(mask, dict):
        return "invalid_masking", None
    kind = mask.get("masking")
    if not isinstance(kind, str) or kind not in COUNTS:
        return "unknown_masking", None
    who = mask.get("whoMasked", [])
    if not isinstance(who, list) or any(not isinstance(v, str) or v not in ROLES for v in who):
        return "invalid_role", None
    if len(set(who)) != len(who):
        return "duplicate_role", None
    if len(who) != COUNTS[kind]:
        return "role_count_mismatch", None
    return "resolved", sorted(who)


def registry(source, *, cutoff, expected_sha256):
    """Validate a pinned plan only. Never transfer planned roles to the result."""
    digest = structured.digest(source.raw)
    trace = dict(version=VERSION, source=source.metadata(), sha256=digest,
                 scoring_eligible=False, roles=None)
    if source.field != "masking_roles" or source.path != PATH:
        return dict(trace, status="wrong_path")
    if source.origin not in {"source_field", "reviewed_field"} or not digest or digest != expected_sha256:
        return dict(trace, status="unverified")
    if type(cutoff) is not date or not source.active(cutoff):
        return dict(trace, status="outside_snapshot")
    error, mask = structured._protocol(source, cutoff, masking_info=True)
    if error:
        return dict(trace, status=error)
    status, values = roles(mask)
    return dict(trace, status=status, roles=values)
