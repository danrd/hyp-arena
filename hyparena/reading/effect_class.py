"""Effect class by code from the verbatim effect phrase (user decision 2026-11-04, option A; archive/docs/spec/method-v3.md, section 2).

The extractor decides only whether the finding closest to the claim is a null result ("none") and copies the phrase with the
effect size; the class is computed here, so that "small", "medium" and "large" mean the same thing in every record:

- a risk, hazard or rate ratio (RR, HR, IRR): >= 2 or <= 0.5 large; >= 1.33 or <= 0.75 medium; otherwise small. An odds ratio
  (OR) or an n-fold change ("8-fold"): >= 3 large; >= 1.89 or <= 0.53 medium; otherwise small;
- standardised difference (Cohen's d, Hedges' g, SMD, "effect size"): >= 0.7 large; >= 0.35 medium; otherwise small (absolute
  value). Since 2026-11-16 the line of "medium" is the median effect of trials in gerontology and rehabilitation (0.3-0.4), not
  Cohen's convention of 0.5 (specs/scoring/effect-phrase-2026-11-15.yaml, argon_pack27);
- a relative change in percent ("+9.3%", "reduced by 35%") without its variability: "unclear" since 2026-11-16 (the same
  percent is a large or a negligible effect by the measure's variation; specs/scoring/effect-phrase-2026-11-15.yaml). Before
  that: > 20 large, >= 5 medium, otherwise small (the switch PERCENT);
- the authors' own word for the size ("small", "modest", "slight" / "moderate" / "large", "substantial", "marked"): that size;
- anything else (raw units such as "+2.4 kg" or "58±11 m", test statistics, p values only): "unclear".

The first kind that matches decides. Thresholds for ratios and d are the usual conventions.
"""
from __future__ import annotations

import re

CLASSES = ("none", "small", "medium", "large", "unclear")
SMD_MEDIUM, SMD_LARGE = 0.35, 0.70      # before 2026-11-16: 0.5 and 0.8
# Since 2026-11-16 (before: 1.25 and 2 for every ratio). A risk, hazard or rate ratio: GRADE's appreciable effect (0.75 or
# 1.33) and large effect (2). An odds ratio or an n-fold change: the ratio whose conversion ln(ratio) * sqrt(3) / pi gives the
# medium standardised difference 0.35 (1.89), and 3.
RISK_RATIO, ODDS_RATIO = (1.33, 2.0), (1.89, 3.0)


def is_risk_ratio(matched: str) -> bool:
    """The matched ratio phrase names a risk, hazard or rate ratio (not an odds ratio)."""
    return bool(re.match(r"(?i)\s*(risk|relative|hazard|rate|a?RR|a?HR|IRR)", matched))
_NUM = r"(-?(?:\d+(?:\.\d+)?|\.\d+))"            # 2026-11-07: also ".67" (no leading zero)
_RATIO = re.compile(r"\b(?:odds ratio|risk ratio|relative risk|hazard ratio|rate ratio|OR|aOR|RR|aRR|HR|aHR|IRR)\b"
                    r"\s*(?:\[[^\]]*\]|\([^)]*\))?\s*,?\s*(?:=|:|of|was|is)?\s*" + _NUM, re.I)      # 2026-11-08: "hazard ratio [HR], 0.82"
_FOLD = re.compile(r"(\d+(?:\.\d+)?)\s*-?\s*fold\b", re.I)
_SMD = re.compile(r"(?:\bCohen'?s\s+d|\bHedges'?\s+g|\bSMD\b|\beffect size\b|\bd\b|\bg\b)\s*(?:=|:|of|was)?\s*" + _NUM
                  # 2026-11-07: also the number before the name, "- 1.20 standardised mean difference (SMD)"
                  + r"|(-?\s?\d+(?:\.\d+)?)\s*(?:\(|\[)?\s*(?:standardi[sz]ed mean difference|SMD)\b", re.I)
