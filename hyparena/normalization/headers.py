"""Whole-field comparison for explicit table roles. No numeric conversions."""
from functools import lru_cache
import re
import unicodedata

VERSION = "typed-headers-1"

# UCUM case-sensitive codes. The spellings on the right are display aliases,
# never a grammar for deriving arbitrary prefixes or compound units.
_UNITS = {
    "kg": ("kg", "кг"), "g": ("g", "г"), "mg": ("mg", "мг"),
    "ug": ("ug", "μg", "µg", "мкг"), "ng": ("ng", "нг"),
    "L": ("L", "l", "л"), "mL": ("mL", "ml", "мл"),
    "uL": ("uL", "ul", "µL", "µl", "μL", "μl", "мкл"),
    "%": ("%",),
}
_CONCENTRATIONS = {
    "mg": ("mg",), "ug": ("ug", "μg", "µg"), "ng": ("ng",),
    "mmol": ("mmol",), "umol": ("umol", "µmol", "μmol"),
}
for _code, _symbols in _CONCENTRATIONS.items():
    for _den in ("L", "dL"):
        _UNITS[_code + "/" + _den] = tuple(
            a + "/" + b for a in _symbols for b in (_den, _den.lower()))
_STATISTICS = {
    "mean": ("mean", "среднее", "mittelwert", "media"),
    "median": ("median", "медиана", "mediana"),
}
_VISITS = {
    "day": ("day", "день", "tag", "día"),
    "week": ("week", "неделя", "woche", "semana"),
    "month": ("month", "месяц", "monat", "mes"),
    "visit": ("visit", "визит", "besuch", "visita"),
}


def _index(groups):
    by_label = {label: code for code, labels in groups.items() for label in labels}
    if len(by_label) != sum(map(len, groups.values())):
        raise ValueError("ambiguous header dictionary")
    return by_label


_UNIT = _index(_UNITS)
_STAT = _index(_STATISTICS)
_PERIOD = _index(_VISITS)


@lru_cache(maxsize=1024)
def _key(role, raw):
    text = " ".join(raw.split())
    if role == "unit":
        return _UNIT.get(re.sub(" */ *", "/", text))
    text = unicodedata.normalize("NFC", text).lower()
    if role == "statistic":
        return _STAT.get(text)
    if role == "visit":
        m = re.fullmatch(r"([^ ]+) (0|[1-9][0-9]{0,8})", text)
        if m and m[1] in _PERIOD:
            return _PERIOD[m[1]] + ":" + m[2]
        return None
    raise ValueError("unsupported header role")


def key(role, raw):
    if (not isinstance(raw, str) or not 0 < len(raw) <= 128
            or any(unicodedata.category(c).startswith("C") for c in raw)):
        return None
    return _key(role, raw)


def compare(role, requested, observed):
    """Report each side independently. Two unknown labels never match."""
    left, right = key(role, requested), key(role, observed)
    if left is None or right is None:
        status = "unresolved"
    elif left != right:
        status = "distinct"
    else:
        status = "exact" if requested == observed else "alias"
    return dict(version=VERSION, role=role, requested=requested, observed=observed,
                requested_key=left, observed_key=right, status=status)
