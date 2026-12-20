"""Offline unit tests for Stage 2 main multi-domain card benchmark (`card_main_bench`)."""
from __future__ import annotations

from scripts.validation import card_main_bench as cmb


def test_parse_ctgov_study_and_verify_v20() -> None:
    sample_study = {
        "protocolSection": {
            "identificationModule": {
                "nctId": "NCT05551234",
                "briefTitle": "Metformin for Sarcopenia and Gait Speed in Older Adults",
            },
            "designModule": {
                "studyType": "INTERVENTIONAL",
                "designInfo": {
                    "allocation": "RANDOMIZED",
                    "interventionModel": "PARALLEL",
                    "maskingInfo": {"masking": "DOUBLE", "whoMasked": ["PARTICIPANT", "OUTCOMES_ASSESSOR"]},
                },
                "enrollmentInfo": {"count": 240},
            },
            "statusModule": {"studyFirstSubmitDate": "2023-04-01"},
            "conditionsModule": {"conditions": ["Sarcopenia"]},
            "eligibilityModule": {"sex": "ALL", "minimumAge": "65 Years", "maximumAge": "85 Years"},
            "armsInterventionsModule": {
                "armGroups": [
                    {"label": "Metformin 1500 mg/day", "type": "EXPERIMENTAL"},
                    {"label": "Matched Placebo", "type": "PLACEBO_COMPARATOR"},
                ],
                "interventions": [
                    {"name": "Metformin", "type": "DRUG"},
                    {"name": "Placebo", "type": "DRUG"},
                ],
            },
            "outcomesModule": {
                "primaryOutcomes": [
                    {"measure": "Change in 4-meter gait speed", "timeFrame": "12 months"},
                ]
            },
        }
    }

    parsed = cmb._parse_ctgov_study(sample_study, "aging_geroscience")
    assert parsed is not None
    parsed["case_id"] = "CARD-MAIN-TEST-001"
    ev = parsed["expected_v20"]
    assert ev["design"] == "rct"
    assert ev["control"] == "placebo"
    assert ev["blinding"] == "double_blind"
    assert ev["randomization"] == "randomized"
    assert ev["specificity_control"] == "present"
    assert ev["n_planned"] == 240
    assert ev["duration_class"] == "months"
    assert ev["reads_as_result"] is False

    pred = cmb.verify_reference_cards({"layer_a_ctgov": [parsed]})
    sc = cmb.score_ref_check({"layer_a_ctgov": [parsed]}, pred)
    assert sc["all_pass"] == 1
    assert sc["failures"] == []
