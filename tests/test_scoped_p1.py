from dataclasses import replace

import pytest

from hyparena.normalization.facts import parse, diabetes_query, comparison_precision
from scripts.validation import scoped_p1 as shadow, wording_invariance as legacy


@pytest.mark.parametrize("text,expected", [
    ("2.25 mg/day", "2.25"), ("2250 µg per day", "2.25"), ("15 μg/d", "0.015"),
    ("20 мг/сут", 20), ("20000 мкг в сутки", 20), ("1 ug/Tag", "0.001"),
    ("0.01 mg/día", "0.01"), ("0.000000001 μg/day", "0.000000000001"),
])
def test_exact_daily_mass(text, expected):
    value = parse("daily_dose.mg", text)
    assert value.value == expected and value.status == "resolved"


@pytest.mark.parametrize("raw", ["2 mg", "2 Mg/day", "2 mɡ/day", "2 мg/сут", "0 mg/day",
                                  "2.500 mg/day", "2,500 mg/day", "3 mg/kg/day", "1e2 mg/d",
                                  "3 mg/d twice", "3 mg\u200b/day", "2–3 mg/day", "３ mg/day"])
def test_no_daily_assumptions(raw):
    assert parse("daily_dose.mg", raw).value is None


def test_scope_and_time():
    def at(raw):
        return parse("time_from_baseline", raw).value
    assert at("21 days") == at("3 weeks") == {"value": 3, "unit": "week"}
    assert at("30 days") != at("1 month") == {"value": 1, "unit": "calendar_month"}
    assert at("12 weeks after treatment") is None
    assert parse("intervention.duration", None).status == "missing"
    assert parse("intervention.duration", "3 weeks").field != "time_from_baseline"


def test_provenance_and_exact_type():
    raw = "\u00a0  DiabeteS  tipo 1 "
    fact = parse("condition.diabetes_type", raw)
    assert raw[fact.start:fact.end] == "DiabeteS  tipo 1"
    assert fact.verify(raw) and not fact.verify(raw.strip())
    assert not replace(fact, value=True).verify(raw)
    with pytest.raises(ValueError):
        diabetes_query(replace(fact, value=2))
    assert diabetes_query(parse(fact.field, "DM1")) is None
    for raw in ("diabetes type 12", "type 1 or 2 diabetes", "not type 2 diabetes",
                "typ-２-diabetes", "type 1 diabеtes", "history of type 2 diabetes"):
        assert diabetes_query(parse(fact.field, raw)) is None


def test_total_is_not_per_arm():
    assert parse("planned.total_n", "Total N=385").value == 385
    for raw in ("20 per arm", "N=85", "20 total plus controls", "0 total", "20 or 80 total"):
        assert parse("planned.total_n", raw).value is None


def test_no_precision_without_verified_design():
    field = "comparison.pairing"
    for text in ("unpaired data", "impaired", "paired?", "prior paired measurements",
                 "not paired observations", "paired observations in another study"):
        assert "S5" not in shadow.project(field, text)
    paired = shadow.project(field, "Gepaarte Messungen")
    independent = shadow.project(field, "Независимые измерения")
    assert paired["S5"]["size"] == 100 and independent["S5"]["size"] == 50
    assert paired["S5"]["mde"] != independent["S5"]["mde"]
    card = legacy.experiment_card("pairing", "Independent measurements")
    with pytest.raises(ValueError):
        comparison_precision(card, parse(field, "Paired measurements"))
    card.decisive_experiment.registry = {"model": "CROSSOVER"}
    assert comparison_precision(card, parse(field, card.decisive_experiment.span)) is None


def test_scope_filter_only_for_fixed_card():
    raw = "Previous trials had paired measurements in four arms."
    assert legacy.evaluate("background", raw)["pairing"] == "paired"
    assert shadow.project("diagnostics", raw)["S5"]["pairing"] == "parallel"
    with pytest.raises(ValueError):
        legacy.evaluate("pairing", raw, scoped_background=True)


def test_tampered_baseline(tmp_path):
    p = tmp_path / "fake.json"
    p.write_text("{}")
    with pytest.raises(ValueError, match="baseline"):
        shadow.report(p)


def test_molar_units_are_case_sensitive_and_exact():
    from decimal import localcontext
    from hyparena.normalization.facts import molar_mentions
    with localcontext() as context:
        context.prec = 3
        for raw in ("1000000 pM", "0.000001 M", "1000.000 nM", "1 µM", "1 μM", "1 uM", ".001 mM"):
            fact = parse("intervention.dose", raw)
            assert fact.value == {"amount": "1000", "unit": "nM"} and fact.verify(raw)
        assert parse("intervention.dose", "1.23456789 mM").value["amount"] == "1234567.89"
    assert parse("intervention.dose", "100 mM").value != parse("intervention.dose", "100 nM").value
    for raw in ("2 mm", "1,000 mM", "2 µM/day", "2–5 nM", "2 uM or 5 uM", "3 mg"):
        assert parse("intervention.dose", raw).status == "unparsed"
    assert not list(molar_mentions("1e-5 mM or 1,000 nM or 1 M/day or 2 mM / h"))


def test_basis_is_explicit_and_never_derived_from_the_number():
    for raw in ("3 mg/kg", "3 mg/kg/day"):
        assert parse("intervention.dose", raw).status == "ambiguous"
    assert parse("intervention.dose", "3 mg/kg diet").value["basis"] == "feed"
    assert parse("intervention.dose", "3 mg/kg BW/day").value == {
        "amount": "3", "unit": "mg/kg", "basis": "body_weight", "period": "day"}
    assert parse("intervention.dose", "3 ppm").value["medium"] is None
