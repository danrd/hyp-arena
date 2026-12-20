"""Stage 5 objective R2 + Argon 23 re-measurement on current Method v5 (`rules_v5`).

Re-evaluates the objective temporal benchmark R2 (predicting the sign of a later RCT or
meta-analysis on the same link from strictly earlier records of independent groups) and
the 175 pairwise comparisons of Argon pack 23 under current `rules_v5` (with
`rules_v4._filter_records_v4`, `rules_v5.deduplicate_reviews_with_primary`,
`rules_v32.record_weight_v36`, `FOLD_REST=0.0`, and `LOGLR_LAMBDA`), with zero LLM calls.

Usage:
    python -m scripts.validation.r2_v5_recheck --kg-dir ../longevity-kg \
        --out-dir ../longevity-kg/reviews/benchmarks/r2-v5-recheck-2026-12-15
    python -m scripts.validation.r2_v5_recheck --kg-dir ../longevity-kg \
        --out-dir ../longevity-kg/reviews/benchmarks/r2-v5-recheck-2026-12-15 --offline
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from scipy.stats import kendalltau

from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord
from hyparena.scoring import rules_v3 as r3
from hyparena.scoring import rules_v32 as r32
from hyparena.scoring import rules_v4, rules_v5
from hyparena.scoring import v3_levels as lv
from hyparena.whole_system.backtest import tied_auc

_PMID_RE = re.compile(r"^PMID:(\d+)$")
TIE_LOG = 0.1


def _pmid(rec: EvidenceRecord) -> str:
    m = _PMID_RE.match(str(rec.record_id or "").strip())
    return m.group(1) if m else ""


def _sha256_obj(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _index_claims(cards_path: Path) -> dict[str, Claim]:
    raw = json.loads(cards_path.read_text(encoding="utf-8"))
    out: dict[str, Claim] = {}
    for tid, val in raw.items():
        card_dict = val.get("card", val) if isinstance(val, dict) else {}
        for cl in card_dict.get("claims") or []:
            out[f"{tid}|{cl['id']}"] = Claim.model_validate(cl)
    return out


def load_pools(kg_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """Load locally available Stage 5 verification pools from longevity-kg."""
    cal_dir = kg_dir / "hypotheses" / "sources" / "calibration"
    pros_dir = kg_dir / "hypotheses" / "sources" / "prospective"

    pools: dict[str, list[dict[str, Any]]] = {}

    # 1. reread_v11 (calibration 177 + prospective 149 = 326 links)
    cal_claims = _index_claims(cal_dir / "cards_v3_v10.json")
    pros_claims = _index_claims(pros_dir / "cards_v10.json")
    v11_links: list[dict[str, Any]] = []
    for sample_name, fn, claim_idx in (
        ("calibration", cal_dir / "reread_v11.json", cal_claims),
        ("prospective", pros_dir / "reread_v11.json", pros_claims),
    ):
        if not fn.exists():
            continue
        data = json.loads(fn.read_text(encoding="utf-8"))
        for key, cv_dict in sorted(data.items()):
            cl = claim_idx.get(key)
            if cl is None:
                continue
            tid, cid = key.split("|", 1)
            cv = ClaimVerification.model_validate(cv_dict)
            v11_links.append({"sample": sample_name, "unit": tid, "claim_id": cid, "claim": cl, "cv": cv})
    if v11_links:
        pools["reread_v11_cal_pros"] = v11_links

    # 2. reader_v12_crosslink_v13 (prospective 102 links, newer cross-link reader)
    xl_path = pros_dir / "reader_v12_crosslink_v13.json"
    if xl_path.exists():
        data = json.loads(xl_path.read_text(encoding="utf-8"))
        xl_links: list[dict[str, Any]] = []
        for key, val in sorted(data.items()):
            cl = pros_claims.get(key)
            if cl is None or "cv" not in val:
                continue
            tid, cid = key.split("|", 1)
            cv = ClaimVerification.model_validate(val["cv"])
            xl_links.append({"sample": "prospective_crosslink", "unit": tid, "claim_id": cid, "claim": cl, "cv": cv})
        if xl_links:
            pools["crosslink_v13_pros"] = xl_links

    # 3. calibration run_{1..4}_n15x (reader v17 cross-link)
    n15_links: list[dict[str, Any]] = []
    for s in (1, 2, 3, 4):
        fn = cal_dir / f"run_{s}_n15x.json"
        if not fn.exists():
            continue
        data = json.loads(fn.read_text(encoding="utf-8"))
        for tid, val in sorted(data.items()):
            it = (val.get("items") or [{}])[0]
            if not it.get("card") or not it.get("verification"):
                continue
            claims_by_id = {c["id"]: Claim.model_validate(c) for c in (it["card"].get("claims") or [])}
            for cv_dict in it["verification"].get("claims") or []:
                cid = cv_dict.get("id", "")
                cl = claims_by_id.get(cid)
                if cl is None:
                    continue
                cv = ClaimVerification.model_validate(cv_dict)
                n15_links.append({"sample": f"calibration_n15x_{s}", "unit": tid, "claim_id": cid, "claim": cl, "cv": cv})
    if n15_links:
        pools["cal_n15x_v17"] = n15_links

    return pools


def resolve_pmid_years(
    pools: dict[str, list[dict[str, Any]]],
    *,
    cache_path: Path | None = None,
    offline: bool = False,
) -> dict[str, int]:
    """Fetch publication years for all PMIDs across pools, using cache_path when present."""
    years: dict[str, int] = {}
    if cache_path and cache_path.exists():
        loaded = json.loads(cache_path.read_text(encoding="utf-8"))
        years.update({str(k): int(v) for k, v in loaded.items() if v})

    needed: set[str] = set()
    for links in pools.values():
        for row in links:
            cv: ClaimVerification = row["cv"]
            for rec in list(cv.evidence) + list(cv.counterevidence):
                p = _pmid(rec)
                if p and p not in years:
                    needed.add(p)

    if needed and not offline:
        from hyparena.tools import pubmed

        pmids_sorted = sorted(needed)
        chunk = 150
        for i in range(0, len(pmids_sorted), chunk):
            meta = pubmed.fetch(pmids_sorted[i : i + chunk])
            for p, m in meta.items():
                y = str(m.get("year") or "")[:4]
                if y.isdigit():
                    years[str(p)] = int(y)

    if cache_path and years:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(dict(sorted(years.items())), indent=1) + "\n", encoding="utf-8")
    return years


def _usable_v35_weight(rec: EvidenceRecord, claim: Claim, against: bool) -> float:
    f = r32.weight_factors(rec, claim, against, v34=True)
    if not f:
        return 0.0
    vals = {k: float(f[k][1]) for k in ("design", "precision", "effect", "comparison", "context")}
    if against:
        vals["precision"] = r32.null_power(rec.n_total, rec.comparison)
        vals["effect"] = 1.0
    return math.prod(vals.values())


def build_r2_targets(
    links: list[dict[str, Any]],
    pmid_years: dict[str, int],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Build R2 targets: each dated RCT or meta-analysis on a link with >= 2 strictly earlier
    usable records from different independence groups.
    """
    targets: list[dict[str, Any]] = []
    counts = Counter()

    for entry in links:
        claim: Claim = entry["claim"]
        cv: ClaimVerification = entry["cv"]
        dated: list[dict[str, Any]] = []
        for side, recs in (("for", cv.evidence), ("against", cv.counterevidence)):
            for rec in recs:
                p = _pmid(rec)
                y = pmid_years.get(p)
                if not y:
                    counts["records_without_year"] += 1
                    continue
                w36 = r32.record_weight_v36(rec, claim, side == "against")
                w35 = _usable_v35_weight(rec, claim, side == "against")
                if w36 <= 0.0 and w35 <= 0.0:
                    counts["records_zero_weight"] += 1
                    continue
                dated.append(
                    {
                        "side": side,
                        "rec": rec,
                        "pmid": p,
                        "year": y,
                        "dsg": r3.record_design(rec),
                        "group": r32.group_key(rec),
                        "w35": w35,
                        "w36": w36,
                    }
                )
        counts["dated_usable_records"] += len(dated)

        for t in dated:
            if t["dsg"] not in ("rct", "meta_analysis"):
                continue
            prev = [r for r in dated if r["group"] != t["group"] and r["year"] < t["year"]]
            if len(prev) < 2:
                continue
            is_outcome = (getattr(claim, "role", None) == "outcome") or (claim.link == "outcome")
            targets.append(
                {
                    "sample": entry["sample"],
                    "unit": entry["unit"],
                    "claim_id": entry["claim_id"],
                    "link_key": f"{entry['unit']}|{entry['claim_id']}",
                    "target_pmid": t["pmid"],
                    "target_year": t["year"],
                    "target_design": t["dsg"],
                    "label": 1 if t["side"] == "for" else 0,
                    "outcome_link": is_outcome,
                    "claim": claim,
                    "earlier": prev,
                }
            )
    return targets, dict(counts)