_PCT_WORD = r"(?:increases?|increased|decreases?|decreased|reduction|reduced|higher|lower|improvements?|improved|gain|loss|rise|drop|change)"
_P = r"\s*(?:(?:±|\+/-|\+-)\s*\d+(?:\.\d+)?\s*)?(?:%|percent\b|per cent\b)"      # "12%", "12 percent", "113 +/- 8 percent"
_PCT = re.compile(r"([+-]?\d+(?:\.\d+)?)" + _P + r"\s*" + _PCT_WORD
                  + r"|" + _PCT_WORD + r"\s+(?:of|by)\s+(?:about\s+|approximately\s+|nearly\s+|~)?([+-]?\d+(?:\.\d+)?)" + _P
                  + r"|\bby\s+(?:about\s+|approximately\s+|nearly\s+|~)?(\d+(?:\.\d+)?)" + _P
                  + r"|(?:^|\s|\()([+-]\d+(?:\.\d+)?)" + _P
                  # 2026-11-08: "Mean Δ% = 40.4%", "ΔEG/CG: 29.67%", "increases from baseline of 21%"
                  + r"|Δ[^0-9]{0,12}?(\d+(?:\.\d+)?)" + _P
                  + r"|" + _PCT_WORD + r"\s+from baseline\s+of\s+(\d+(?:\.\d+)?)" + _P, re.I)
_WORDS = (("large", r"\b(?:large|substantial|marked|strong)\b"), ("medium", r"\b(?:moderate|medium)\b"),
          ("small", r"\b(?:small|modest|slight|minor)\b"))


# Variant switches of specs/scoring/effect-phrase-2026-11-15.yaml (argon_pack27); the defaults are the method.
PERCENT = False         # since 2026-11-16 a percent change without its variability is "unclear" (pack 27, T3); True: the thresholds 5 and 20 used before
MCID = True             # since 2026-11-16 a raw difference that reaches the measure's minimal clinically important difference counts as medium (T5)
# measure -> (pattern in the quote or phrase, pattern of the number with its unit in the phrase, the MCID); pack 27, T5
# measure -> (its words in the quote, the measure's name or the phrase; the number with its unit; the MCID). Published
# anchor-based values in older adults (Argon pack 27, T5: Perera 2006, Kwon 2009 and later; where a range is given, its middle).
_PTS = r"([+-]?\d+(?:\.\d+)?)\s*-?\s*points?\b"
_SEC = r"([+-]?\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds)\b"
_MCIDS = (("SPPB", r"SPPB|short physical performance", _PTS, 0.5),
          ("gait speed", r"gait speed|walking speed", r"([+-]?\d+(?:\.\d+)?)\s*m/s", 0.05),
          ("6-minute walk", r"6[- ]?min|six[- ]minute|6MW", r"([+-]?\d+(?:\.\d+)?)\s*(?:m|meters|metres)\b", 20.0),
          ("400-metre walk", r"400[- ]?m", _SEC, 20.0),
          ("timed up and go", r"timed up|\bTUG\b", _SEC, 1.0),
          ("chair rise", r"chair (rise|stand)|sit[- ]to[- ]stand|5STS", _SEC, 1.7),
          ("grip", r"grip", r"([+-]?\d+(?:\.\d+)?)\s*kg", 5.0),
          ("MMSE", r"MMSE|mini[- ]mental", _PTS, 2.0),
          ("MoCA", r"MoCA|montreal cognitive", _PTS, 1.5))
_MCID_UNITS = {"SPPB": "point", "MMSE": "point", "MoCA": "point", "gait speed": "m/s", "6-minute walk": "m", "400-metre walk": "s",
               "timed up and go": "s", "chair rise": "s", "grip": "kg"}


def mcid_from_numbers(numbers: dict, measure: str) -> bool | None:
    """Reader v19 fields: whether the stated difference (or the two groups' values) reaches the MCID of the named measure;
    None when the measure is not in the table, the unit is another one, or there is no difference."""
    if not MCID or not measure or not numbers:
        return None
    g = {k: _f(v) for k, v in numbers.items() if k in NUMBER_KEYS}
    diff = g.get("difference")
    if diff is None:
        pair = next(((a, b) for a, b in (("intervention", "control"), ("after", "before")) if g.get(a) is not None and g.get(b) is not None), None)
        diff = g[pair[0]] - g[pair[1]] if pair else None
    unit = str(numbers.get("unit") or "").lower().strip()
    for name, rx, _number, mcid in _MCIDS:
        if re.search(rx, measure, re.I):
            want = _MCID_UNITS[name]
            ok = unit.startswith(want) or (want == "s" and unit.startswith("sec")) or (want == "m" and unit in ("m", "meters", "metres"))
            return abs(diff) >= mcid if diff is not None and ok else None
    return None


def mcid_reached(phrase: str, quote: str = "") -> bool | None:
    """With MCID on: whether the one raw difference of the phrase reaches the MCID of the measure the quote names; None when
    the measure is not one of the table's, or the phrase holds no single number with the measure's unit."""
    if not MCID or not phrase:
        return None
    p = phrase.replace("−", "-")
    if len(re.findall(r"\d+(?:\.\d+)?", p)) != 1:
        return None
    for _name, measure, number, mcid in _MCIDS:
        if re.search(measure, quote + " " + p, re.I):
            m = re.search(number, p)
            return abs(float(m.group(1))) >= mcid if m else None
    return None


