import math

from scripts.data import ctgov_group_estimate as G

O = {"param_type": "MEAN", "dispersion_type": "Standard Deviation", "units": "points"}
GR = [{"ctgov_group_code": "OG000", "title": "Compound A"}, {"ctgov_group_code": "OG001", "title": "Placebo"}]


def m(code, v, d=None, pt="MEAN"):
    return {"ctgov_group_code": code, "param_type": pt, "param_value_num": str(v), "dispersion_value_num": None if d is None else str(d)}


def test_welch_mean_difference_first_minus_second():
    r = G.estimate(O, GR, [m("OG000", 10, 4), m("OG001", 8, 3)], {"OG000": "30", "OG001": "25"})
    assert r["status"] == "computed" and r["metric"] == "mean_difference" and r["value"] == 2
    se = math.sqrt(16 / 30 + 9 / 25)
    assert r["lower"] < 2 - 1.96 * se < 2 + 1.96 * se < r["upper"]       # t quantile is wider than z
    assert abs((r["upper"] - 2) - (2 - r["lower"])) < 1e-12


def test_standard_error_converted_to_sd():
    a = G.estimate(O, GR, [m("OG000", 10, 4), m("OG001", 8, 3)], {"OG000": "16", "OG001": "9"})
    b = G.estimate({**O, "dispersion_type": "Standard Error"}, GR, [m("OG000", 10, 1), m("OG001", 8, 1)],
                   {"OG000": "16", "OG001": "9"})
    assert abs(a["lower"] - b["lower"]) < 1e-12 and b["method"] == "welch_se"


def test_newcombe_matches_published_example():
    # Newcombe 1998, method 10: 56/70 vs 48/80 -> 0.2000 (0.0524, 0.3339)
    d, lo, hi = G.newcombe(56, 70, 48, 80)
    assert round(d, 4) == 0.2 and round(lo, 4) == 0.0524 and round(hi, 4) == 0.3339


def test_counts_and_refusals():
    c = {"OG000": "40", "OG001": "40"}
    o = {"param_type": "COUNT_OF_PARTICIPANTS", "dispersion_type": "", "units": "Participants"}
    assert G.estimate(o, GR, [m("OG000", 10, pt="COUNT_OF_PARTICIPANTS"), m("OG001", 5, pt="COUNT_OF_PARTICIPANTS")], c)["metric"] == "risk_difference"
    pct = {"param_type": "NUMBER", "dispersion_type": "", "units": "percentage of participants"}
    r = G.estimate(pct, GR, [m("OG000", 10, pt="NUMBER"), m("OG001", 5, pt="NUMBER")], c)   # 4/40 and 2/40
    assert r["status"] == "computed" and [g["count"] for g in r["groups"]] == [4, 2]
    assert r["method"] == "newcombe_hybrid_score_from_share"
    other = {"param_type": "NUMBER", "dispersion_type": "", "units": "mg"}
    assert G.estimate(other, GR, [m("OG000", 10, pt="NUMBER"), m("OG001", 5, pt="NUMBER")], c)["status"] == "param_type_number"
    assert G.estimate(o, GR, [m("OG000", 50), m("OG001", 5)], c)["status"] == "count_not_within_n"
    three = GR + [{"ctgov_group_code": "OG002", "title": "Compound B"}]
    assert G.estimate(O, three, [], c)["status"] == "groups_3_or_more"
    assert G.estimate(O, GR, [m("OG000", 1, 1), m("OG000", 2, 1), m("OG001", 1, 1), m("OG001", 2, 1)], c)["status"] == "several_rows_per_group"
    assert G.estimate(O, GR, [m("OG000", 10, 4), m("OG001", 8, 3)], {"OG000": "30"})["status"] == "analysed_n_missing"
    assert G.estimate({**O, "param_type": "LEAST_SQUARES_MEAN"}, GR, [m("OG000", 1, 1), m("OG001", 2, 1)], c)["status"] == "param_type_least_squares_mean"
    assert G.estimate(O, GR, [m("OG000", 10, 4), m("OG001", 8, 3)], c, {"intervention_model": "CROSSOVER"})["status"] == "crossover_design"


