import re

import pytest

from scripts.validation.field_boundaries import ex_vivo_trace, mcid_trace, trace
from scripts.validation.wording_invariance import experiment_card


def test_trace_original_offsets_and_independent_overlapping_match():
    result = trace([("a", "İ AA"), ("b", "AA AA")], [("rule", re.compile("aa aa"))], lower=True)
    assert result["crossing"] == [{"rule": "rule", "parts": [["a", 2, 4], ["b", 0, 2]]}]
    assert result["local"] == [{"rule": "rule", "parts": [["b", 0, 5]]}]
    with pytest.raises(ValueError, match="duplicate"):
        trace([("a", ""), ("a", "b")], [])
    with pytest.raises(ValueError, match="zero-width"):
        trace([("a", "b")], [("bad", re.compile("^"))])


def test_ex_vivo_keeps_exception_and_distinct_components():
    card = experiment_card("gate", "Secondary assays ex vivo")
    impl = {"component_checks": [{"target_system": "donor"}, None, {"target_system": "heart"}]}
    report = ex_vivo_trace(card, impl)
    assert not report["value"] and report["crossing"][0]["parts"][1][0] == "component_checks[2].target_system"
    card.decisive_experiment.tested_scope = None
    assert ex_vivo_trace(card)["value"]
    card.decisive_experiment.system = "mouse"
    assert not ex_vivo_trace(card)["value"]


def test_measure_priority_and_empty_slot():
    card = experiment_card("measure", "walking")
    card.pico.outcome.metric = "speed"
    assert mcid_trace(card) == dict(local=[], crossing=[], value=None)
    card.decisive_experiment.primary_outcomes = ["speed", "grip"]
    assert mcid_trace(card)["value"] == "grip"
    card.pico.outcome.metric = "SPPB"
    assert mcid_trace(card)["value"] == "SPPB"
