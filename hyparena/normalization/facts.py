"""Opt-in parsing of complete, already scoped fields. Never search surrounding prose."""
from dataclasses import asdict, dataclass
import json
from decimal import Decimal
import hashlib
import re
import unicodedata

VERSION = "scoped-fields-1"
FIELDS = frozenset({"organism.sex", "planned.total_n", "comparison.pairing",
                    "condition.diabetes_type", "daily_dose.mg", "mass.mg",
                    "time_from_baseline", "intervention.duration", "intervention.dose"})


@dataclass(frozen=True)
class Fact:
    field: str
    status: str
    value: int | str | dict | None
    rule: str
    raw: str | None
    start: int
    end: int
    sha256: str | None
    transforms: tuple[str, ...]
    version: str = VERSION

    def verify(self, source):
        """Check evidence against the supplied field including the untouched boundaries."""
        expected = parse(self.field, source)
        return json.dumps(asdict(self), sort_keys=True) == json.dumps(asdict(expected), sort_keys=True)


# Full fields only. An explicit total is required even if there is just one number.
_TOTAL = (
    r"@(?: participants?)? total", r"(?:total n|n total) *= *@",
    r"n *= *@ total", r"total sample of @(?: participants?)?",
    r"всего @(?: участников| участника| участник)?", r"общее n *= *@",
    r"общая выборка из @ участников", r"insgesamt @ teilnehmer",
    r"gesamt[- ]n *= *@", r"gesamtstichprobe von @ teilnehmern",
    r"@ participantes? en total", r"muestra total de @ participantes?",
)
_SEX = {
    "male": ("male", "male sex", "мужской", "мужской пол", "männlich",
             "männliches geschlecht", "masculino", "sexo masculino"),
    "female": ("female", "female sex", "женский", "женский пол", "weiblich",
               "weibliches geschlecht", "femenino", "sexo femenino"),
}
_PAIRING = {
    "paired": ("paired observations", "paired measurements", "matched pairs",
               "парные наблюдения", "парные измерения", "gepaarte beobachtungen",
               "gepaarte messungen", "observaciones pareadas", "mediciones pareadas"),
    "independent": ("independent observations", "independent measurements",
                    "независимые наблюдения", "независимые измерения",
                    "unabhängige beobachtungen", "unabhängige messungen",
                    "observaciones independientes", "mediciones independientes"),
}
_DIABETES = (
    r"type[- ]([12]) diabetes(?: mellitus)?",
    r"diabetes(?: mellitus)? type[- ]([12])",
    r"(?:сахарный )?диабет ([12])(?:-го)? типа",
    r"typ[- ]([12])[- ]diabetes", r"diabetes(?: mellitus)? typ[- ]([12])",
    r"diabetes(?: mellitus)? (?:de )?tipo ([12])",
)
_TIME = {
    "day": r"days?|день|дня|дней|tage?|días?",
    "week": r"weeks?|wks?\.?|нед\.|недел(?:я|и|ь)|wo\.|woche[n]?|sem\.|semanas?",
    "calendar_month": r"months?|месяц(?:а|ев)?|monate?|mes(?:es)?",
}
_MASS = r"(0|[1-9][0-9]{0,11})([.,][0-9]{1,9})? *(mg|μg|µg|ug|мг|мкг)"
_DAILY = r"(?: */ *(?:d|day|сут|день|Tag|día)| (?:per day|в сутки|pro Tag|por día))"


# Match a single concentration. SI case is significant. Do not assign units
# to earlier numbers in an enumeration or parse a suffix of a decimal.
_SCALAR = r"(?:[0-9]{1,12}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})"
_MOLAR = re.compile(r"(?<![\w.,+−-])(" + _SCALAR + r")(?:\s*|[-‐‑])(pM|nM|[µμu]M|mM|M)(?!\w|\s*/)")
_NM_POWER = {"M": 9, "pM": -3, "nM": 0, "µM": 3, "μM": 3, "uM": 3, "mM": 6}
_PER_KG = re.compile(r"(" + _SCALAR + r") *mg */ *kg"
                     r"(?: (?:of )?(body weight|BW|bw|diet|food|feed|chow))?"
                     r"( */ *(?:day|d)| per day)?")


def _nanomolar(match):
    # Shift the decimal point without rounding, even under a caller's low precision.
    d = Decimal(match[1]).as_tuple()
    return Decimal((0, d.digits, d.exponent + _NM_POWER[match[2]]))


def molar_mentions(text):
    """Literal mentions for numeric checking only. No assignment to arms or doses."""
    for match in _MOLAR.finditer(text):
        yield match.span(), Decimal(match[1]), _nanomolar(match)