def class_from_percent(phrase: str) -> bool:
    """The phrase is one whose class the percent thresholds decided (no ratio, n-fold or standardised difference before it)."""
    p = (phrase or "").replace("−", "-")
    return bool(p) and not (_RATIO.search(p) or _FOLD.search(p) or _SMD.search(p)) and bool(_PCT.search(p))


def from_phrase(phrase: str) -> str:
    """The class of a verbatim effect phrase, or "unclear" when its kind is not one of the rules."""
    p = (phrase or "").replace("−", "-")
    m = _RATIO.search(p)
    if m:
        x = float(m.group(1))
        if x <= 0:
            return "unclear"
        x = max(x, 1 / x)
        medium, large = RISK_RATIO if is_risk_ratio(m.group(0)) else ODDS_RATIO
        return "large" if x >= large else "medium" if x >= medium else "small"
    m = _FOLD.search(p)
    if m:
        x = float(m.group(1))
        return "unclear" if x <= 0 else ("large" if max(x, 1 / x) >= ODDS_RATIO[1] else "medium" if max(x, 1 / x) >= ODDS_RATIO[0] else "small")
    m = _SMD.search(p)
    if m:
        x = abs(float(next(g for g in m.groups() if g).replace(" ", "")))
        return "large" if x >= SMD_LARGE else "medium" if x >= SMD_MEDIUM else "small"
    m = _PCT.search(p) if PERCENT else None
    if m:
        x = abs(float(next(g for g in m.groups() if g)))
        return "large" if x > 20 else "medium" if x >= 5 else "small"
    for cls, pat in _WORDS:
        if re.search(pat, p, re.I):
            return cls
    return "unclear"


_DIFF_CI = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*(?:[a-zA-Z%/²]+\s*)?(?:\(|;|,|\[)\s*(?:95\s*%\s*(?:confidence interval|CI)[^0-9-]{0,20})"
                      r"\[?\s*(-?\d+(?:\.\d+)?)\s*(?:to|,|;|–|-)\s*(-?\d+(?:\.\d+)?)", re.I)


def d_from_ci(phrase: str, n: int | None, comparison: str) -> float | None:
    """2026-11-08: a standardised difference from a raw difference with its 95% CI and the sample size: SE = (hi - lo) / 3.92;
    between two groups of n/2, SD = SE * sqrt(n) / 2; before-after in n people, SD = SE * sqrt(n); d = |difference| / SD.
    None when the phrase has no "difference (95% CI lo to hi)" or n is unknown."""
    if not n or n < 4:
        return None
    m = _DIFF_CI.search((phrase or "").replace("−", "-"))
    if not m:
        return None
    diff, lo, hi = (float(m.group(k)) for k in (1, 2, 3))
    return _d_interval(diff, lo, hi, n, comparison)


# Parser extensions (specs/scoring/effect-phrase-2026-11-15.yaml). "interval" is part of the method since 2026-11-15 (more
# written forms of the accepted rule "a raw difference with its 95% interval and n"); the others were scored as variants and
# are off: a switch enters EXTRA only through the manual.
EXTRA: frozenset = frozenset({"interval"})          # of "interval", "means", "two_values", "p_value"

_N = r"([+-]?\d+(?:\.\d+)?)"
_CI_WIDE = re.compile(_N + r"(?:\s*[a-zA-Z%/²°.-]+){0,8}\s*(?:\(|;|,|\[)?\s*(?:95\s*%\s*)?(?:confidence interval|C\.?I\.?)\b\.?"
                      r"[^0-9+-]{0,20}" + _N + r"\s*(?:to|,|;|–|-)\s*" + _N, re.I)
_CI_BRACE = re.compile(_N + r"\s*[a-zA-Z%/²°]*\s*\{\s*" + _N + r"\s*;\s*" + _N + r"\s*\}")
_SMD_WIDE = re.compile(r"\bSMD\b[^0-9+-]{0,20}" + _N, re.I)
_MEAN_SD = re.compile(_N + r"\s*(?:±|\+/-|\+-)\s*(\d+(?:\.\d+)?)")
_FROM_TO = re.compile(r"\bfrom\s+" + _N + r"\s*[a-zA-Zµ%/]*\s+to\s+" + _N, re.I)
_VERSUS = re.compile(r"(?<![/±\d.])" + _N + r"\s*(%?)\s*[a-zA-Zµ/]*\s*(?:vs\.?|versus|compared (?:with|to))\s+" + _N + r"\s*(%?)", re.I)
_P_VALUE = re.compile(r"\bp\s*(=|<|≤)\s*(0?\.\d+)", re.I)


# Corrections of the interval conversion scored as variants (Argon pack 27, T4); the defaults are the method.
SMALL_SAMPLE = True     # since 2026-11-16: under 60 participants the interval is read with Student's t and d gets Hedges' correction
PAIRED_R = 0.0          # e.g. 0.7: a before-after interval gives the spread of the change; d is scaled by sqrt(2 (1 - r))


def _t975(df: int) -> float:
    """The 0.975 quantile of Student's t (Cornish-Fisher expansion around the normal quantile; exact to 0.01 from df 3)."""
    z = 1.959964
    return z + (z ** 3 + z) / (4 * df) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * df ** 2) + \
        (3 * z ** 7 + 19 * z ** 5 + 17 * z ** 3 - 15 * z) / (384 * df ** 3)


