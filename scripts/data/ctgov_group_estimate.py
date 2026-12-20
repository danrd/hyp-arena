"""Between-group estimates computed from the posted group table of a primary outcome, only where nothing is chosen.

    python -m scripts.data.ctgov_group_estimate --tables DIR --ncts ncts.txt [--meta aact-meta.jsonl.gz] --out est.jsonl.gz

DIR holds AACT results tables as jsonl.gz, first row {"header": [...]}, then {"v": [...], "ok": bool} per table row
(outcomes, result_groups, outcome_measurements, outcome_counts). The same formulas as the earlier group-table pools:
  mean_difference  MEAN with Standard Deviation (or Standard Error, SD = SE * sqrt(n); or a symmetric 95% CI per group,
                   SD = sqrt(n) * width / (2 t(0.975, n-1)), Cochrane Handbook 6.5.2.2), Welch interval (t quantile with
                   Welch-Satterthwaite df), value = first group (OG000) minus second;
  risk_difference  COUNT_OF_PARTICIPANTS (or NUMBER counted in participants: whole numbers, at most n), Newcombe hybrid
                   score interval (Wilson bounds per group), value = first minus second; or NUMBER posted as a
                   percentage / proportion of participants when the count behind it is unique (the only whole count
                   whose share, rounded to the posted decimals, gives the posted value with the analysed n);
  ratio_of_geometric_means  GEOMETRIC_MEAN with a 95% CI per group that is symmetric on the log scale (log half-widths
                   within 10% of each other: the symmetry itself shows the CI was computed on logs), SD of the logs =
                   sqrt(n) * (ln upper - ln lower) / (2 t(0.975, n-1)), Welch interval on the logs, back-transformed;
                   value = first group (OG000) over second. Geometric CV and other dispersions are left out: whether
                   they follow the standard definition cannot be checked from the record.
Computed only when the outcome is unambiguous: exactly two result groups, exactly one measurement row per group (no
categories, classes or time points to pick from), the analysed n of both groups posted and >= 2, and the plan is not a
crossover (design from --meta, the AACT plan version). Anything else gets a reason and no number; nothing is guessed:
LS means, other geometric means, medians and ratios need the model or the raw data and are left out.
The result is a draft estimate: it still has to pass the date gate, the plan version, the estimate data and the
group mapping of ctgov_funnel like every other estimate.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import math
import re
from pathlib import Path

from scripts.data.ctgov_aact_versions import clean

Z = 1.959963984540054
COUNT_UNITS = re.compile(r"^\s*(number of )?(participants?|patients?|subjects?|people|persons?|women|men|children|infants)\s*$", re.I)
SHARE_UNITS = re.compile(r"^\s*(percentage|percent|%|proportion)( of)? (participants?|patients?|subjects?|responders?)\s*$", re.I)


def count_from_share(raw, value: float, n: float, scale: float) -> int | None:
    """The whole number of participants behind a posted share (scale 100 for percent, 1 for a fraction): the count
    whose share, rounded to the posted number of decimals, gives the posted value; None when no count or more than
    one count does (the denominator is then not the analysed n, or the precision is too low to tell)."""
    txt = str(raw if raw not in (None, "") else value)
    dec = len(txt.split(".")[1]) if "." in txt else 0
    hits = [k for k in range(int(n) + 1) if round(k / n * scale, dec) == round(value, dec)]
    return hits[0] if len(hits) == 1 else None


def t_quantile(df: float) -> float:
    from scipy import stats
    return float(stats.t.ppf(0.975, df))


def welch(m1, s1, n1, m2, s2, n2) -> tuple[float, float, float]:
    v1, v2 = s1 * s1 / n1, s2 * s2 / n2
    se = math.sqrt(v1 + v2)
    d = m1 - m2
    if se == 0:
        raise ValueError("zero_variance")
    df = (v1 + v2) ** 2 / (v1 * v1 / (n1 - 1) + v2 * v2 / (n2 - 1))
    h = t_quantile(df) * se
    return d, d - h, d + h


def wilson(x, n) -> tuple[float, float]:
    p = x / n
    den = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / den
    h = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / den
    return c - h, c + h


def newcombe(x1, n1, x2, n2) -> tuple[float, float, float]:
    p1, p2 = x1 / n1, x2 / n2
    l1, u1 = wilson(x1, n1)
    l2, u2 = wilson(x2, n2)
    d = p1 - p2
    return d, d - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2), d + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)


def _f(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def sd_from_ci95(m: float, row: dict, n: float) -> tuple[float | None, str | None]:
    """SD of a group mean from its posted 95% CI: SD = sqrt(n) * (upper - lower) / (2 * t(0.975, n - 1)) (Cochrane
    Handbook 6.5.2.2). Only a CI symmetric around the mean (half-widths within 10% of each other): an asymmetric one
    is on another scale (log, geometric) and is left out."""
    lo, hi = _f(row.get("dispersion_lower_limit")), _f(row.get("dispersion_upper_limit"))
    if lo is None or hi is None:
        return None, "ci95_limits_missing"
    if not lo <= m <= hi or hi <= lo:
        return None, "ci95_not_around_mean"
    a, b = m - lo, hi - m
    if abs(a - b) > 0.1 * max(a, b):
        return None, "ci95_asymmetric"
    from scipy import stats
    return math.sqrt(n) * (hi - lo) / (2 * float(stats.t.ppf(0.975, n - 1))), None


def log_sd_from_ci95(m: float, row: dict, n: float) -> tuple[float | None, str | None]:
    """SD of the logs from a geometric mean's posted 95% CI, only when the CI is symmetric on the log scale."""
    lo, hi = _f(row.get("dispersion_lower_limit")), _f(row.get("dispersion_upper_limit"))
    if lo is None or hi is None:
        return None, "geo_ci95_limits_missing"
    if not (0 < lo < m < hi):
        return None, "geo_ci95_not_around_mean"
    a, b = math.log(m) - math.log(lo), math.log(hi) - math.log(m)
    if abs(a - b) > 0.1 * max(a, b):
        return None, "geo_ci95_not_log_symmetric"
    from scipy import stats
    return math.sqrt(n) * (math.log(hi) - math.log(lo)) / (2 * float(stats.t.ppf(0.975, n - 1))), None