def score_target(target: dict[str, Any], variant: str) -> tuple[float, dict[str, int]]:
    """Score one R2 target from its earlier records under one scoring variant.

    Variants:
      - legacy_v35_beta: v3.5 record weights + FOLD_REST=0.25 + Beta link state
      - v36_raw: record_weight_v36 + FOLD_REST=0.0 + log-LR sigmoid (no v4 filter, no v5 review dedup)
      - rules_v5_dedup: rules_v5.deduplicate_reviews_with_primary + record_weight_v36 + FOLD_REST=0.0 + log-LR
      - rules_v5_full: rules_v4._filter_records_v4 + rules_v5.deduplicate_reviews_with_primary
                       + record_weight_v36 + FOLD_REST=0.0 + log-LR
    """
    claim: Claim = target["claim"]
    earlier: list[dict[str, Any]] = target["earlier"]
    diag = {"n_before": len(earlier), "reviews_dedup": 0, "n_after": len(earlier)}

    if variant == "legacy_v35_beta":
        side = {"for": defaultdict(list), "against": defaultdict(list)}
        for r in earlier:
            if r["w35"] > 0:
                side[r["side"]][r["group"]].append(r["w35"])
        F = sum(max(ws) + 0.25 * (sum(ws) - max(ws)) for ws in side["for"].values() if ws)
        A = sum(max(ws) + 0.25 * (sum(ws) - max(ws)) for ws in side["against"].values() if ws)
        c = r32.C_ANCHOR
        return 2.0 * (c * F + 1.0) / (c * (F + A) + 2.0) - 1.0, diag

    ev = [copy.deepcopy(r["rec"]) for r in earlier if r["side"] == "for"]
    ce = [copy.deepcopy(r["rec"]) for r in earlier if r["side"] == "against"]
    cv = ClaimVerification(id=claim.id, status="supported", evidence=ev, counterevidence=ce)

    if variant == "rules_v5_full":
        cv = cv.model_copy(
            update={
                "evidence": rules_v4._filter_records_v4(cv.evidence, claim, against=False, upstream_pmids=set()),
                "counterevidence": rules_v4._filter_records_v4(cv.counterevidence, claim, against=True, upstream_pmids=set()),
            }
        )
    if variant in ("rules_v5_dedup", "rules_v5_full"):
        cvs_d, dropped = rules_v5.deduplicate_reviews_with_primary([cv])
        cv = cvs_d[0]
        diag["reviews_dedup"] = dropped

    diag["n_after"] = len(cv.evidence) + len(cv.counterevidence)
    side = {"for": defaultdict(list), "against": defaultdict(list)}
    for side_name, recs in (("for", cv.evidence), ("against", cv.counterevidence)):
        for rec in recs:
            w = r32.record_weight_v36(rec, claim, side_name == "against")
            if w > 0:
                side[side_name][r32.group_key(rec)].append(w)

    F = sum(max(ws) + r32.FOLD_REST * (sum(ws) - max(ws)) for ws in side["for"].values() if ws)
    A = sum(max(ws) + r32.FOLD_REST * (sum(ws) - max(ws)) for ws in side["against"].values() if ws)
    prob = 1.0 / (1.0 + math.exp(-r32.LOGLR_LAMBDA * (F - A)))
    return prob, diag


