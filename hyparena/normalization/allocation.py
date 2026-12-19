"""Allocation only, never infer a trial design or the adequacy of concealment."""
import unicodedata

VERSION = "allocation-field-1"
CTGOV = "designModule.designInfo.allocation"
_CODES = {"RANDOMIZED": True, "NON_RANDOMIZED": False}
# Development labels for a dedicated field. No substring or sentence search.
_LABELS = {
    "en": {True: ("randomised", "randomized"),
           False: ("nonrandomized", "nonrandomised", "non-randomized", "non-randomised",
                   "non randomized", "non randomised", "not randomized", "not randomised")},
    "ru": {True: ("рандомизированное",), False: ("нерандомизированное", "не рандомизированное")},
    "es": {True: ("aleatoria",), False: ("no aleatoria",)},
    "de": {True: ("zufällig",), False: ("nicht zufällig",)},
}


def read(raw, *, field):
    """Return a tri-state value and the exact field and rule supporting it."""
    if field not in (CTGOV, "allocation"):
        raise ValueError("expected a dedicated allocation field")
    trace = dict(raw=raw, field=field, version=VERSION, randomized=None, scoring_eligible=False)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return dict(trace, status="missing")
    if not isinstance(raw, str):
        return dict(trace, status="invalid")
    if field == CTGOV:
        if raw == "NA":
            return dict(trace, status="not_applicable")
        if raw in _CODES:
            return dict(trace, status="resolved", rule="enum", randomized=_CODES[raw])
        return dict(trace, status="invalid")
    key = unicodedata.normalize("NFC", raw).lower()
    matches = [(lang, value) for lang, forms in _LABELS.items()
               for value, labels in forms.items() if key in labels]
    if not matches:
        return dict(trace, status="unparsed")
    if len({value for _, value in matches}) != 1:
        return dict(trace, status="ambiguous")
    return dict(trace, status="resolved", rule="whole_field", randomized=matches[0][1],
                lexicons=[lang for lang, _ in matches])