def estimate(outcome: dict, groups: list[dict], meas: list[dict], counts: dict, design: dict | None = None) -> dict:
    """outcome: AACT outcomes row; groups: its result_groups rows; meas: its outcome_measurements rows;
    counts: group code -> analysed n (scope Measure). Returns {status, ...}: status "computed" or the reason."""
    if design and (design.get("intervention_model") or "").upper().startswith("CROSSOVER"):
        return {"status": "crossover_design"}
    codes = sorted({g["ctgov_group_code"] for g in groups})
    if len(codes) != 2:
        return {"status": f"groups_{min(len(codes), 3)}{'_or_more' if len(codes) >= 3 else ''}"}
    by = collections.defaultdict(list)
    for m in meas:
        by[m["ctgov_group_code"]].append(m)
    if any(len(by[c]) != 1 for c in codes):
        return {"status": "several_rows_per_group" if all(by[c] for c in codes) else "group_without_value"}
    a, b = by[codes[0]][0], by[codes[1]][0]
    n1, n2 = _f(counts.get(codes[0])), _f(counts.get(codes[1]))
    if n1 is None or n2 is None or n1 < 2 or n2 < 2:
        return {"status": "analysed_n_missing"}
    pt = (outcome.get("param_type") or a.get("param_type") or "").upper()
    disp = (outcome.get("dispersion_type") or a.get("dispersion_type") or "").strip().lower()
    x1, x2 = _f(a.get("param_value_num") or a.get("param_value")), _f(b.get("param_value_num") or b.get("param_value"))
    if x1 is None or x2 is None:
        return {"status": "value_not_numeric"}
    title = {g["ctgov_group_code"]: clean(g.get("title")) for g in groups}
    desc = {g["ctgov_group_code"]: clean(g.get("description")) for g in groups}
    base = {"groups": [{"code": c, "title": title.get(c), "description": desc.get(c), "n": n, "value": x}
                       for c, n, x in ((codes[0], n1, x1), (codes[1], n2, x2))], "param_type": pt}
    if pt == "MEAN":
        s1, s2 = _f(a.get("dispersion_value_num") or a.get("dispersion_value")), _f(b.get("dispersion_value_num") or b.get("dispersion_value"))
        if disp == "standard deviation":
            how = "welch_sd"
        elif disp == "standard error":
            how = "welch_se"
            s1, s2 = (s1 * math.sqrt(n1) if s1 is not None else None), (s2 * math.sqrt(n2) if s2 is not None else None)
        elif disp == "95% confidence interval":
            how = "welch_ci95"
            s1, why1 = sd_from_ci95(x1, a, n1)
            s2, why2 = sd_from_ci95(x2, b, n2)
            if why1 or why2:
                return {"status": why1 or why2}
        else:
            return {"status": f"mean_dispersion_{disp.replace(' ', '_') or 'missing'}"}
        if s1 is None or s2 is None or s1 < 0 or s2 < 0:
            return {"status": "dispersion_not_numeric"}
        try:
            v, lo, hi = welch(x1, s1, n1, x2, s2, n2)
        except (ValueError, ZeroDivisionError):
            return {"status": "zero_variance"}
        return {"status": "computed", "metric": "mean_difference", "value": v, "lower": lo, "upper": hi, "method": how,
                "units": clean(outcome.get("units")), **base}
    if pt == "GEOMETRIC_MEAN":
        if disp != "95% confidence interval":
            return {"status": f"geometric_dispersion_{disp.replace(' ', '_') or 'missing'}"}
        s1, why1 = log_sd_from_ci95(x1, a, n1)
        s2, why2 = log_sd_from_ci95(x2, b, n2)
        if why1 or why2:
            return {"status": why1 or why2}
        try:
            v, lo, hi = welch(math.log(x1), s1, n1, math.log(x2), s2, n2)
        except (ValueError, ZeroDivisionError):
            return {"status": "zero_variance"}
        return {"status": "computed", "metric": "ratio_of_geometric_means", "value": math.exp(v), "lower": math.exp(lo),
                "upper": math.exp(hi), "method": "welch_log_ci95", "units": clean(outcome.get("units")), **base}
    units = outcome.get("units") or ""
    if pt == "NUMBER" and SHARE_UNITS.match(units) and n1.is_integer() and n2.is_integer():
        fraction = units.strip().lower().startswith("proportion") and max(x1, x2) <= 1
        scale = 1.0 if fraction else 100.0
        if not (0 <= x1 <= scale and 0 <= x2 <= scale):
            return {"status": "share_out_of_range"}
        k1 = count_from_share(a.get("param_value"), x1, n1, scale)
        k2 = count_from_share(b.get("param_value"), x2, n2, scale)
        if k1 is None or k2 is None:
            return {"status": "share_count_not_unique"}
        v, lo, hi = newcombe(k1, n1, k2, n2)
        base["groups"][0]["count"], base["groups"][1]["count"] = k1, k2
        return {"status": "computed", "metric": "risk_difference", "value": v, "lower": lo, "upper": hi,
                "method": "newcombe_hybrid_score_from_share", "units": clean(units), **base}
    counted = pt == "COUNT_OF_PARTICIPANTS" or (pt == "NUMBER" and COUNT_UNITS.match(units))
    if counted:
        if not (x1.is_integer() and x2.is_integer()) or not (0 <= x1 <= n1 and 0 <= x2 <= n2):
            return {"status": "count_not_within_n"}
        v, lo, hi = newcombe(x1, n1, x2, n2)
        return {"status": "computed", "metric": "risk_difference", "value": v, "lower": lo, "upper": hi,
                "method": "newcombe_hybrid_score", "units": clean(outcome.get("units")), **base}
    return {"status": f"param_type_{pt.lower() or 'missing'}"}