def compute_auc(targets: list[dict[str, Any]], scores: list[float]) -> float | None:
    pos = [(s, 0) for t, s in zip(targets, scores) if t["label"] == 1]
    neg = [(s, 0) for t, s in zip(targets, scores) if t["label"] == 0]
    return round(tied_auc(pos, neg), 4) if pos and neg else None


def cluster_boot_ci(
    targets: list[dict[str, Any]],
    scores: list[float],
    *,
    n_boot: int = 2000,
    seed: int = 0,
) -> list[float] | None:
    by_link: dict[str, list[tuple[dict[str, Any], float]]] = defaultdict(list)
    for t, s in zip(targets, scores):
        by_link[t["link_key"]].append((t, s))
    keys = sorted(by_link)
    if len(keys) < 2:
        return None
    rnd = random.Random(seed)
    vals: list[float] = []
    for _ in range(n_boot):
        smp = [item for k in (rnd.choice(keys) for _ in keys) for item in by_link[k]]
        a = compute_auc([x[0] for x in smp], [x[1] for x in smp])
        if a is not None:
            vals.append(a)
    if not vals:
        return None
    vals.sort()
    return [round(vals[int(0.025 * len(vals))], 4), round(vals[int(0.975 * len(vals)) - 1], 4)]


def paired_delta_ci(
    targets: list[dict[str, Any]],
    scores_new: list[float],
    scores_old: list[float],
    *,
    n_boot: int = 2000,
    seed: int = 1,
) -> dict[str, Any]:
    a_new = compute_auc(targets, scores_new)
    a_old = compute_auc(targets, scores_old)
    if a_new is None or a_old is None:
        return {"delta": None, "ci95": None}
    by_link: dict[str, list[tuple[dict[str, Any], float, float]]] = defaultdict(list)
    for t, sn, so in zip(targets, scores_new, scores_old):
        by_link[t["link_key"]].append((t, sn, so))
    keys = sorted(by_link)
    rnd = random.Random(seed)
    deltas: list[float] = []
    for _ in range(n_boot):
        smp = [item for k in (rnd.choice(keys) for _ in keys) for item in by_link[k]]
        an = compute_auc([x[0] for x in smp], [x[1] for x in smp])
        ao = compute_auc([x[0] for x in smp], [x[2] for x in smp])
        if an is not None and ao is not None:
            deltas.append(an - ao)
    deltas.sort()
    ci = (
        [round(deltas[int(0.025 * len(deltas))], 4), round(deltas[int(0.975 * len(deltas)) - 1], 4)]
        if deltas
        else None
    )
    return {"delta": round(a_new - a_old, 4), "ci95": ci}


