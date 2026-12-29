"""T15 and F5 on a frozen snapshot. Retries must not invent votes or reasons."""
import pytest

from hyparena import prespec
from hyparena.card.models import ClaimVerification
from scripts.validation import route_grid as grid


def test_replay_matrix():
    result = grid.run(prespec.load(grid.SPEC))
    assert len(result["cases"]) == 72
    assert not result["failures"]
    assert result["comparisons"]["two_removed"]["counters"] == dict(
        n_routed=2, n_applicable=3, excluded_by_reason={"review_overlap": 2})


@pytest.mark.parametrize("key", ["cases", "runs"])
def test_missing_or_duplicated_run_fails(key):
    spec = prespec.load(grid.SPEC)
    spec[key][1] = spec[key][0]
    with pytest.raises(ValueError, match="controls"):
        grid.run(spec)
    spec[key].pop()
    with pytest.raises(ValueError, match="controls"):
        grid.run(spec)


def test_two_findings_from_one_paper_are_not_one_retry():
    card, cvs = grid.fixture(["mouse1"], "empty")
    first = cvs[1].evidence[0]
    cvs[1].evidence.append(first.model_copy(update={"quote": first.quote + " Another outcome."}))
    for order in grid.ORDERS:
        result = grid.evaluate(card, cvs, order)
        rejections = [row for row in result["applicability_trace"] if row["side"] == "D6"]
        assert [row["reason"] for row in rejections] == ["species_mismatch"] * 2
        assert not result["routed_contradicting_alt_pmids"]


@pytest.mark.parametrize("measure,reason", [
    ("", "ambiguous_target"), ("grip strength", "missing_target_verification"),
    ("walking speed", "species_mismatch"),
])
def test_retry_with_two_targets_preserves_diagnostics(measure, reason):
    card, cvs = grid.fixture(["mouse1"], "empty")
    primary = card.claims[0]
    primary.qualifiers["measure"] = "walking speed"
    other = primary.model_copy(deep=True, update=dict(id="c2", primary=False))
    other.qualifiers["measure"] = "grip strength"
    card.claims.append(other)
    cvs[1].evidence[0].outcome_measure = measure
    result = grid.evaluate(card, cvs, "twice")
    assert result == grid.evaluate(card, cvs, "original")
    assert [row["reason"] for row in result["applicability_trace"] if row["side"] == "D6"] == [reason]
    assert not result["routed_contradicting_alt_pmids"]


def test_same_paper_two_outcomes_two_targets_before_review_filter():
    card, cvs = grid.fixture(["meta1"], "independent")
    primary = card.claims[0]
    primary.qualifiers["measure"] = "walking speed"
    other = primary.model_copy(deep=True, update=dict(id="c2", primary=False))
    other.qualifiers["measure"] = "grip strength"
    card.claims.append(other)
    cvs.append(ClaimVerification(id=other.id))
    source = cvs[1].evidence[0]
    source.outcome_measure = "walking speed"
    cvs[1].evidence.append(source.model_copy(update=dict(outcome_measure="grip strength",
                                                        quote=source.quote.replace("walking speed", "grip strength"))))
    result = grid.evaluate(card, cvs, "reverse_then_forward")
    assert result == grid.evaluate(card, cvs, "original")
    items = result["chain_summary"]["by_claim"]
    assert items["c1"]["n_routed"] == items["c2"]["n_routed"] == 1
    assert items["c1"]["excluded_by_reason"] == {"review_overlap": 1}
    assert items["c2"]["excluded_by_reason"] == {}
    assert items["c2"]["n_voting"] == 1
    assert result["reviews_deduplicated"] == 1