def parse(field: str, raw: str | None) -> Fact:
    if field not in FIELDS:
        raise ValueError(f"unsupported scoped field: {field}")
    if raw is not None and not isinstance(raw, str):
        raise TypeError("expected text or None")
    steps = []
    digest = None if raw is None else hashlib.sha256(raw.encode()).hexdigest()
    start, end = 0, len(raw or "")

    def done(rule, value=None, status="resolved"):
        return Fact(field, status, value, rule, raw, start, end, digest, tuple(steps))

    if not raw or not raw.strip(" \u00a0"):
        return done("empty", status="missing")
    if any(unicodedata.category(c).startswith("C") for c in raw):
        return done("control_or_unassigned", status="invalid")
    start = len(raw) - len(raw.lstrip(" \u00a0"))
    end = len(raw.rstrip(" \u00a0"))
    surface = re.sub("[ \u00a0]+", " ", raw[start:end])
    if surface != raw:
        steps.append("boundary_and_horizontal_spaces")
    if field == "intervention.dose":
        from ..card.canonical import PPM
        m = _MOLAR.fullmatch(surface)
        if m:
            if m[2] != "nM":
                steps.append(m[2] + "_to_nM")
            amount = format(_nanomolar(m), "f")
            if "." in amount:
                amount = amount.rstrip("0").rstrip(".")
            return done("molar", {"amount": amount, "unit": "nM"})
        m = _PER_KG.fullmatch(surface)
        if m:
            if not m[2]:
                return done("unspecified_kg_basis", status="ambiguous")
            basis = "body_weight" if m[2] in {"body weight", "BW", "bw"} else "feed"
            return done("per_kg", {"amount": m[1], "unit": "mg/kg", "basis": basis,
                                   "period": "day" if m[3] else None})
        m = PPM.fullmatch(surface)
        if m:
            return done("ppm", {"amount": m[1], "unit": "ppm", "medium": m[2]})
        return done("outside_field_grammar", status="unparsed")
    if field in {"daily_dose.mg", "mass.mg"}:
        # Preserve SI case and script. Never infer a daily denominator.
        daily = field == "daily_dose.mg"
        m = re.fullmatch(_MASS + (_DAILY if daily else ""), surface)
        if not m:
            return done("unsupported_mass_or_denominator", status="unparsed")
        fraction = m[2] or ""
        if fraction.startswith(",") or len(fraction) == 4:
            return done("requires_numeric_locale", status="ambiguous")
        digits = m[1] + fraction[1:]
        if not int(digits):
            return done("nonpositive_mass", status="invalid")
        places = len(fraction[1:])
        if m[3] not in ("mg", "мг"):
            places += 3
            steps.append("microgram_to_milligram")
        whole, remainder = divmod(int(digits), 10 ** places)
        value = whole if not remainder else f"{whole}.{remainder:0{places}d}".rstrip("0")
        return done("mass.mg_per_day" if daily else "mass.mg", value)

    text = unicodedata.normalize("NFC", surface).lower()
    if text != surface:
        steps.append("NFC_lower_label")
    if field in {"time_from_baseline", "intervention.duration"}:
        for unit, pattern in _TIME.items():
            m = re.fullmatch(r"([1-9][0-9]{0,8}) (?:" + pattern + ")", text)
            if m:
                n = int(m[1])
                if unit == "day" and n % 7 == 0:
                    n, unit = n // 7, "week"
                    steps.append("exact_days_to_weeks")
                return done("time." + unit, {"value": n, "unit": unit})
    elif field == "planned.total_n":
        for pattern in _TOTAL:
            m = re.fullmatch(pattern.replace("@", "([1-9][0-9]{0,8})"), text)
            if m:
                return done("explicit_total", int(m[1]))
    elif field == "condition.diabetes_type":
        if text in {"dm1", "dm2", "сд1", "сд2", "t1d", "t2d"}:
            return done("abbreviation_requires_context", status="ambiguous")
        for pattern in _DIABETES:
            m = re.fullmatch(pattern, text)
            if m:
                return done("explicit_diabetes_type", int(m[1]))
        m = re.fullmatch(r"(?:сахарный )?диабет (первого|второго) типа", text)
        if m:
            return done("ordinal_diabetes_type", 1 if m[1] == "первого" else 2)
    else:
        labels = _SEX if field == "organism.sex" else _PAIRING
        for canonical, forms in labels.items():
            if text in forms:
                return done("exact_field_label", canonical)
    return done("outside_field_grammar", status="unparsed")


def diabetes_query(fact: Fact) -> str | None:
    """R2 diagnostic only. Never fall back to a query stripped of its subtype."""
    if fact.field != "condition.diabetes_type" or not fact.verify(fact.raw):
        raise ValueError("unverified diabetes type")
    if fact.status != "resolved":
        return None
    return f'("type {fact.value} diabetes"[tiab] OR "diabetes mellitus type {fact.value}"[tiab])'


def comparison_precision(card, fact: Fact) -> dict | None:
    """Shadow S5 for a single scoped comparison. Conflicting registry needs review."""
    from hyparena.scoring.v3_extra import _precision_for_pairing

    experiment = card.decisive_experiment
    if fact.field != "comparison.pairing" or not fact.verify(experiment.span):
        raise ValueError("pairing evidence does not match the comparison")
    if fact.status != "resolved" or experiment.registry:
        return None
    return _precision_for_pairing(card, experiment.span, fact.value == "paired")
