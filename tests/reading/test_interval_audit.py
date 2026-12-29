from dataclasses import asdict
import json

import pytest

from hyparena import prespec
from hyparena.normalization.evidence import digest
from hyparena.reading.effect_class import clean_numbers
from hyparena.reading.interval_audit import audit
from scripts.validation import interval_audit as grid


def test_frozen_source_checks():
    spec = prespec.load(grid.SPEC)
    results = grid.run(spec)
    assert results["failures"] == []
    assert len(results["cases"]) == 28
    with pytest.raises(ValueError, match="Duplicate"):
        grid.run(dict(spec, cases=spec["cases"] * 2))
    with pytest.raises(ValueError, match="Incomplete"):
        grid.run(dict(spec, cases=spec["cases"][1:]))


@pytest.mark.parametrize("name", ["sign_error", "two_results", "other_number"])
def test_snapshot_magnitudes_are_insufficient(name):
    case, = [c for c in prespec.load(grid.SPEC)["cases"] if c[0] == name]
    _, quote, changes, status, _, _ = case
    row, source = grid.fixture(quote, changes)
    assert clean_numbers(row.effect_numbers, source) == changes["numbers"]
    result = audit(row, source)
    assert result.ci_status == status and result.interval is None


def test_offsets_are_in_original_source_without_echoing_text():
    row, source = grid.fixture("A vs B: SMD −.5 (95% CI −1.00 to +.25).",
                               {"prefix": "🙏 Пример. ", "numbers": {"ci_low": "-1"}})
    before = row.model_dump()
    result = audit(row, source, expected_sha256=digest(source))
    assert result.source_sha256 == digest(source)
    assert result.contrast_status == "local" and result.comparison == "unknown"
    value = result.interval
    assert (value.kind, value.statistic, value.lower) == ("smd", "SMD", "-1.00")
    assert source[slice(*value.estimate_span)] == "−.5"
    assert source[slice(*value.lower_span)] == "−1.00"
    assert source[slice(*value.upper_span)] == "+.25"
    assert row.actual_contrast not in json.dumps(asdict(result))
    assert row.model_dump() == before
    stale = audit(row, source + " ", expected_sha256=digest(source))
    assert stale.quote_status == "snapshot_mismatch" and stale.interval is None


@pytest.mark.parametrize("quote,source,status", [
    ("MD 2", None, "source_missing"), ("", "MD 2", "unbound"),
    ("MD 2", "MD 2.3", "fragment"), ("MD 2", "MD 2 MD 2", "ambiguous"),
    ("MD\u200b 2", "MD\u200b 2", "unsafe"),
])
def test_unverified_quote(quote, source, status):
    row, _ = grid.fixture(quote, {})
    result = audit(row, source)
    assert result.quote_status == status
    assert result.ci_status == result.contrast_status == "unverified_quote"
    assert result.interval is result.quote_span is result.contrast_span is None


@pytest.mark.parametrize("text,status", [
    ("or 2 (95% CI 1 to 3)", "bounds_only"),
    ("log HR 2 (95% CI 1 to 3)", "bounds_only"),
    ("MD 2 (95% CI 1 to 3]", "malformed_ci"),
    ("MD 2, 95% CI 1, 2, 3", "malformed_ci"),
    ("MD 2, 95% CI 1 to 3 or 4", "malformed_ci"),
    ("MD 2, 95% CI 1 to 3.5e-2", "malformed_ci"),
    ("MD 2, 95% CI 1 to 3,50", "malformed_ci"),
    ("MD 2, 95% CI 1 to 3%", "malformed_ci"),
    ("MD 2, 195% CI 1 to 3", "level_unverified"),
    ("MD 2, 95% CIs 1 to 3", "ambiguous_ci"),
    ("MD 2. End. 95% CI 1 to 3", "bounds_only"),
])
def test_cannot_infer_a_single_interval(text, status):
    result = audit(*grid.fixture(text, {}))
    assert result.ci_status == status and result.interval is None


def test_keep_statistic_and_check_kind_and_precision():
    row, source = grid.fixture("odds ratio of 1.15 (95% CI 1.1–1.2).", {"numbers": {"ratio_kind": "OR"}})
    result = audit(row, source)
    assert (result.interval.kind, result.interval.statistic) == ("ratio", "OR")
    for fields in ({"ratio_kind": "HR"}, {"ratio": "1.15000000000000001"}, {"ci_low": "<1.1"}):
        row.effect_numbers = fields
        assert audit(row, source).ci_status == "field_conflict"


def test_null_with_large_n_is_not_an_interval():
    row, source = grid.fixture("A vs B: p=0.46.", {"n": 100000, "suffix": " MD 2 (95% CI 1 to 3)"})
    row.effect = "no_effect"
    row.comparison = "within_group"
    result = audit(row, source)
    assert result.comparison == "within_group"
    assert result.ci_status == "elsewhere" and result.n_only and result.interval is None
    row.effect_reported = "MD 2 (95% CI 1 to 3)"
    result = audit(row, source)
    assert not result.n_only and result.interval is None
    row.effect_reported = ""
    row.effect_numbers = {"ci_low": "1", "ci_high": "3"}
    result = audit(row, source)
    assert not result.n_only and result.interval is None


def test_verbatim_comparison_is_separate_from_contrast_description():
    row, source = grid.fixture("A vs B: no change.", {"contrast": "Two groups", "prefix": "X vs Y. "})
    rows = []
    for location, text, expected in [
        ("abstract", "A vs B", "local"),
        ("abstract", "X vs Y", "remote"),
        ("abstract", "X vs Z", "missing"),
        ("PMC: methods/results", "A vs B", "other_location"),
    ]:
        data = row.model_dump()
        data["weight_quotes"] = {"comparison": {"text": text, "location": location}}
        item = type(row).model_validate(data)
        rows.append((item, source))
        result = audit(item, source)
        assert result.contrast_status == "missing" and result.comparison == "unknown"
        assert result.comparison_quote_status == expected
        if expected == "local":
            assert source[slice(*result.comparison_quote_span)] == text
        else:
            assert result.comparison_quote_span is None
    stats = grid.summarize(rows + [(row, source), (row, None)])
    assert stats["rows"] == 6
    assert stats["comparison_quote_status"] == dict(local=1, remote=1, missing=1, other_location=1,
                                                     unbound=1, unverified_quote=1)
    assert all(sum(counts.values()) == 6 for name, counts in stats.items() if name != "rows")
