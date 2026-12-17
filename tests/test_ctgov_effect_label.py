import math

import pytest

from scripts.data.ctgov_effect_label import classify, family, label, rd_scale


def om_two_groups(m1, m2, sd1, sd2, n1, n2, kind="Standard Deviation", param="MEAN", analyses=None):
    return {"paramType": param, "dispersionType": kind, "unitOfMeasure": "points",
            "denoms": [{"units": "Participants", "counts": [{"groupId": "OG000", "value": str(n1)},
                                                           {"groupId": "OG001", "value": str(n2)}]}],
            "classes": [{"categories": [{"measurements": [{"groupId": "OG000", "value": str(m1), "spread": str(sd1)},
                                                          {"groupId": "OG001", "value": str(m2), "spread": str(sd2)}]}]}],
            "analyses": analyses}


@pytest.mark.parametrize("lo,up,expected", [
    (0.6, 0.9, "effect"), (0.85, 0.95, "effect_below_margin"), (0.9, 1.1, "informative_null"), (0.5, 1.6, "insufficient"),
    (0.85, 1.3, "insufficient")])
def test_classify_ratio(lo, up, expected):
    assert classify(lo, up, 1.0, (0.8, 1.25)) == expected


def test_family():
    assert family("Hazard Ratio (HR)", None) == "ratio"
    assert family("hazard_ratio", None) == "ratio"
    assert family("Risk Difference (RD)", None) == "risk_difference"
    assert family("LS Mean Difference", None) == "mean_difference"
    assert family("Median Difference (Final Values)", None) is None
    assert family("Treatment difference", {"paramType": "MEDIAN"}) is None
    assert family("Treatment difference", {"paramType": "MEAN"}) == "mean_difference"
    assert family("Treatment difference", None) is None
    assert family("Difference in Least Square Means", None) == "mean_difference"
    assert family("Cox Proportional Hazard", None) == "ratio"
    assert family("Difference in pregnancy rates", None) == "risk_difference"
    assert family("Difference", {"paramType": "COUNT_OF_PARTICIPANTS"}) == "risk_difference"


def test_mean_difference_group_sd_informative_null():
    # SD 10 in both groups, MD 0.5 with CI ±1.5 -> SMD interval (-0.1, 0.2) inside ±0.2
    om = om_two_groups(20.5, 20.0, 10, 10, 800, 800)
    r = label({"metric": "mean_difference", "value": 0.5, "lower": -1.0, "upper": 2.0, "pool": "group_table",
               "locator": "/studies/1/resultsSection/outcomeMeasuresModule/outcomeMeasures/0"}, om)
    assert r["scale_basis"] == "group_dispersion" and math.isclose(r["pooled_sd"], 10)
    assert r["label"] == "informative_null"


def test_mean_difference_small_trial_insufficient():
    om = om_two_groups(22.0, 20.0, 10, 10, 15, 15)
    r = label({"metric": "mean_difference", "value": 2.0, "lower": -5.2, "upper": 9.2, "pool": "group_table",
               "locator": "x/outcomeMeasures/0"}, om)
    assert r["label"] == "insufficient"


def test_mean_difference_back_calculation_when_no_spread():
    om = om_two_groups(1.0, 0.0, "", "", 100, 100, kind="")
    # SE = 0.5 -> SD = 0.5 / sqrt(1/100+1/100) = 3.54
    r = label({"metric": "Mean Difference (Final Values)", "value": 1.0, "lower": 0.02, "upper": 1.98,
               "pool": "registry_analysis", "locator": "x/outcomeMeasures/0/analyses/0"},
              {**om, "analyses": [{"groupIds": ["OG000", "OG001"], "paramType": "Mean Difference (Final Values)"}]})
    assert r["scale_basis"] == "ci_back_calculation"
    assert math.isclose(r["pooled_sd"], 0.5 / math.sqrt(0.02), rel_tol=1e-3)
    assert r["label"] == "effect"


def test_no_basis_never_guessed():
    r = label({"metric": "Median Difference", "value": 0.0, "lower": -1, "upper": 1, "pool": "registry_analysis",
               "locator": None}, None)
    assert r["label"] == "no_basis"
    r = label({"metric": "Median Difference", "value": 2.0, "lower": 1, "upper": 3, "pool": "registry_analysis",
               "locator": None}, None)
    assert r["label"] == "effect"


def test_rd_percent_scale():
    e = {"metric": "Risk Difference (RD)", "value": -3.0, "lower": -8.0, "upper": 2.0, "pool": "registry_analysis"}
    assert rd_scale(e, None, None) == (100.0, "percent_bound_above_1")
    assert label(e, None)["label"] == "insufficient"
    e2 = {"metric": "Risk Difference (RD)", "value": -0.01, "lower": -0.04, "upper": 0.02, "pool": "registry_analysis"}
    assert label(e2, None)["label"] == "no_basis"   # units ambiguous without group proportions


def test_rd_scale_from_group_counts():
    om = {"paramType": "COUNT_OF_PARTICIPANTS", "unitOfMeasure": "participants",
          "denoms": [{"units": "Participants", "counts": [{"groupId": "A", "value": "200"}, {"groupId": "B", "value": "200"}]}],
          "classes": [{"categories": [{"measurements": [{"groupId": "A", "value": "20"}, {"groupId": "B", "value": "22"}]}]}]}
    e = {"metric": "Risk Difference (RD)", "value": -0.01, "lower": -0.04, "upper": 0.02, "pool": "registry_analysis"}
    assert rd_scale(e, om, None) == (1.0, "group_proportions")
    assert label(e, om)["label"] == "informative_null"


def test_sensitivity_reported():
    r = label({"metric": "Hazard Ratio (HR)", "value": 1.0, "lower": 0.85, "upper": 1.18, "pool": "registry_analysis",
               "locator": None}, None)
    assert r["label"] == "informative_null"
    assert set(r["sensitivity"].values()) <= {"informative_null", "insufficient"}


def test_already_standardised():
    r = label({"metric": "Cohen's d", "value": 0.05, "lower": -0.1, "upper": 0.15, "pool": "registry_analysis",
               "locator": None}, None)
    assert r["family"] == "smd" and r["label"] == "informative_null"