def _d_interval(diff: float, lo: float, hi: float, n: int, comparison: str) -> float | None:
    between = comparison == "between_groups"
    df = max(n - (2 if between else 1), 1)
    small = SMALL_SAMPLE and n < 60
    se = abs(hi - lo) / (2 * _t975(df) if small else 3.92)
    if se <= 0:
        return None
    d = abs(diff) / (se * (n ** 0.5) / (2 if between else 1))
    if small and df > 1:
        d *= 1 - 3 / (4 * df - 1)                         # Hedges' J
    if PAIRED_R and not between:
        d *= (2 * (1 - PAIRED_R)) ** 0.5
    return d


def d_extra(phrase: str, n: int | None, comparison: str) -> float | None:
    """A standardised difference from the switched-on extensions "interval" and "means", or None."""
    p = (phrase or "").replace("−", "-")
    if "interval" in EXTRA:
        m = _SMD_WIDE.search(p)
        if m:
            return abs(float(m.group(1)))
        m = _CI_WIDE.search(p) or _CI_BRACE.search(p)
        if m and n and n >= 4:
            diff, lo, hi = (float(m.group(k)) for k in (1, 2, 3))
            if min(lo, hi) <= diff <= max(lo, hi):                 # the number before the interval is its own estimate
                return _d_interval(diff, lo, hi, n, comparison)
    if "means" in EXTRA:
        ms = _MEAN_SD.findall(p)
        if len(ms) == 2:
            (m1, s1), (m2, s2) = ((float(a), float(b)) for a, b in ms)
            sd = ((s1 ** 2 + s2 ** 2) / 2) ** 0.5
            return abs(m1 - m2) / sd if sd > 0 else None
    return None


def class_two_values(phrase: str) -> str:
    """"two_values": the class of "from X to Y" (relative change, percent thresholds) or "X vs Y" (ratio thresholds)."""
    if "two_values" not in EXTRA:
        return "unclear"
    p = (phrase or "").replace("−", "-")
    m = _FROM_TO.search(p)
    if m:
        x, y = float(m.group(1)), float(m.group(2))
        if x == 0:
            return "unclear"
        c = abs(y - x) / abs(x) * 100
        return "large" if c > 20 else "medium" if c >= 5 else "small"
    m = _VERSUS.search(p)
    if m:
        x, y = float(m.group(1)), float(m.group(3))
        if x * y <= 0:
            return "unclear"
        r = max(abs(x), abs(y)) / min(abs(x), abs(y))
        return "large" if r >= 2 else "medium" if r >= 1.25 else "small"
    return "unclear"


def d_from_p(phrase: str, n: int | None, comparison: str) -> float | None:
    """"p_value": d from a two-sided p and n (z from p; 2 z / sqrt(n) between groups, z / sqrt(n) within); "p < x" is a lower bound."""
    if "p_value" not in EXTRA or not n or n < 4:
        return None
    m = _P_VALUE.search(phrase or "")
    if not m or not 0 < float(m.group(2)) < 1:
        return None
    from statistics import NormalDist
    z = NormalDist().inv_cdf(1 - float(m.group(2)) / 2)
    return (2 if comparison == "between_groups" else 1) * z / n ** 0.5


NUMBER_KEYS = ("intervention", "control", "before", "after", "sd_intervention", "sd_control", "sd_before", "sd_after",
               "difference", "ci_low", "ci_high", "p", "ratio", "smd")