def test_ci95_converted_to_sd():
    from scipy import stats
    n = 20
    sd = 4.0
    h = stats.t.ppf(0.975, n - 1) * sd / math.sqrt(n)
    def ci(code, v):
        return {"ctgov_group_code": code, "param_type": "MEAN", "param_value_num": str(v),
                "dispersion_lower_limit": str(v - h), "dispersion_upper_limit": str(v + h)}
    a = G.estimate(O, GR, [m("OG000", 10, sd), m("OG001", 8, sd)], {"OG000": "20", "OG001": "20"})
    b = G.estimate({**O, "dispersion_type": "95% Confidence Interval"}, GR, [ci("OG000", 10), ci("OG001", 8)],
                   {"OG000": "20", "OG001": "20"})
    assert b["status"] == "computed" and b["method"] == "welch_ci95" and abs(a["lower"] - b["lower"]) < 1e-9
    skew = {**ci("OG001", 8), "dispersion_upper_limit": "20"}
    assert G.estimate({**O, "dispersion_type": "95% Confidence Interval"}, GR, [ci("OG000", 10), skew],
                      {"OG000": "20", "OG001": "20"})["status"] == "ci95_asymmetric"
    miss = {**ci("OG001", 8), "dispersion_lower_limit": ""}
    assert G.estimate({**O, "dispersion_type": "95% Confidence Interval"}, GR, [ci("OG000", 10), miss],
                      {"OG000": "20", "OG001": "20"})["status"] == "ci95_limits_missing"


def test_share_counts_only_when_unique():
    c = {"OG000": "40", "OG001": "40"}
    pct = {"param_type": "NUMBER", "dispersion_type": "", "units": "Percentage of participants"}
    row = lambda code, raw: {"ctgov_group_code": code, "param_type": "NUMBER", "param_value": raw, "param_value_num": raw}
    assert G.estimate(pct, GR, [row("OG000", "12.5"), row("OG001", "7.5")], c)["status"] == "computed"   # 5/40, 3/40
    assert G.estimate(pct, GR, [row("OG000", "11"), row("OG001", "7.5")], c)["status"] == "share_count_not_unique"
    big = {"OG000": "1000", "OG001": "1000"}
    assert G.estimate(pct, GR, [row("OG000", "12"), row("OG001", "7")], big)["status"] == "share_count_not_unique"
    prop = {**pct, "units": "Proportion of participants"}
    r = G.estimate(prop, GR, [row("OG000", "0.125"), row("OG001", "0.075")], c)
    assert r["status"] == "computed" and [g["count"] for g in r["groups"]] == [5, 3]
    num = {**pct, "units": "Number of participants"}
    assert G.estimate(num, GR, [row("OG000", "5"), row("OG001", "3")], c)["metric"] == "risk_difference"


def test_geometric_mean_ratio_only_with_log_symmetric_ci():
    import math
    og = {"param_type": "GEOMETRIC_MEAN", "dispersion_type": "95% Confidence Interval", "units": "titre"}

    def g(code, x, lo, hi):
        return {"ctgov_group_code": code, "param_type": "GEOMETRIC_MEAN", "param_value_num": str(x),
                "dispersion_lower_limit": str(lo), "dispersion_upper_limit": str(hi)}
    n = {"OG000": "30", "OG001": "30"}
    r = G.estimate(og, GR, [g("OG000", 200, 100, 400), g("OG001", 100, 50, 200)], n)
    assert r["status"] == "computed" and r["metric"] == "ratio_of_geometric_means" and abs(r["value"] - 2) < 1e-9
    assert r["lower"] < 2 < r["upper"] and abs(math.log(r["lower"]) + math.log(r["upper"]) - 2 * math.log(2)) < 1e-9
    asym = G.estimate(og, GR, [g("OG000", 200, 150, 250), g("OG001", 100, 50, 200)], n)
    assert asym["status"] == "geo_ci95_not_log_symmetric"
    gcv = G.estimate({**og, "dispersion_type": "Geometric Coefficient of Variation"}, GR,
                     [g("OG000", 200, 100, 400), g("OG001", 100, 50, 200)], n)
    assert gcv["status"] == "geometric_dispersion_geometric_coefficient_of_variation"