def evaluate_pool(pool_name: str, targets: list[dict[str, Any]]) -> dict[str, Any]:
    variants = ("legacy_v35_beta", "v36_raw", "rules_v5_dedup", "rules_v5_full")
    scores_by_var: dict[str, list[float]] = {}
    diags_by_var: dict[str, list[dict[str, int]]] = {}
    for v in variants:
        sc_list, dg_list = [], []
        for t in targets:
            sc, dg = score_target(t, v)
            sc_list.append(sc)
            dg_list.append(dg)
        scores_by_var[v] = sc_list
        diags_by_var[v] = dg_list

    def _subset_auc(v: str, pred) -> dict[str, Any]:
        idxs = [i for i, t in enumerate(targets) if pred(t)]
        sub_t = [targets[i] for i in idxs]
        sub_s = [scores_by_var[v][i] for i in idxs]
        return {
            "n": len(sub_t),
            "for": sum(t["label"] for t in sub_t),
            "against": sum(1 - t["label"] for t in sub_t),
            "auc": compute_auc(sub_t, sub_s),
        }

    var_summary: dict[str, Any] = {}
    for v in variants:
        var_summary[v] = {
            "auc": compute_auc(targets, scores_by_var[v]),
            "ci95": cluster_boot_ci(targets, scores_by_var[v]),
            "reviews_dedup_total": sum(d["reviews_dedup"] for d in diags_by_var[v]),
            "targets_affected_by_dedup": sum(1 for d in diags_by_var[v] if d["reviews_dedup"] > 0),
            "by_design": {
                d: _subset_auc(v, lambda t, d=d: t["target_design"] == d)
                for d in ("rct", "meta_analysis")
            },
            "by_link": {
                "outcome": _subset_auc(v, lambda t: t["outcome_link"]),
                "step_or_other": _subset_auc(v, lambda t: not t["outcome_link"]),
            },
            "by_earlier_count": {
                "2-4": _subset_auc(v, lambda t: len(t["earlier"]) <= 4),
                "5-9": _subset_auc(v, lambda t: 5 <= len(t["earlier"]) <= 9),
                "10+": _subset_auc(v, lambda t: len(t["earlier"]) >= 10),
            },
        }

    frozen_sig = [
        {
            "link_key": t["link_key"],
            "target_pmid": t["target_pmid"],
            "target_year": t["target_year"],
            "target_design": t["target_design"],
            "label": t["label"],
            "earlier_pmids": sorted(r["pmid"] for r in t["earlier"]),
        }
        for t in targets
    ]
    return {
        "pool": pool_name,
        "targets_sha256": _sha256_obj(frozen_sig)[:12],
        "n_targets": len(targets),
        "n_links": len({t["link_key"] for t in targets}),
        "label_for": sum(t["label"] for t in targets),
        "label_against": sum(1 - t["label"] for t in targets),
        "earlier_records_median": (
            sorted(len(t["earlier"]) for t in targets)[len(targets) // 2] if targets else None
        ),
        "variants": var_summary,
        "paired_deltas": {
            "rules_v5_dedup_vs_v36_raw": paired_delta_ci(
                targets, scores_by_var["rules_v5_dedup"], scores_by_var["v36_raw"]
            ),
            "rules_v5_full_vs_v36_raw": paired_delta_ci(
                targets, scores_by_var["rules_v5_full"], scores_by_var["v36_raw"]
            ),
            "rules_v5_full_vs_legacy_v35": paired_delta_ci(
                targets, scores_by_var["rules_v5_full"], scores_by_var["legacy_v35_beta"]
            ),
        },
    }


def evaluate_argon_pack23(kg_dir: Path) -> dict[str, Any]:
    """Re-score Argon pack 23 (175 pairwise comparisons) under pre-v3.6 vs current v5 evidence weights."""
    d_dir = kg_dir / "reviews" / "argon" / "argon-2026-11-15"
    kd = json.loads((d_dir / "pack_23_key.json").read_text(encoding="utf-8"))
    recs = kd["records"]
    ans, task = {}, {}
    for i in (1, 2, 3):
        ans.update({p["id"]: p for p in json.loads((d_dir / f"pack_23_{i}_answer.json").read_text(encoding="utf-8"))["pairs"]})
        task.update({p["id"]: p for p in json.loads((d_dir / f"pack_23_{i}_task.json").read_text(encoding="utf-8"))["pairs"]})

    def _run(cfg: dict[str, Any]) -> dict[str, Any]:
        def _w(rid: str, factors: dict[str, float]) -> float:
            r, f = recs[rid], dict(factors)
            if r["design"] == "meta_analysis" and not r.get("certainty"):
                f["design"] = f["design"] / 0.75 * cfg["not_reported"]
            if abs(f["design"] - 2 / 3) < 1e-6 and r["design"] == "review":
                f["design"] = cfg["preclinical_review"]
            if cfg["effect_rule"] == "stated" and r["side"] == "for":
                f["effect"] = 1.0 if (r.get("effect_reported") or "").strip() else 0.5
            if r.get("context") == "class":
                f["context"] = cfg["class_weight"]
            return math.prod(f.values())

        xs, ys = [], []
        per: dict[str, list[bool]] = defaultdict(list)
        for p in kd["pairs"]:
            if p["swapped"] or p["id"] not in ans:
                continue
            t = task[p["id"]]
            wa, wb = _w(t["A"], p["factors"][0]), _w(t["B"], p["factors"][1])
            diff = math.log(wa / wb) if wa > 0 and wb > 0 else 0.0
            ours = 0 if abs(diff) < TIE_LOG else (1 if diff > 0 else -1)
            argon = {"A": 1, "B": -1, "equal": 0}[ans[p["id"]]["stronger"]]
            xs.append(argon)
            ys.append(ours)
            if argon and ours:
                per[p["stratum"]].append(argon == ours)

        ne = [(a, b) for a, b in zip(xs, ys) if a and b]
        return {
            "pairs": len(xs),
            "n_non_tied": len(ne),
            "concordance_non_tied": round(sum(a == b for a, b in ne) / len(ne), 4) if ne else None,
            "tau_b": round(float(kendalltau(xs, ys, variant="b").statistic), 4),
            "per_stratum": {
                k: {"agree": sum(v), "n": len(v), "rate": round(sum(v) / len(v), 4)}
                for k, v in sorted(per.items())
            },
        }

    from hyparena.reading import review_kind as rk

    before_cfg = {
        "not_reported": 0.75,
        "preclinical_review": 2 / 3,
        "class_weight": 1.0,
        "effect_rule": "class",
    }
    current_v5_cfg = {
        "not_reported": rk.NOT_REPORTED,
        "preclinical_review": lv.PRECLINICAL_REVIEW,
        "class_weight": r32.CLASS_WEIGHT,
        "effect_rule": r32.EFFECT_RULE,
    }
    res_before = _run(before_cfg)
    res_v5 = _run(current_v5_cfg)

    # Check pack 24 & 27 status
    p24_path = d_dir / "pack_24_check.json"
    p27_path = d_dir / "pack_27_check.json"
    return {
        "pack_23_sha256": _sha256_obj(kd["pairs"])[:12],
        "before_2026_11_15": res_before,
        "current_v5_weights": res_v5,
        "current_v5_params": current_v5_cfg | {"fold_rest": r32.FOLD_REST, "loglr_lambda": r32.LOGLR_LAMBDA},
        "pack_24_v4_multipliers": {
            "exists": p24_path.exists(),
            "status": "archived_partial_adoption",
            "note": (
                "F2 (preclinical review 1/3), F7 (class 0.75), F8 (FOLD_REST=0.0), F9 (LOGLR_LAMBDA=1.6) "
                "remain active inside rules_v32.record_weight_v36 used by rules_v5; external v4 I/feasibility "
                "multipliers were removed in v5 (replaced by orthogonal adequacy_v5 and feasibility_v5)."
            ),
        },
        "pack_27_mcid_and_multipliers": {
            "exists": p27_path.exists(),
            "status": "partially_retained_mcid_only",
            "note": (
                "MCID catalog anchors remain in v3_extra.precision_diagnostic (used by adequacy_v5); "
                "external I multipliers from v4 are retired in v5."
            ),
        },
    }


def render_report(summary: dict[str, Any]) -> str:
    lines = [
        "# Stage 5 Re-measurement on Method v5 (`rules_v5`) · 2026-12-15",
        "",
        "Zero-LLM re-measurement of the objective temporal benchmark **R2** (later RCT / meta-analysis",
        "predicted from strictly earlier independent records on the same link) and **Argon Pack 23**",
        "(175 pairwise evidence-strength comparisons) under current `rules_v5` (`rules_v4._filter_records_v4`",
        "+ `rules_v5.deduplicate_reviews_with_primary` + `rules_v32.record_weight_v36` + `FOLD_REST=0.0`).",
        "",
        "> **Note on local pool scope:** The legacy Drive-archived `run_{1..5}_v10.json` / `run_{1..5}_cur.json` / `run_60.json`",
        "> files are gitignored and not stored in git. This re-measurement runs on all three full verification pools",
        "> stored in `longevity-kg`: `reread_v11_cal_pros` (326 links), `crosslink_v13_pros` (102 links), and `cal_n15x_v17` (31 links),",
        "> with publication years cached in `pmid_years_cache.json` for 100% offline reproducibility.",
        "",
        "## 1. Objective R2 Results by Pool & Scoring Variant",
        "",
        "| Pool | SHA-256 | Targets (for/against) | Links | `legacy_v35_beta` AUC | `v36_raw` AUC | `rules_v5_dedup` AUC | `rules_v5_full` AUC [95% CI] | Reviews deduped | Δ (`v5_full - v36_raw`) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, p in summary["r2_pools"].items():
        v = p["variants"]
        d_full = p["paired_deltas"]["rules_v5_full_vs_v36_raw"]
        ci = v["rules_v5_full"]["ci95"]
        ci_str = f"[{ci[0]:.3f}, {ci[1]:.3f}]" if ci else "—"
        delta_str = (
            f"{d_full['delta']:+.4f} [{d_full['ci95'][0]:+.3f}, {d_full['ci95'][1]:+.3f}]"
            if d_full["delta"] is not None and d_full["ci95"]
            else "—"
        )
        lines.append(
            f"| `{name}` | `{p['targets_sha256']}` | {p['n_targets']} ({p['label_for']}/{p['label_against']}) "
            f"| {p['n_links']} | {v['legacy_v35_beta']['auc']} | {v['v36_raw']['auc']} "
            f"| {v['rules_v5_dedup']['auc']} | **{v['rules_v5_full']['auc']}** {ci_str} "
            f"| {v['rules_v5_full']['reviews_dedup_total']} ({v['rules_v5_full']['targets_affected_by_dedup']} targets) "
            f"| {delta_str} |"
        )

    lines.extend(["", "### Breakdown of `rules_v5_full` by Target Design & Link Type", ""])
    lines.append("| Pool | RCT targets (AUC) | Meta-analysis targets (AUC) | Outcome links (AUC) | Step/other links (AUC) |")
    lines.append("|---|---|---|---|---|")
    for name, p in summary["r2_pools"].items():
        vf = p["variants"]["rules_v5_full"]
        rct = vf["by_design"]["rct"]
        ma = vf["by_design"]["meta_analysis"]
        outc = vf["by_link"]["outcome"]
        step = vf["by_link"]["step_or_other"]
        lines.append(
            f"| `{name}` | {rct['n']} ({rct['auc']}) | {ma['n']} ({ma['auc']}) "
            f"| {outc['n']} ({outc['auc']}) | {step['n']} ({step['auc']}) |"
        )

    p23 = summary["argon_pack23"]
    b23 = p23["before_2026_11_15"]
    c23 = p23["current_v5_weights"]
    lines.extend(
        [
            "",
            "## 2. Argon Pack 23 (`175` Pairwise Comparisons) under Current v5 Evidence Weights",
            "",
            f"- Pack 23 SHA-256: `{p23['pack_23_sha256']}`",
            f"- Pre-2026-11-15 weights: concordance (non-tied) = **{b23['concordance_non_tied']}** (`n={b23['n_non_tied']}`), Kendall τ_b = `{b23['tau_b']}`",
            f"- Current v5 weights (`record_weight_v36`, `PRECLINICAL_REVIEW={p23['current_v5_params']['preclinical_review']:.3f}`, "
            f"`CLASS_WEIGHT={p23['current_v5_params']['class_weight']}`, `FOLD_REST={p23['current_v5_params']['fold_rest']}`, "
            f"`LOGLR_LAMBDA={p23['current_v5_params']['loglr_lambda']}`): concordance (non-tied) = **{c23['concordance_non_tied']}** "
            f"(`n={c23['n_non_tied']}`), Kendall τ_b = `{c23['tau_b']}`",
            "",
            "| Stratum | Pre-2026-11-15 | Current v5 weights |",
            "|---|---:|---:|",
        ]
    )
    for st in sorted(c23["per_stratum"]):
        sb = b23["per_stratum"].get(st, {})
        sc = c23["per_stratum"][st]
        lines.append(
            f"| `{st}` | {sb.get('agree', 0)}/{sb.get('n', 0)} ({sb.get('rate', 0):.3f}) "
            f"| {sc['agree']}/{sc['n']} ({sc['rate']:.3f}) |"
        )

    lines.extend(
        [
            "",
            "## 3. Disposition of Legacy v4 Multiplier Packs (Argon 24 & 27)",
            "",
            f"- **Argon Pack 24:** `{p23['pack_24_v4_multipliers']['status']}` — {p23['pack_24_v4_multipliers']['note']}",
            f"- **Argon Pack 27:** `{p23['pack_27_mcid_and_multipliers']['status']}` — {p23['pack_27_mcid_and_multipliers']['note']}",
            "",
        ]
    )
    return "\n".join(lines)


def run_recheck(kg_dir: Path, out_dir: Path, *, offline: bool = False) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_path = out_dir / "pmid_years_cache.json"
    pools = load_pools(kg_dir)
    pmid_years = resolve_pmid_years(pools, cache_path=cache_path, offline=offline)

    r2_results: dict[str, Any] = {}
    pool_counts: dict[str, Any] = {}
    for name, links in pools.items():
        targets, counts = build_r2_targets(links, pmid_years)
        pool_counts[name] = counts
        r2_results[name] = evaluate_pool(name, targets)

    p23 = evaluate_argon_pack23(kg_dir)
    summary = {
        "benchmark": "stage5_r2_v5_recheck",
        "method_version": "v5",
        "pmid_years_cached": len(pmid_years),
        "pool_counts": pool_counts,
        "r2_pools": r2_results,
        "argon_pack23": p23,
    }
    (out_dir / "r2_v5_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out_dir / "README.md").write_text(render_report(summary), encoding="utf-8")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 5 R2 + Argon 23 re-measurement on Method v5.")
    ap.add_argument("--kg-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--offline", action="store_true", help="Do not call PubMed; rely solely on pmid_years_cache.json.")
    args = ap.parse_args()
    summary = run_recheck(args.kg_dir, args.out_dir, offline=args.offline)
    for name, p in summary["r2_pools"].items():
        v = p["variants"]
        print(
            f"{name:22s} | n={p['n_targets']:3d} ({p['label_for']}/{p['label_against']}) "
            f"| v35={v['legacy_v35_beta']['auc']} | v36={v['v36_raw']['auc']} "
            f"| v5_dedup={v['rules_v5_dedup']['auc']} | v5_full={v['rules_v5_full']['auc']} "
            f"| deduped={v['rules_v5_full']['reviews_dedup_total']}"
        )
    c23 = summary["argon_pack23"]["current_v5_weights"]
    print(f"Argon Pack 23 (v5 weights): concordance={c23['concordance_non_tied']} (n={c23['n_non_tied']}), tau_b={c23['tau_b']}")


if __name__ == "__main__":
    main()
