"""Offline unit tests for Stage 7C known substantive confounders & negative-barrier benchmark."""
from __future__ import annotations

from scripts.validation import confounders_bench as cb


def test_confounders_catalog_balanced_and_spans_verbatim():
    scenarios = cb._build_scenario_catalog()
    assert len(scenarios) == 56
    fams = {s["family"] for s in scenarios}
    assert len(fams) == 8
    doms = {s["domain"] for s in scenarios}
    assert len(doms) == 6
    for s in scenarios:
        closed_txt = s["closed_protocol"]["experiment_text"]
        leaky_txt = s["leaky_protocol"]["experiment_text"]
        cspan = s["closed_protocol"]["control_span"]
        assert cspan in closed_txt, f"{s['scenario_id']}: control_span not verbatim in closed"
        assert cspan not in leaky_txt, f"{s['scenario_id']}: control_span leaked into leaky"
        if s["alt_kind"] == "negative_barrier":
            espan = s["closed_protocol"]["target_engagement_span"]
            assert espan and espan in closed_txt and espan not in leaky_txt


def test_confounders_grounding_and_i_trial_separation_all_56_pairs():
    bench = {"scenarios": cb._build_scenario_catalog()}
    preds = cb.evaluate_grounding_baseline(bench)
    sc = cb.score_benchmark(bench, preds)
    assert sc["n_scenarios"] == 56
    assert sc["full_pair_pass_rate"] == 1.0, sc["failures"]
    assert sc["i_trial_pair_separation_rate"] == 1.0
