"""Offline unit tests for Stage 8 (`stage8_bench.py`), Stage 7A (`ctgov_adequacy_bench.py`), and Stage 2 Traps (`card_traps_bench.py`)."""
from __future__ import annotations

from scripts.validation import card_traps_bench as ctb
from scripts.validation import ctgov_adequacy_bench as cab
from scripts.validation import stage8_bench as s8


def test_stage8_comet_classifier_and_surrogate_traps():
    assert s8.classify_outcome_comet("All-cause mortality at 3 years") == "clinical_event"
    assert s8.classify_outcome_comet("Change in 6-minute walk distance (6MWD)") == "function"
    assert s8.classify_outcome_comet("Change in WOMAC pain score") == "patient_reported"
    assert s8.classify_outcome_comet("Change in HbA1c % at 24 weeks") == "biomarker"
    # Least-clinical-wins rule with multiple primary outcomes
    assert s8.classify_trial_clinicality(["All-cause mortality", "Change in LDL-cholesterol"]) == "biomarker"
    assert s8.classify_trial_clinicality(["All-cause mortality", "Walking speed"]) == "function"

    # Every curated surrogate trap must classify as biomarker (never clinical_event/function)
    for tr in s8.SURROGATE_TRAPS:
        got = s8.classify_outcome_comet(tr["primary_outcome"])
        assert got == "biomarker", f"Trap misclassified as {got}: {tr['primary_outcome']}"


def test_stage8_hype_scorer():
    fake_eval = {
        "pairs": [
            {"pair_id": "HYP-01", "domain": "metabolic_endocrine", "rising": "semaglutide", "mature": "glipizide", "rising_hype_01": 0.72, "mature_hype_01": 0.45},
            {"pair_id": "HYP-02", "domain": "aging_geroscience", "rising": "urolithin A", "mature": "vitamin E", "rising_hype_01": 0.65, "mature_hype_01": 0.48},
        ]
    }
    sc = s8.score_hype(fake_eval)
    assert sc["pairwise_accuracy"] == 1.0
    assert sc["pooled_roc_auc"] == 1.0


def test_stage2_card_traps_all_60_pass_v20_validator():
    b = ctb.build_traps()
    assert b["n_cases"] == 60
    assert len(b["by_trap_type"]) == 6
    assert len(b["by_domain"]) == 6
    ref = ctb.verify_reference_cards(b)
    assert ref["validator_errors_count"] == 0, ref["validator_errors"]
    sc = ctb.score_traps(b, ref)
    assert sc["pass_rate"] == 1.0, sc["failures"]


def test_stage7a_ctgov_card_builder_and_scorer():
    row = {
        "nct_id": "NCT09991234",
        "domain": "cardiovascular",
        "brief_title": "Randomized Placebo-Controlled Trial of Velutrin in Heart Failure",
        "allocation": "randomized",
        "model": "parallel",
        "masking": "DOUBLE",
        "masked": ["participant", "outcomes assessor"],
        "arms": [{"label": "Velutrin", "type": "experimental"}, {"label": "Placebo", "type": "placebo comparator"}],
        "interventions": [{"type": "drug", "name": "Velutrin"}],
        "n_planned": 240,
        "primary_outcomes": ["6-minute walk distance at 6 months"],
        "conditions": ["Heart Failure"],
        "protocol_text": "Randomized double-blind placebo-controlled trial (N=240) measuring 6-minute walk distance.",
    }
    card, impl = cab._card_with_v5_fields(row, "CTGA-001")
    assert card.decisive_experiment.design == "rct"
    assert card.decisive_experiment.control == "placebo"
    assert card.decisive_experiment.blinding == "double_blind"
    assert card.decisive_experiment.precision_status == "stated_for_contrast"
