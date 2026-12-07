"""Component-level judge aggregation, integrity audit, and method-vs-judge alignment (`Judge v4/v5` / `Method v4.2–v5.0`).

Under `docs/method/judge-instructions-v4.md` / `v5`:
  - Each pair is evaluated independently on four criteria (`grounding`, `novelty`, `benefit`, `testability`).
  - The pair score is computed deterministically by code as the simple equal sum over resolved criteria
    (`+1.0` for `preferred == h`, `+0.5` for `"tie"`, `0.0` for loss).
  - `tiebreak` is inspected strictly as a diagnostic note on pairs whose 4-criterion sum is tied.
  - Primary method validation compares individual method axes against the corresponding judge criteria:
      * `chain_state`                       <-> `grounding`
      * `N` (novelty ladder)                <-> `novelty`
      * `(I + feasibility) / 2`             <-> `testability` (plus `I`, `feasibility`, `adequacy`, and Method v5 `(I + feasibility + adequacy) / 3`)
      * `(endpoint + W) / 2`                <-> `benefit`
      * ASPID profile scores                <-> `sum4` (mean of the 4 normalized criterion win rates; diagnostic)

Usage:
    python scripts/calibration/judge_components.py --judge path/to/judge_reconciled.json --results path/to/results.json
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import re
from typing import Optional

CRITERIA = ("grounding", "novelty", "benefit", "testability")
NOV_ORDER = ("unknown", "new_context", "translation", "analog", "new_mechanism", "new_combination", "new_link")
EP_ORDER = (None, "biomarker", "patient_reported", "function", "clinical_event")
W_ORDER = ("local", "organ", "hallmark")
ADEQUACY_ORDER = ("flawed", "indirect_animal", "indirect_human_proxy", "direct_partial", "direct_rigorous")

_TEMPLATE_REASON_RE = re.compile(
    r"^(?:Преимущество\s+H\d+:|Сопоставимый уровень:|Advantage\s+H\d+:|Comparable level:)",
    re.IGNORECASE,
)


def _rank_ties(vals: list[float]) -> list[float]:
    idx = sorted(range(len(vals)), key=lambda i: vals[i])
    ranks = [0.0] * len(vals)
    k = 0
    while k < len(vals):
        j = k
        while j + 1 < len(vals) and vals[idx[j + 1]] == vals[idx[k]]:
            j += 1
        avg = (k + j + 2) / 2.0
        for m in range(k, j + 1):
            ranks[idx[m]] = avg
        k = j + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> Optional[float]:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    rx, ry = _rank_ties(xs), _rank_ties(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return round(num / den, 4) if den > 1e-12 else 0.0


def kendall_tau_b(xs: list[float], ys: list[float]) -> Optional[float]:
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    conc = disc = tx = ty = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx = xs[i] - xs[j]
            dy = ys[i] - ys[j]
            if dx == 0 and dy == 0:
                tx += 1
                ty += 1
            elif dx == 0:
                tx += 1
            elif dy == 0:
                ty += 1
            elif dx * dy > 0:
                conc += 1
            else:
                disc += 1
    tot = n * (n - 1) // 2
    den = math.sqrt((tot - tx) * (tot - ty))
    return round((conc - disc) / den, 4) if den > 1e-12 else 0.0


def _extract_pair_ids(pair_obj: dict, blind_key: Optional[dict] = None) -> tuple[str, str]:
    if "hypothesis_ids_forward" in pair_obj and len(pair_obj["hypothesis_ids_forward"]) == 2:
        a, b = pair_obj["hypothesis_ids_forward"]
        return str(a), str(b)
    a = str(pair_obj.get("a") or pair_obj.get("left") or "")
    b = str(pair_obj.get("b") or pair_obj.get("right") or "")
    if blind_key:
        a = str(blind_key.get(a, a))
        b = str(blind_key.get(b, b))
    return a, b


def _extract_criterion_winner(pair_obj: dict, crit: str, a: str, b: str, blind_key: Optional[dict] = None) -> str:
    """Return `a`, `b`, `'tie'`, or `'undetermined'` for one criterion on one pair."""
    if "reconciled" in pair_obj and isinstance(pair_obj["reconciled"], dict):
        w = pair_obj["reconciled"].get(crit)
    else:
        c_obj = (pair_obj.get("criteria") or {}).get(crit)
        w = (c_obj.get("preferred") or c_obj.get("reconciled")) if isinstance(c_obj, dict) else c_obj
    if w is None:
        return "undetermined"
    w_s = str(w).strip()
    if blind_key and w_s in blind_key:
        w_s = str(blind_key[w_s])
    if w_s in (a, "a", "left"):
        return a if w_s != "b" else b
    if w_s in (b, "b", "right"):
        return b
    if w_s.lower() in ("tie", "draw", "split"):
        return "tie"
    return "undetermined"


def score_pair_equal_sum(pair_obj: dict, blind_key: Optional[dict] = None) -> dict:
    """Compute equal-sum pair scores over the 4 independent criteria (`Judge v4`)."""
    a, b = _extract_pair_ids(pair_obj, blind_key)
    sa = sb = 0.0
    resolved = 0
    per_crit: dict[str, str] = {}
    for c in CRITERIA:
        w = _extract_criterion_winner(pair_obj, c, a, b, blind_key)
        per_crit[c] = w
        if w == a:
            sa += 1.0
            resolved += 1
        elif w == b:
            sb += 1.0
            resolved += 1
        elif w == "tie":
            sa += 0.5
            sb += 0.5
            resolved += 1

    if resolved == 0:
        sum_winner = "undetermined"
    elif abs(sa - sb) < 1e-9:
        sum_winner = "tie"
    else:
        sum_winner = a if sa > sb else b

    # Extract diagnostic tiebreak (only meaningful when sum_winner == "tie")
    tb_pref = None
    tb_reason = ""
    tb = pair_obj.get("tiebreak")
    if isinstance(tb, dict):
        raw_p = tb.get("preferred")
        if raw_p:
            tb_pref = str(blind_key.get(str(raw_p), raw_p)) if blind_key else str(raw_p)
        tb_reason = str(tb.get("reason") or "")
    elif sum_winner == "tie" and ("reconciled" in pair_obj or "reconciled_overall" in pair_obj):
        # Legacy v3 fallback: inspect reconciled overall on sum-tied pairs for diagnostic audit
        ov = pair_obj.get("reconciled_overall") or (pair_obj.get("reconciled") or {}).get("overall")
        if ov in (a, b, "tie"):
            tb_pref = ov
        dec = pair_obj.get("pass1_decided_by") or (pair_obj.get("pass_1_forward") or {}).get("decided_by")
        if dec:
            tb_reason = f"legacy_decided_by={dec}"

    return {
        "pair_id": pair_obj.get("pair_id") or f"{a}_vs_{b}",
        "a": a,
        "b": b,
        "criteria": per_crit,
        "resolved_criteria": resolved,
        "score_a": sa,
        "score_b": sb,
        "sum_winner": sum_winner,
        "is_sum_tie": sum_winner == "tie",
        "tiebreak_preferred": tb_pref if sum_winner == "tie" else None,
        "tiebreak_reason": tb_reason if sum_winner == "tie" else "",
    }


def bind_judgements(judge_data: dict, pair_data: dict) -> dict:
    """Join the prescribed Judge v4 output to its exact pair list, rejecting invalid feedback."""
    pairs = {}
    combinations = set()
    for row in pair_data["pairs"]:
        pair_id = row["pair_id"]
        ids = row["hypothesis_ids"]
        if len(ids) != 2 or len(set(ids)) != 2 or pair_id in pairs or frozenset(ids) in combinations:
            raise ValueError(f"invalid or duplicate pair {pair_id}")
        pairs[pair_id] = ids
        combinations.add(frozenset(ids))
    bound = {}
    for row in judge_data["judgements"]:
        pair_id = row["pair_id"]
        if pair_id not in pairs or pair_id in bound:
            raise ValueError(f"unknown or duplicate judgement {pair_id}")
        ids = pairs[pair_id]
        criteria = row["criteria"]
        if set(criteria) != set(CRITERIA):
            raise ValueError(f"{pair_id}: expected exactly the four Judge v4 criteria")
        for criterion in CRITERIA:
            if criteria[criterion]["preferred"] not in (*ids, "tie", "undetermined"):
                raise ValueError(f"{pair_id}: invalid winner for {criterion}")
        bound[pair_id] = {**row, "hypothesis_ids_forward": ids}
    missing = pairs.keys() - bound.keys()
    if missing or not bound:
        raise ValueError(f"incomplete judge pass: missing pair IDs {', '.join(sorted(missing))}")
    return {"pairs": [bound[pair_id] for pair_id in pairs]}


def reconcile_judgements(forward: dict, reversed_pass: dict) -> dict:
    """Reconcile criterion preferences by hypothesis ID, retaining both passes for audit."""
    by_id = {row["pair_id"]: row for row in reversed_pass["pairs"]}
    if by_id.keys() != {row["pair_id"] for row in forward["pairs"]}:
        raise ValueError("pair IDs differ between judge passes")
    pairs = []
    for left in forward["pairs"]:
        pair_id = left["pair_id"]
        right = by_id[pair_id]
        ids = left["hypothesis_ids_forward"]
        if right["hypothesis_ids_forward"] != ids[::-1]:
            raise ValueError(f"{pair_id}: the second pass must swap the hypotheses")
        criteria = {}
        for name in CRITERIA:
            first, second = (row["criteria"][name]["preferred"] for row in (left, right))
            if first == second:
                criteria[name] = first
            else:
                criteria[name] = "undetermined" if "undetermined" in (first, second) else "tie"
        pairs.append({"pair_id": pair_id, "hypothesis_ids_forward": ids, "reconciled": criteria})
    return {"pairs": pairs}


def aggregate_judge(judge_data: dict | list, blind_key: Optional[dict] = None) -> dict:
    """Aggregate component win rates, equal-sum standings (`sum4` and `pair_sum_winrate`), and tiebreak diagnostics."""
    if isinstance(judge_data, dict) and isinstance(judge_data.get("judge_summary"), dict) and "pairs" in judge_data["judge_summary"]:
        judge_data = judge_data["judge_summary"]
    pairs_raw = judge_data if isinstance(judge_data, list) else (
        judge_data.get("pairs") or judge_data.get("judgements") or []
    )
    scored_pairs = [score_pair_equal_sum(p, blind_key) for p in pairs_raw]
    if any(not p["a"] or not p["b"] or p["a"] == p["b"] for p in scored_pairs):
        raise ValueError("pair is missing distinct hypothesis IDs; supply --pairs for raw Judge v4 output")

    hyps_set: set[str] = set()
    for sp in scored_pairs:
        if sp["a"]:
            hyps_set.add(sp["a"])
        if sp["b"]:
            hyps_set.add(sp["b"])
    hyps = sorted(hyps_set)

    pts = {c: defaultdict(float) for c in CRITERIA}
    cnt = {c: defaultdict(int) for c in CRITERIA}
    pair_sum_pts: dict[str, float] = defaultdict(float)
    pair_sum_cnt: dict[str, int] = defaultdict(int)

    for sp in scored_pairs:
        a, b = sp["a"], sp["b"]
        for c in CRITERIA:
            w = sp["criteria"][c]
            if w == a:
                pts[c][a] += 1.0
                cnt[c][a] += 1
                cnt[c][b] += 1
            elif w == b:
                pts[c][b] += 1.0
                cnt[c][a] += 1
                cnt[c][b] += 1
            elif w == "tie":
                pts[c][a] += 0.5
                pts[c][b] += 0.5
                cnt[c][a] += 1
                cnt[c][b] += 1
        sw = sp["sum_winner"]
        if sw == a:
            pair_sum_pts[a] += 1.0
            pair_sum_cnt[a] += 1
            pair_sum_cnt[b] += 1
        elif sw == b:
            pair_sum_pts[b] += 1.0
            pair_sum_cnt[a] += 1
            pair_sum_cnt[b] += 1
        elif sw == "tie":
            pair_sum_pts[a] += 0.5
            pair_sum_pts[b] += 0.5
            pair_sum_cnt[a] += 1
            pair_sum_cnt[b] += 1

    standings: dict[str, dict] = {}
    for h in hyps:
        comp_rates = {
            c: round(pts[c][h] / cnt[c][h], 4) if cnt[c][h] > 0 else 0.0
            for c in CRITERIA
        }
        sum4 = round(sum(comp_rates.values()) / len(CRITERIA), 4)
        p_wr = round(pair_sum_pts[h] / pair_sum_cnt[h], 4) if pair_sum_cnt[h] > 0 else 0.0
        standings[h] = {
            **comp_rates,
            "sum4": sum4,
            "pair_sum_winrate": p_wr,
        }

    sum_ties = [sp for sp in scored_pairs if sp["is_sum_tie"]]
    return {
        "n_pairs": len(scored_pairs),
        "n_hypotheses": len(hyps),
        "n_sum_ties": len(sum_ties),
        "sum_tie_rate": round(len(sum_ties) / len(scored_pairs), 4) if scored_pairs else 0.0,
        "standings": standings,
        "pairs": scored_pairs,
        "tiebreaks": [
            {
                "pair_id": sp["pair_id"],
                "a": sp["a"],
                "b": sp["b"],
                "criteria": sp["criteria"],
                "tiebreak_preferred": sp["tiebreak_preferred"],
                "tiebreak_reason": sp["tiebreak_reason"],
            }
            for sp in sum_ties
        ],
    }


def _ord_frac(val, ladder: tuple) -> float:
    if val not in ladder:
        return 0.0
    return ladder.index(val) / max(len(ladder) - 1, 1)


def compare_with_results(judge_agg: dict, results_data: dict) -> dict:
    """Compute component-by-component rank alignment between `results.json` and `judge_agg`.
    Supports both top-level `calculate.py` output (`{"H01": {"chain_state": ..., "aspid": ...}}`)
    and nested `{"hypotheses": {"H01": {"indicators": ..., "profiles": ...}}}` schemas.
    """
    res_hyps = results_data.get("hypotheses") if isinstance(results_data.get("hypotheses"), dict) else {
        k: v for k, v in results_data.items() if not k.startswith("_") and isinstance(v, dict)
    }
    st = judge_agg["standings"]
    shared = sorted(h for h in st if h in res_hyps and ("indicators" in res_hyps[h] or "chain_state" in res_hyps[h]))
    if len(shared) < 3:
        return {"n_shared": len(shared), "component_alignment": {}, "profile_vs_sum4": {}}

    def _ind(h: str, k: str):
        obj = res_hyps[h]
        if "indicators" in obj and isinstance(obj["indicators"], dict):
            return obj["indicators"].get(k)
        alias = {"N": "novelty", "W": "scope"}.get(k, k)
        return obj.get(alias)

    def _prof_score(h: str, p: str) -> float:
        obj = res_hyps[h]
        if "profiles" in obj and isinstance(obj["profiles"], dict):
            return float(((obj["profiles"].get(p) or {}).get("expected_score")) or 0.0)
        return float((((obj.get("aspid") or {}).get(p) or {}).get("score")) or 0.0)

    pairs_to_check = {
        "chain_state_vs_grounding": (
            [float(_ind(h, "chain_state") or 0.0) for h in shared],
            [st[h]["grounding"] for h in shared],
        ),
        "N_vs_novelty": (
            [_ord_frac(_ind(h, "N") or "unknown", NOV_ORDER) for h in shared],
            [st[h]["novelty"] for h in shared],
        ),
        "testability_composite_vs_testability": (
            [0.5 * float(_ind(h, "I") or 0.0) + 0.5 * float(_ind(h, "feasibility") or 0.0) for h in shared],
            [st[h]["testability"] for h in shared],
        ),
        "I_vs_testability": (
            [float(_ind(h, "I") or 0.0) for h in shared],
            [st[h]["testability"] for h in shared],
        ),
        "feasibility_vs_testability": (
            [float(_ind(h, "feasibility") or 0.0) for h in shared],
            [st[h]["testability"] for h in shared],
        ),
        "benefit_composite_vs_benefit": (
            [
                0.5 * _ord_frac(_ind(h, "endpoint_clinical"), EP_ORDER)
                + 0.5 * _ord_frac(_ind(h, "W") or "local", W_ORDER)
                for h in shared
            ],
            [st[h]["benefit"] for h in shared],
        ),
    }

    if any(_ind(h, "adequacy") in ADEQUACY_ORDER for h in shared):
        ad_vec = [_ord_frac(_ind(h, "adequacy"), ADEQUACY_ORDER) for h in shared]
        t_vec = [st[h]["testability"] for h in shared]
        pairs_to_check["adequacy_vs_testability"] = (ad_vec, t_vec)
        pairs_to_check["testability_v5_composite_vs_testability"] = (
            [
                (float(_ind(h, "I") or 0.0) + float(_ind(h, "feasibility") or 0.0) + ad) / 3.0
                for h, ad in zip(shared, ad_vec)
            ],
            t_vec,
        )

    comp_align = {
        name: {
            "spearman_rho": spearman(xs, ys),
            "kendall_tau_b": kendall_tau_b(xs, ys),
        }
        for name, (xs, ys) in pairs_to_check.items()
    }

    prof_align = {}
    sum4_vec = [st[h]["sum4"] for h in shared]
    for p in ("evidence", "funding", "frontier", "evolution"):
        p_vec = [_prof_score(h, p) for h in shared]
        if any(abs(v) > 1e-12 for v in p_vec):
            prof_align[p] = {
                "spearman_rho": spearman(p_vec, sum4_vec),
                "kendall_tau_b": kendall_tau_b(p_vec, sum4_vec),
            }

    return {
        "n_shared": len(shared),
        "component_alignment": comp_align,
        "profile_vs_sum4": prof_align,
    }


def audit_judge_integrity(
    forward_data: dict,
    reversed_data: Optional[dict] = None,
    judge_agg: Optional[dict] = None,
) -> dict:
    """Audit pairwise judge outputs for mechanical scalar-tier shortcuts and missing tiebreaks.

    Accepts either bound judge passes (`{"pairs": [...]}` with per-criterion `preferred`/`reason`)
    or an aggregated `judge_summary` dict.
    """
    if isinstance(forward_data, dict) and isinstance(forward_data.get("judge_summary"), dict):
        if reversed_data is None and isinstance(forward_data.get("passes"), dict):
            passes = forward_data["passes"]
            if isinstance(passes.get("forward"), dict) and isinstance(passes.get("reversed"), dict):
                forward_data = passes["forward"]
                reversed_data = passes["reversed"]
        else:
            forward_data = forward_data["judge_summary"]

    agg = judge_agg if judge_agg is not None else aggregate_judge(forward_data)
    scored_pairs = agg.get("pairs") or []
    standings = agg.get("standings") or {}
    hids = sorted(standings.keys())
    n_pairs = len(scored_pairs)

    # 1. Order-flip audit between forward and reversed passes
    flips_by_crit: Optional[dict[str, int]] = None
    overall_flip_rate: Optional[float] = None
    total_checked = 0
    if isinstance(reversed_data, dict) and (reversed_data.get("pairs") or reversed_data.get("judgements")):
        f_agg = aggregate_judge(forward_data)
        r_agg = aggregate_judge(reversed_data)
        f_by_key = {tuple(sorted((p["a"], p["b"]))): p for p in f_agg["pairs"]}
        r_by_key = {tuple(sorted((p["a"], p["b"]))): p for p in r_agg["pairs"]}
        shared_keys = sorted(f_by_key.keys() & r_by_key.keys())
        flips_by_crit = {c: 0 for c in CRITERIA}
        for key in shared_keys:
            for c in CRITERIA:
                total_checked += 1
                if f_by_key[key]["criteria"][c] != r_by_key[key]["criteria"][c]:
                    flips_by_crit[c] += 1
        overall_flip_rate = round(sum(flips_by_crit.values()) / total_checked, 4) if total_checked > 0 else None

    # 2. Per-criterion graph transitivity & discrete tier count
    per_criterion: dict[str, dict] = {}
    all_weak_order = n_pairs > 0
    for c in CRITERIA:
        wins: dict[str, set[str]] = defaultdict(set)
        ties: dict[str, set[str]] = defaultdict(set)
        n_ties = 0
        for p in scored_pairs:
            a, b, w = p["a"], p["b"], p["criteria"][c]
            if w == a:
                wins[a].add(b)
            elif w == b:
                wins[b].add(a)
            elif w == "tie":
                ties[a].add(b)
                ties[b].add(a)
                n_ties += 1
        cycles = 0
        weak_violations = 0
        for i, a in enumerate(hids):
            for j in range(i + 1, len(hids)):
                b = hids[j]
                for k in range(j + 1, len(hids)):
                    d = hids[k]
                    for p1, p2, p3 in ((a, b, d), (a, d, b)):
                        if p2 in wins[p1] and p3 in wins[p2] and p1 in wins[p3]:
                            cycles += 1
                    for p1, p2, p3 in ((a, b, d), (a, d, b), (b, a, d), (b, d, a), (d, a, b), (d, b, a)):
                        if p2 in ties[p1] and p3 in ties[p2] and p3 not in ties[p1]:
                            weak_violations += 1
                        if p2 in ties[p1] and p3 in wins[p1] and p3 not in wins[p2]:
                            weak_violations += 1
        n_tiers = len({round(standings[h][c], 4) for h in hids}) if hids else 0
        if cycles > 0 or weak_violations > 0:
            all_weak_order = False
        per_criterion[c] = {
            "n_distinct_tiers": n_tiers,
            "n_3cycles": cycles,
            "n_weak_order_violations": weak_violations,
            "n_ties": n_ties,
            "tie_rate": round(n_ties / n_pairs, 4) if n_pairs else 0.0,
        }

    # 3. Mechanical template reason check (when raw rationale texts are available)
    raw_pairs = forward_data.get("pairs") or forward_data.get("judgements") or []
    n_reasons = 0
    n_template = 0
    for row in raw_pairs:
        crits = row.get("criteria") if isinstance(row, dict) else None
        if not isinstance(crits, dict):
            continue
        for c in CRITERIA:
            cv = crits.get(c)
            if isinstance(cv, dict) and isinstance(cv.get("reason"), str) and cv["reason"].strip():
                n_reasons += 1
                if _TEMPLATE_REASON_RE.match(cv["reason"].strip()):
                    n_template += 1
    template_rate = round(n_template / n_reasons, 4) if n_reasons > 0 else None

    # 4. Unresolved sum-ties check
    tiebreaks = agg.get("tiebreaks") or []
    unresolved_sum_ties = sum(1 for tb in tiebreaks if not tb.get("tiebreak_preferred"))

    flags: list[str] = []
    if n_pairs >= 20 and overall_flip_rate is not None and overall_flip_rate == 0.0:
        flags.append("zero_order_flips_across_all_criteria")
    if n_pairs >= 20 and all_weak_order:
        flags.append("exact_weak_order_all_criteria")
    if template_rate is not None and n_reasons >= 40 and template_rate >= 0.8:
        flags.append("mechanical_template_reasons")
    if unresolved_sum_ties > 0:
        flags.append("unresolved_sum_ties")

    return {
        "n_pairs": n_pairs,
        "n_hypotheses": len(hids),
        "flips_by_criterion": flips_by_crit,
        "overall_flip_rate": overall_flip_rate,
        "per_criterion": per_criterion,
        "n_reasons_checked": n_reasons,
        "template_reason_rate": template_rate,
        "n_sum_ties": agg.get("n_sum_ties", 0),
        "sum_tie_rate": agg.get("sum_tie_rate", 0.0),
        "unresolved_sum_ties": unresolved_sum_ties,
        "flags": flags,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Aggregate Judge v4/v5 component standings, audit integrity, and compare with Method results.json.")
    ap.add_argument("--judge", type=Path, required=True, help="Path to judge_reconciled.json, judge_summary.json, or raw judgements JSON")
    ap.add_argument("--pairs", type=Path, help="Pair list used for raw Judge v4/v5 judgements")
    ap.add_argument("--judge-reversed", type=Path, help="Raw reply from the second pass")
    ap.add_argument("--pairs-reversed", type=Path, help="Pair list used for the second pass")
    ap.add_argument("--blind-key", type=Path, default=None, help="Optional blind key mapping Bxx -> Hxx")
    ap.add_argument("--results", type=Path, default=None, help="Optional Method results.json for component alignment")
    ap.add_argument("--out", type=Path, default=None, help="Optional output JSON path")
    args = ap.parse_args()

    judge_raw = json.loads(args.judge.read_text(encoding="utf-8"))
    bkey = None
    if args.blind_key and args.blind_key.exists():
        bk_raw = json.loads(args.blind_key.read_text(encoding="utf-8"))
        bkey = bk_raw.get("blind_to_id", bk_raw) if isinstance(bk_raw, dict) else None

    if bool(args.judge_reversed) != bool(args.pairs_reversed) or (args.judge_reversed and not args.pairs):
        ap.error("the second pass requires --pairs, --judge-reversed and --pairs-reversed")
    if args.pairs:
        judge_raw = bind_judgements(judge_raw, json.loads(args.pairs.read_text(encoding="utf-8")))
    passes = {}
    forward_for_audit = judge_raw
    reversed_for_audit = None
    if args.judge_reversed:
        reversed_raw = bind_judgements(
            json.loads(args.judge_reversed.read_text(encoding="utf-8")),
            json.loads(args.pairs_reversed.read_text(encoding="utf-8")),
        )
        reversed_for_audit = reversed_raw
        passes = {"forward": aggregate_judge(judge_raw, bkey), "reversed": aggregate_judge(reversed_raw, bkey)}
        judge_raw = reconcile_judgements(judge_raw, reversed_raw)
    agg = aggregate_judge(judge_raw, bkey)
    integrity = audit_judge_integrity(forward_for_audit, reversed_for_audit, judge_agg=agg)
    out = {"judge_summary": agg, "integrity": integrity}
    if passes:
        out["passes"] = passes
    if args.results and args.results.exists():
        res_raw = json.loads(args.results.read_text(encoding="utf-8"))
        out["alignment"] = compare_with_results(agg, res_raw)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("judge_summary", "passes", "integrity")} | {
        "n_pairs": agg["n_pairs"],
        "n_sum_ties": agg["n_sum_ties"],
        "sum_tie_rate": agg["sum_tie_rate"],
        "integrity_flags": integrity["flags"],
        "top5_by_sum4": sorted(agg["standings"].items(), key=lambda kv: -kv[1]["sum4"])[:5],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
