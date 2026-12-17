"""Whole-field controls independent of the private fixtures."""
import pytest

from hyparena.normalization.headers import compare, key


@pytest.mark.parametrize("role,raw,canonical", [
    ("unit", "µg", "ug"), ("unit", "μg", "ug"), ("unit", "мкг", "ug"),
    ("unit", "μmol / l", "umol/L"), ("unit", "mg / dl", "mg/dL"),
    ("unit", "мл", "mL"), ("unit", "кг", "kg"),
    ("visit", "DI\u0301A 0", "day:0"), ("visit", "Месяц 5", "month:5"),
    ("visit", "Woche 4", "week:4"), ("visit", "visit 4", "visit:4"),
    ("statistic", "МЕДИАНА", "median"), ("statistic", "Mittelwert", "mean"),
])
def test_explicit_code(role, raw, canonical):
    assert key(role, raw) == canonical
    if role == "unit":
        assert key(role, canonical) == canonical
    assert compare(role, raw, raw)["status"] == "exact"


@pytest.mark.parametrize("raw", [
    "мg", "mɡ", "Mg", "ML", "m g", "mg per L", "mg/dl/day", "㎎", "％", "MＧ",
    "g\u200d", "m\ng", "m\tg", "mg/mL", "µg/kg", None, {}, [], "m" * 129,
])
def test_unknown_units_even_when_both_sides_agree(raw):
    assert compare("unit", raw, raw)["status"] == "unresolved"


@pytest.mark.parametrize("a,b", [("kg", "g"), ("mL", "L"), ("mg/L", "mg/dL"),
                                  ("mmol/L", "μmol/L"), ("mg/L", "mmol/L")])
def test_no_numeric_conversion(a, b):
    assert compare("unit", a, b)["status"] == "distinct"


@pytest.mark.parametrize("other", ["Day 28", "Visit 4", "month 1", "Semana 5"])
def test_period_not_duration(other):
    assert compare("visit", "Week 4", other)["status"] == "distinct"


@pytest.mark.parametrize("raw", ["4 weeks", "WK4", "Week ٤", "Week 4.0", "Week 04",
                                  "Week 4 (±1)", "Week 4 after therapy", "Week -4"])
def test_do_not_guess_visit(raw):
    assert key("visit", raw) is None


def test_audit_and_no_partial_statistic_match():
    trace = compare("statistic", "Mean", "Media")
    assert trace["observed"] == "Media" and trace["requested"] == "Mean"
    assert trace["status"] == "alias" and trace["requested_key"] == trace["observed_key"]
    for raw in ("Mean (SD)", "Среднее ± σ", "Meán", "Mean change", "Mean\u200b", "Geometric mean"):
        assert key("statistic", raw) is None