def _f(x) -> float | None:
    try:
        return float(str(x).replace("−", "-").replace("–", "-").replace(",", ".").lstrip("<>=≤≥ ").rstrip("% "))
    except ValueError:
        return None


# In a marked interval, two dot-decimals separated by a comma are two bounds.
# Requiring both decimal points leaves comma decimals and grouped counts alone.
_CI_DECIMAL_PAIR = re.compile(
    r"(?<![\d.])95\s*%\s*(?:CI|confidence interval)\s*:?\s*\[?\s*"
    r"[+\-−]?([0-9]+\.[0-9]+)\s*,\s*[+\-−]?([0-9]+\.[0-9]+)\s*[)\]]",
    re.I,
)

def clean_numbers(numbers, source: str) -> dict[str, str]:
    """Keep only whole numeric tokens from the snapshot before computing effect size."""
    if not isinstance(numbers, dict) or not numbers:
        return {}
    from math import isfinite
    from hyparena.normalization.numeric_evidence import numbers as tokens

    written = set(tokens(source.replace("·", ".")))
    interval_numbers = {k: set() for k in ("ci_low", "ci_high")}
    for bounds in _CI_DECIMAL_PAIR.finditer(source):
        for key, bound in zip(interval_numbers, bounds.groups(), strict=True):
            interval_numbers[key].add(bound)
    out = {}
    for k in NUMBER_KEYS:
        v = str(numbers.get(k) if numbers.get(k) is not None else "").strip()
        digits = v.lstrip("+-<>=≤≥ ").rstrip("% ")
        value = _f(v)
        if (digits in written or digits in interval_numbers.get(k, ())) and value is not None and isfinite(value):
            out[k] = v
    for k in ("unit", "ratio_kind"):
        if isinstance(numbers.get(k), str) and numbers[k].strip() and out:
            out[k] = numbers[k].strip()[:40]
    if "ci_low" in out and "ci_high" in out:
        for k, allowed in (
            ("ci_level", {"90%", "95%", "99%"}),
            ("ci_scale", {"smd", "difference", "ratio", "hr", "or", "rr", "percent"}),
            ("ci_orientation", {"forward", "reverse"}),
        ):
            val = str(numbers.get(k) or "").strip().lower()
            if val in allowed:
                out[k] = val
    return out


def d_from_numbers(numbers: dict, n: int | None, comparison: str) -> tuple[float | None, str]:
    """(d, kind) from the checked effect numbers, the first that applies: "smd" (a standardised difference as stated);
    "ratio" (ln(ratio) * sqrt(3) / pi); "interval" (a difference with its 95% interval and n, as d_from_ci); "means" (two
    values with their standard deviations: the difference over the pooled SD); "change_sd" (a stated difference over the one
    standard deviation given). The record weight uses the kinds the manual names (rules_v32.EFFECT_D_KINDS)."""
    g = {k: _f(v) for k, v in numbers.items() if k in NUMBER_KEYS}
    g = {k: v for k, v in g.items() if v is not None}
    if "smd" in g:
        return abs(g["smd"]), "smd"
    if g.get("ratio", 0) > 0:
        import math
        return abs(math.log(g["ratio"])) * math.sqrt(3) / math.pi, "ratio"
    pair = next(((a, b) for a, b in (("intervention", "control"), ("after", "before")) if a in g and b in g), None)
    diff = g.get("difference", (g[pair[0]] - g[pair[1]]) if pair else None)
    if diff is not None and "ci_low" in g and "ci_high" in g and n and n >= 4 and min(g["ci_low"], g["ci_high"]) <= diff <= max(g["ci_low"], g["ci_high"]):
        d = _d_interval(diff, g["ci_low"], g["ci_high"], n, comparison)
        if d is not None:
            return d, "interval"
    if pair:
        sds = [g.get("sd_" + pair[0]), g.get("sd_" + pair[1])]
        if all(x and x > 0 for x in sds):
            return abs(g[pair[0]] - g[pair[1]]) / ((sds[0] ** 2 + sds[1] ** 2) / 2) ** 0.5, "means"
    sd = next((g[k] for k in ("sd_control", "sd_before", "sd_intervention", "sd_after") if g.get(k, 0) > 0), None)
    if diff is not None and sd:
        return abs(diff) / sd, "change_sd"
    return None, ""


def effect_class(phrase: str, extractor_class: str) -> str:
    """"none" when the extractor says the finding closest to the claim is null; otherwise the class of the phrase."""
    if extractor_class == "none":
        return "none"
    return from_phrase(phrase)