def read_table(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        head = json.loads(next(f))["header"]
        for line in f:
            r = json.loads(line)
            yield dict(zip(head, r["v"])) if r.get("ok") else {"_ambiguous": True, "nct_id": r["v"][1] if len(r["v"]) > 1 else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tables", type=Path, required=True)
    ap.add_argument("--ncts", type=Path, required=True)
    ap.add_argument("--meta", type=Path, action="append", default=[], help="plan versions (design of the latest one used)")
    ap.add_argument("--out", type=Path, required=True)
    x = ap.parse_args(argv)
    want = set(x.ncts.read_text().split())
    design = {}
    for p in x.meta:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            for line in f:
                m = json.loads(line)
                if m["nct_id"] in want and m.get("design") and m.get("public_date", "") >= design.get(m["nct_id"], ({}, ""))[1]:
                    design[m["nct_id"]] = (m["design"], m.get("public_date", ""))
    amb = set()
    prim = {}
    for o in read_table(x.tables / "outcomes.jsonl.gz"):
        if o.get("_ambiguous"):
            amb.add(o["nct_id"])
        elif o["nct_id"] in want and (o.get("outcome_type") or "").upper() == "PRIMARY":
            prim[o["id"]] = o
    groups, meas, counts = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(dict)
    for g in read_table(x.tables / "result_groups.jsonl.gz"):
        if g.get("_ambiguous"):
            amb.add(g["nct_id"])
        elif g.get("outcome_id") in prim:
            groups[g["outcome_id"]].append(g)
    for m in read_table(x.tables / "outcome_measurements.jsonl.gz"):
        if m.get("_ambiguous"):
            amb.add(m["nct_id"])
        elif m.get("outcome_id") in prim:
            meas[m["outcome_id"]].append(m)
    for c in read_table(x.tables / "outcome_counts.jsonl.gz"):
        if c.get("_ambiguous"):
            amb.add(c["nct_id"])
        elif c.get("outcome_id") in prim and (c.get("scope") or "").lower() == "measure":
            counts[c["outcome_id"]][c["ctgov_group_code"]] = c.get("count")
    stats = collections.Counter()
    with gzip.open(x.out, "wt", encoding="utf-8") as f:
        for oid, o in sorted(prim.items(), key=lambda kv: (kv[1]["nct_id"], int(kv[0]))):
            n = o["nct_id"]
            r = ({"status": "ambiguous_table_row"} if n in amb else
                 estimate(o, groups[oid], meas[oid], counts[oid], (design.get(n) or ({}, ""))[0]))
            stats[r["status"]] += 1
            f.write(json.dumps({"nct_id": n, "aact_outcome_id": oid, "outcome": clean(o.get("title")), "timeframe": clean(o.get("time_frame")),
                                **r}, ensure_ascii=False) + "\n")
    print(json.dumps(dict(stats.most_common())))


if __name__ == "__main__":
    main()
