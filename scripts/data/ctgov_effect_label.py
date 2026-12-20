"""Three-class outcome label (effect / informative null / insufficient, or no_basis) for registry estimates that passed
the dated-plan funnel. Rule: specs/data/ctgov-effect-label-2026-12-16.yaml (draft margins). No model calls.

    python -m scripts.data.ctgov_effect_label --decisions ctgov-funnel-decisions-v4.jsonl.gz \
        --om om.jsonl --out labels.jsonl --summary labels-summary.json

--om: one JSON line per trial, {"nct_id", "om": <API v2 study with resultsSection.outcomeMeasuresModule>}.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import itertools
import json
import math
import re
from pathlib import Path

MARGINS = {"ratio": (0.8, 1.25), "risk_difference": 0.05, "mean_difference": 0.2}
SENSITIVITY = {"ratio": [(0.9, 1 / 0.9), (0.7, 1 / 0.7)], "risk_difference": [0.02, 0.10], "mean_difference": [0.1, 0.3]}
MEAN_PARAMS = {"MEAN", "LEAST_SQUARES_MEAN", "GEOMETRIC_MEAN"}
RATIO_RE = re.compile(r"ratio|hazard|\b(hr|or|rr|irr|gmr)\b", re.I)
RD_RE = re.compile(r"risk[_ ]difference|\brd\b|difference in (the )?(\w+ ){0,2}(proportion|percentage|rate)s?|proportion difference|"
                   r"percent(age)? difference", re.I)
MD_RE = re.compile(r"mean[_ ]difference|difference in (least[ -]squares?|ls|estimated|adjusted|marginal)? ?means?|ls mean",
                   re.I)
GENERIC_RE = re.compile(r"^(treatment )?(difference|contrast)$|^treatment contrast$|^difference$", re.I)
PROPORTION_PARAMS = {"COUNT_OF_PARTICIPANTS"}
SMD_RE = re.compile(r"cohen'?s? d|hedges'? ?g|standardi[sz]ed mean difference|^effect size$|\bsmd\b", re.I)


def read_jsonl(p: Path) -> list[dict]:
    op = gzip.open if str(p).endswith(".gz") else open
    with op(p, "rt", encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def fnum(x) -> float | None:
    try:
        v = float(str(x).replace(",", ""))
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def family(metric: str, om: dict | None) -> str | None:
    m = metric or ""
    if SMD_RE.search(m.strip()):
        return "smd"
    if RATIO_RE.search(m) and "differ" not in m.lower():
        return "ratio"
    if RD_RE.search(m):
        return "risk_difference"
    if MD_RE.search(m):
        return "mean_difference"
    if GENERIC_RE.search(m.strip()) and om is not None:   # generic name: the measure's own type decides
        unit = (om.get("unitOfMeasure") or "").lower()
        if om.get("paramType") in MEAN_PARAMS and "percent" not in unit:
            return "mean_difference"
        if om.get("paramType") in PROPORTION_PARAMS or "percent" in unit or "proportion" in unit:
            return "risk_difference"
    return None


def locate(locator: str | None) -> tuple[int | None, int | None]:
    if not locator:
        return None, None
    a = re.search(r"outcomeMeasures/(\d+)", locator)
    b = re.search(r"analyses/(\d+)", locator)
    return (int(a.group(1)) if a else None), (int(b.group(1)) if b else None)


def group_n(om: dict, cls: dict | None = None) -> dict[str, float]:
    for src in ((cls or {}).get("denoms"), om.get("denoms")):
        for d in src or []:
            if (d.get("units") or "Participants").lower().startswith("participant"):
                out = {c["groupId"]: fnum(c.get("value")) for c in d.get("counts") or []}
                return {k: v for k, v in out.items() if v}
    return {}


def cells(om: dict):
    """(class, groupId -> measurement) for every class/category of the measure."""
    for cl in om.get("classes") or []:
        for cat in cl.get("categories") or []:
            yield cl, {m["groupId"]: m for m in cat.get("measurements") or [] if m.get("groupId")}


def sd_of(m: dict, n: float | None, kind: str) -> float | None:
    spread, lo, up = fnum(m.get("spread")), fnum(m.get("lowerLimit")), fnum(m.get("upperLimit"))
    k = (kind or "").lower()
    if k.startswith("standard deviation") and spread:
        return spread
    if k.startswith("standard error") and spread and n:
        return spread * math.sqrt(n)
    if k.startswith("95%") and lo is not None and up is not None and n:
        return (up - lo) / (2 * 1.96) * math.sqrt(n)
    return None


def proportion(m: dict, n: float | None, om: dict) -> float | None:
    v = fnum(m.get("value"))
    if v is None:
        return None
    unit = (om.get("unitOfMeasure") or "").lower()
    if om.get("paramType") == "COUNT_OF_PARTICIPANTS" and n:
        return v / n
    if "percent" in unit or "%" in unit:
        return v / 100
    if "proportion" in unit and 0 <= v <= 1:
        return v
    return None


def reproducing_pairs(om: dict, value: float, fam: str, tol: float = 0.011):
    """Group pairs (and class) whose posted values reproduce the estimate: difference of means or of proportions."""
    hits = []
    for cl, row in cells(om):
        n = group_n(om, cl)
        for a, b in itertools.permutations(row, 2):
            if fam == "mean_difference":
                va, vb = fnum(row[a].get("value")), fnum(row[b].get("value"))
            else:
                va, vb = proportion(row[a], n.get(a), om), proportion(row[b], n.get(b), om)
            if va is None or vb is None:
                continue
            for scale in ((1.0,) if fam == "mean_difference" else (1.0, 100.0)):
                if abs((va - vb) * scale - value) <= tol * max(1.0, abs(value)):
                    hits.append({"groups": [a, b], "class": cl, "row": row, "n": n, "scale": scale})
    return hits


def standardise_md(e: dict, om: dict | None, an: dict | None) -> tuple[float | None, str]:
    """Pooled SD of the two compared groups and where it came from."""
    if om is None:
        return None, "no_outcome_measure"
    value, lo, up = e["value"], e["lower"], e["upper"]
    pair, row, n = None, None, group_n(om)
    if an and len(an.get("groupIds") or []) == 2:
        pair = an["groupIds"]
        rows = [r for _, r in cells(om) if all(g in r for g in pair)]
        row = rows[0] if len(rows) == 1 else None
    else:
        hits = reproducing_pairs(om, value, "mean_difference")
        keys = {(tuple(sorted(h["groups"])), id(h["class"])) for h in hits}
        if len(keys) == 1:
            pair, row, n = hits[0]["groups"], hits[0]["row"], hits[0]["n"] or n
    if pair and row:
        sds = [sd_of(row[g], n.get(g), om.get("dispersionType")) for g in pair]
        ns = [n.get(g) for g in pair]
        if all(sds) and all(ns) and min(ns) > 1:
            pooled = math.sqrt(((ns[0] - 1) * sds[0] ** 2 + (ns[1] - 1) * sds[1] ** 2) / (ns[0] + ns[1] - 2))
            if pooled > 0:
                return pooled, "group_dispersion"
    ns = [n.get(g) for g in pair] if pair else []
    if not (len(ns) == 2 and all(ns)) and len(n) == 2:
        ns = list(n.values())   # two groups only: their sizes are the compared ones
    if len(ns) == 2 and all(ns):
        k = math.sqrt(1 / ns[0] + 1 / ns[1])
        dk = (an or {}).get("dispersionType") or ""
        dv = fnum((an or {}).get("dispersionValue"))
        if dv and "standard error" in dk.lower():
            return dv / k, "analysis_standard_error"
        z = z_of(an)
        se = (up - lo) / (2 * z)
        if se > 0:
            return se / k, "ci_back_calculation"
    return None, "no_dispersion_or_group_sizes"


def z_of(an: dict | None) -> float:
    pct = fnum((an or {}).get("ciPctValue")) or 95.0
    sides = str((an or {}).get("ciNumSides") or "TWO_SIDED").upper()
    table = {90.0: 1.6449, 95.0: 1.96, 97.5: 2.2414, 99.0: 2.5758, 80.0: 1.2816}
    z = table.get(pct, 1.96)
    if sides.startswith("ONE"):
        z = table.get(100 - 2 * (100 - pct), z)
    return z


def rd_scale(e: dict, om: dict | None, an: dict | None) -> tuple[float | None, str]:
    """Divisor bringing a risk difference to the proportion scale."""
    if e.get("pool", "").startswith("group") or e.get("metric") == "risk_difference":
        return 1.0, "computed_proportion"
    if any(abs(x) > 1 for x in (e["value"], e["lower"], e["upper"])):
        return 100.0, "percent_bound_above_1"
    if om is not None:
        hits = reproducing_pairs(om, e["value"], "risk_difference")
        scales = {h["scale"] for h in hits}
        if len(scales) == 1:
            return scales.pop(), "group_proportions"
    return None, "ambiguous_units"


def classify(lo: float, up: float, no_effect: float, margin) -> str:
    """Label on the standardised scale; margin is (low, high) around no_effect."""
    m_lo, m_hi = margin
    excludes = lo > no_effect or up < no_effect
    inside = lo >= m_lo and up <= m_hi
    if excludes:
        return "effect_below_margin" if inside else "effect"
    return "informative_null" if inside else "insufficient"


def label(e: dict, om: dict | None, margins=MARGINS) -> dict:
    value, lo, up = e["value"], e["lower"], e["upper"]
    if lo > up:
        lo, up = up, lo
    fam = family(e.get("metric") or "", om)
    _, ai = locate(e.get("locator"))
    an = (om.get("analyses") or [])[ai] if om is not None and ai is not None and ai < len(om.get("analyses") or []) else None
    out = {"family": fam, "value": value, "lower": lo, "upper": up, "ci_pct": fnum((an or {}).get("ciPctValue")) or 95.0,
           "non_inferiority": (an or {}).get("nonInferiorityType")}
    null = 1.0 if fam == "ratio" else 0.0
    out["sign"] = "above_null" if lo > null else ("below_null" if up < null else "includes_null")
    if fam is None:
        out.update(scale_basis="unknown_metric_family")
    elif fam == "ratio":
        if lo <= 0:
            out.update(scale_basis="nonpositive_ratio_bound", family=fam)
        else:
            out.update(std_lower=lo, std_upper=up, scale_basis="ratio", no_effect=1.0)
    elif fam == "risk_difference":
        div, basis = rd_scale(e, om, an)
        out["scale_basis"] = basis
        if div:
            out.update(std_lower=lo / div, std_upper=up / div, no_effect=0.0)
    elif fam == "smd":
        out.update(std_lower=lo, std_upper=up, scale_basis="already_standardised", no_effect=0.0)
    else:
        sd, basis = standardise_md(e, om, an)
        out["scale_basis"] = basis
        if sd:
            out.update(pooled_sd=sd, std_lower=lo / sd, std_upper=up / sd, no_effect=0.0)
    if "std_lower" not in out:
        out["label"] = ("effect" if out["sign"] != "includes_null" else "no_basis")
        out["sensitivity"] = {}
        return out

    key = "mean_difference" if fam == "smd" else fam

    def marg(m):
        return m if key == "ratio" else (-m, m)
    out["label"] = classify(out["std_lower"], out["std_upper"], out["no_effect"], marg(margins[key]))
    out["sensitivity"] = {str(m): classify(out["std_lower"], out["std_upper"], out["no_effect"], marg(m))
                          for m in SENSITIVITY[key]}
    return out


def chosen_estimate(rec: dict) -> dict | None:
    for s in rec.get("steps") or []:
        if s.get("step") == "estimate_data" and s.get("result") == "pass":
            ev = s.get("evidence") or {}
            return {k: ev.get(k) for k in ("metric", "value", "lower", "upper", "pool", "locator", "n_checkable")}
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--decisions", type=Path, required=True)
    ap.add_argument("--om", type=Path, required=True)
    ap.add_argument("--decision", default="ready_for_model_acceptance")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--summary", type=Path, required=True)
    a = ap.parse_args()
    OM = {}
    for r in read_jsonl(a.om):
        if not r.get("error"):
            OM[r["nct_id"]] = (((r.get("om") or {}).get("resultsSection") or {}).get("outcomeMeasuresModule") or {}).get(
                "outcomeMeasures") or []
    n = collections.Counter()
    by = collections.defaultdict(collections.Counter)
    with open(a.out, "w", encoding="utf-8") as f:
        for rec in read_jsonl(a.decisions):
            if rec.get("decision") != a.decision:
                continue
            e = chosen_estimate(rec)
            if not e:
                n["no_estimate_step"] += 1
                continue
            oms = OM.get(rec["nct_id"])
            oi, _ = locate(e.get("locator"))
            om = oms[oi] if oms and oi is not None and oi < len(oms) else None
            res = {"nct_id": rec["nct_id"], "pool": e["pool"], "metric": e["metric"], "n_checkable": e.get("n_checkable"),
                   "om_found": om is not None, **label(e, om)}
            f.write(json.dumps(res, ensure_ascii=False) + "\n")
            n[res["label"]] += 1
            by["family"][f"{res['family']}|{res['label']}"] += 1
            by["scale_basis"][res.get("scale_basis")] += 1
            for m, lab in res["sensitivity"].items():
                by[f"sensitivity|{res['family']}|{m}"][lab] += 1
    summary = {"rule": "ctgov-effect-label draft-1 2026-12-16", "margins": {k: v for k, v in MARGINS.items()},
               "labels": dict(n.most_common()), **{k: dict(v.most_common()) for k, v in sorted(by.items())}}
    a.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps(summary["labels"]))


if __name__ == "__main__":
    main()
