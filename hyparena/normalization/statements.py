"""Small closed grammars for explicitly scoped, single-field observations."""
from dataclasses import dataclass
import hashlib
import re
import unicodedata

from . import endpoints, facts

VERSION = "scoped-statements-2"
SAFETY = "planned.safety_monitoring"
ATTRIBUTION = "paired_measurements.source"
FIELDS = facts.FIELDS | {SAFETY, ATTRIBUTION} | endpoints.FIELDS

# Only the grammatical negator of this predicate sets the polarity.
# A missing, hypothetical or merely mentioned measure never matches.
_PLANS = {
    "en": r"(?P<neg>no )?safety (?:monitoring|surveillance) is planned",
    "ru": r"(?P<neg>не )?запланирован (?:мониторинг|контроль) безопасности",
    "de": r"die sicherheits(?:überwachung|kontrolle) ist (?P<neg>nicht )?(?:geplant|vorgesehen)",
    "es": r"(?P<neg>no )?se prevé (?:vigilancia|supervisión) de la seguridad",
}

# The author and tense must be local to the same complete predicate.
_SOURCES = {
    "en": (r"this (?:trial|study)", r"(?:prior|previous) (?:trials|studies)",
           r"used paired (?:measurements|observations)"),
    "ru": (r"в (?:этом исследовании|текущей работе|данном исследовании)",
           r"в (?:прежних|предыдущих) исследованиях",
           r"(?:применяли|использовали) парные (?:измерения|наблюдения)"),
    "de": (r"(?:diese|die aktuelle) studie", r"(?:frühere|vorherige) studien",
           r"(?:nutzte|verwendete){suffix} gepaarte (?:messungen|beobachtungen)"),
    "es": (r"este (?:ensayo|estudio)", r"(?:ensayos|estudios) previos",
           r"{verb} (?:mediciones pareadas|observaciones pareadas)"),
}


@dataclass(frozen=True)
class Statement(facts.Fact):
    polarity: str | None = None
    modality: str | None = None

    def verify(self, source):
        return self == read(self.field, source)


_FUTURE = {
    "en": r"we will (?P<neg>not )?monitor safety",
    "ru": r"безопасность (?P<neg>не )?будут контролировать",
    "es": r"(?P<neg>no )?se vigilará la seguridad",
}

_CURRENT = {
    "en": r"we used paired (?:measurements|observations) in this (?:trial|study)",
    "ru": r"в (?:данной работе|этом исследовании) (?:наблюдения|измерения) проводили попарно",
    "de": r"wir (?:verwendeten|nutzten) in dieser studie gepaarte (?:messungen|beobachtungen)",
    "es": r"en este (?:ensayo|estudio) (?:realizamos|usamos) (?:mediciones pareadas|observaciones pareadas)",
}


def read(field, raw):
    if field in facts.FIELDS:
        return facts.parse(field, raw)
    if field not in FIELDS:
        raise ValueError(f"unsupported field: {field}")
    if raw is not None and not isinstance(raw, str):
        raise TypeError("expected text or None")
    start, end = 0, len(raw or "")
    steps = []

    def result(status, rule, value=None, polarity=None, modality=None):
        digest = hashlib.sha256(raw.encode()).hexdigest() if raw is not None else None
        return Statement(field, status, value, rule, raw, start, end, digest, tuple(steps),
                         VERSION, polarity, modality)

    if not raw or not raw.strip(" \u00a0"):
        return result("missing", "empty")
    if any(unicodedata.category(c).startswith("C") for c in raw):
        return result("invalid", "control_or_unassigned")
    start = len(raw) - len(raw.lstrip(" \u00a0"))
    end = len(raw.rstrip(" \u00a0"))
    text = re.sub("[ \u00a0]+", " ", raw[start:end])
    if text != raw:
        steps.append("boundary_and_horizontal_spaces")
    normalized = unicodedata.normalize("NFC", text).lower()
    if normalized != text:
        steps.append("NFC_lower_label")
    text = normalized.removesuffix(".")
    if field in endpoints.FIELDS:
        projection = endpoints.match(field, text)
        if projection:
            value, rule = projection
            return result("resolved", rule, value, "affirmed", "reported" if field == endpoints.DIRECTION else None)
    elif field == SAFETY:
        for language, grammar in _FUTURE.items():
            m = re.fullmatch(grammar, text)
            if m:
                negative = bool(m["neg"])
                return result("resolved", "safety_future." + language,
                              "absent" if negative else "present",
                              "negated" if negative else "affirmed", "planned")
        for language, grammar in _PLANS.items():
            m = re.fullmatch(grammar, text)
            if m:
                negative = bool(m["neg"])
                return result("resolved", "safety_plan." + language,
                              "absent" if negative else "present",
                              "negated" if negative else "affirmed", "planned")
    elif field == ATTRIBUTION:
        for language, grammar in _CURRENT.items():
            if re.fullmatch(grammar, text):
                return result("resolved", "paired_current." + language, "current", "affirmed", "reported")
        for language, (current, previous, predicate) in _SOURCES.items():
            for source, subject in (("current", current), ("previous", previous)):
                verb = r"(?:usó|empleó)" if source == "current" else r"(?:usaron|emplearon)"
                action = predicate.format(verb=verb, suffix="" if source == "current" else "n")
                if re.fullmatch(subject + " " + action, text):
                    return result("resolved", "paired_source." + language, source,
                                  "affirmed", "reported")
    return result("unparsed", "outside_statement_grammar")
