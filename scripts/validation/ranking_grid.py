"""Synthetic ranking & pool-invariance grid for Stage 9 (`aspid_v3.rank_v5`): answers known by construction.

Tests 60 synthetic hypothesis pools across all 3 Method v5 ASPID profiles (`evidence`, `funding`,
`frontier`) covering 5 invariance & dominance families:

  1. `permutation` (15 pools):
       Reorders input hypotheses (reverse, cyclic, seeded shuffles).
       Expected: exact pool-order invariance of `expected[h]`, `p_best[h]`, `p_topk[h]`, and `order`.
  2. `dominated_distractors` (15 pools):
       Adds 1, 3, or 5 strictly dominated distractors to a base pool.
       Expected: `expected[h]` and relative order of all base hypotheses stay unchanged; dominated
       distractors rank strictly below every dominating hypothesis (`p_win == 1.0`) and bottom-most
       when globally dominated.
  3. `non_dominated_additions` (10 pools):
       Adds strong or tradeoff non-dominated contenders (e.g. frontier-heavy vs funding-heavy).
       Expected: `expected[h]` of every original hypothesis is strictly invariant (fixed scales),
       and relative order of original hypotheses satisfies Independence of Irrelevant Alternatives (IIA).
  4. `strict_dominance` (10 pools):
       Explicit Pareto dominance chains (`H1 > H2 > H3 > H4 > H5`) and single-axis dominance pairs
       across every v5 indicator (`chain_state`, `I`, `adequacy`, `feasibility`, `W`, `N_score`).
       Expected: `expected[dom] > expected[sub]` and pairwise win probability `== 1.0`.
  5. `gate_and_missing` (10 pools):
       Adds `gate="filtered"` items (must be excluded with zero effect on ranked hypotheses) and
       tests mixed v5.2 continuous `N_score` / legacy ordinal `N` pools.

Usage:
    python -m scripts.validation.ranking_grid build --out grid.json
    python -m scripts.validation.ranking_grid evaluate grid.json --out baseline_v5.json
    python -m scripts.validation.ranking_grid score grid.json baseline_v5.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
from pathlib import Path
from typing import Any

from hyparena.scoring import aspid_v3

PROFILES = ("evidence", "funding", "frontier")
ADEQUACY_LEVELS = ("flawed", "indirect_animal", "indirect_human_proxy", "direct_partial", "direct_rigorous")
W_LEVELS = ("local", "organ", "hallmark")
DESIGN_LEVELS = ("none", "cells", "animal", "observational", "review", "non_randomised", "meta_analysis", "rct")
ENDPOINT_LEVELS = ("biomarker", "patient_reported", "function", "clinical_event")
AI_LEVELS = ("none", "analysis", "in_the_loop", "intervention")
NOVELTY_LEVELS = ("new_context", "translation", "analog", "new_mechanism", "new_combination", "new_link")


def _make_item(
    *,
    gate: str = "pass",
    P: float = 0.85,
    chain_state: float = 0.4,
    I: float = 0.6,
    headroom_I: float = 0.8,
    adequacy: str = "direct_partial",
    feasibility: float = 0.7,
    scope: str = "organ",
    N_score: float | None = 0.6,
    N: str | None = "new_mechanism",
    trend_pubmed: float = 0.3,
    ai_role: str = "none",
    endpoint_clinical: str = "function",
    best_design_outcome: str = "animal",
    independent_outcome: float = 2.0,
) -> dict[str, Any]:
    v5 = {
        "gate": gate,
        "P": P,
        "scope": scope,
        "I": I,
        "headroom_I": headroom_I,
        "adequacy": adequacy,
    }
    extra: dict[str, Any] = {
        "chain_state": chain_state,
        "feasibility": feasibility,
        "trend_pubmed": trend_pubmed,
        "ai_role": ai_role,
        "endpoint_clinical": endpoint_clinical,
        "best_design_outcome": best_design_outcome,
        "independent_outcome": independent_outcome,
        "N": N,
    }
    if N_score is not None:
        extra["N_score"] = N_score
    return {"v5": v5, "extra": extra}


def _base_pool(rng: random.Random, n: int, use_v52_n: bool = True) -> dict[str, dict[str, Any]]:
    pool: dict[str, dict[str, Any]] = {}
    for i in range(n):
        hid = f"H{i + 1:02d}"
        pool[hid] = _make_item(
            chain_state=round(rng.uniform(-0.3, 0.85), 3),
            I=round(rng.uniform(0.15, 0.90), 3),
            adequacy=ADEQUACY_LEVELS[rng.randrange(1, len(ADEQUACY_LEVELS))],
            feasibility=round(rng.uniform(0.25, 0.95), 3),
            scope=W_LEVELS[rng.randrange(len(W_LEVELS))],
            N_score=round(rng.uniform(0.15, 0.95), 3) if use_v52_n else None,
            N=NOVELTY_LEVELS[rng.randrange(len(NOVELTY_LEVELS))],
            trend_pubmed=round(rng.uniform(-0.2, 1.1), 3),
            ai_role=AI_LEVELS[rng.randrange(len(AI_LEVELS))],
            endpoint_clinical=ENDPOINT_LEVELS[rng.randrange(len(ENDPOINT_LEVELS))],
            best_design_outcome=DESIGN_LEVELS[rng.randrange(1, len(DESIGN_LEVELS))],
            independent_outcome=float(rng.randrange(0, 6)),
        )
    return pool


def _strictly_dominated_item(pool: dict[str, dict[str, Any]], idx: int, use_v52_n: bool = True) -> dict[str, Any]:
    """Construct a hypothesis strictly worse than the minimum of `pool` on cardinal axes and at the floor on ordinal axes."""
    min_cs = min(v["extra"]["chain_state"] for v in pool.values())
    min_i = min(v["v5"]["I"] for v in pool.values())
    min_f = min(v["extra"]["feasibility"] for v in pool.values())
    min_t = min(v["extra"]["trend_pubmed"] for v in pool.values())
    min_n = min((v["extra"].get("N_score") or 0.1) for v in pool.values())
    return _make_item(
        chain_state=round(max(-1.0, min_cs - 0.15 - 0.02 * idx), 3),
        I=round(max(0.0, min_i - 0.10 - 0.01 * idx), 3),
        adequacy="flawed",
        feasibility=round(max(0.0, min_f - 0.15 - 0.01 * idx), 3),
        scope="local",
        N_score=round(max(0.0, min_n - 0.10 - 0.01 * idx), 3) if use_v52_n else None,
        N="new_context",
        trend_pubmed=round(max(-0.5, min_t - 0.2), 3),
        ai_role="none",
        endpoint_clinical="biomarker",
        best_design_outcome="none",
        independent_outcome=0.0,
    )


def build_grid() -> dict[str, Any]:
    """Deterministically build 60 synthetic pool-invariance & dominance test cases."""
    rng = random.Random(20261215)
    cases: list[dict[str, Any]] = []
    idx = 0

    def add_case(
        *,
        family: str,
        factors: dict[str, Any],
        base_pool: dict[str, dict[str, Any]],
        perturbed_pool: dict[str, dict[str, Any]] | None,
        dominance_pairs: list[list[str]] | None = None,
        bottom_ids: list[str] | None = None,
        excluded_ids: list[str] | None = None,
        expect_iia: bool = True,
        expect_exact_probs: bool = False,
    ) -> None:
        nonlocal idx
        idx += 1
        cases.append(
            {
                "case_id": f"RNK-{idx:03d}",
                "family": family,
                "factors": factors,
                "base_pool": base_pool,
                "perturbed_pool": perturbed_pool,
                "expected": {
                    "dominance_pairs": dominance_pairs or [],
                    "bottom_ids": bottom_ids or [],
                    "excluded_ids": excluded_ids or [],
                    "expect_iia": expect_iia,
                    "expect_exact_probs": expect_exact_probs,
                },
            }
        )

    # 1. Permutation family: 15 pools (5 sizes x 3 permutation kinds)
    for size in (5, 6, 7, 8, 10):
        base = _base_pool(rng, size)
        keys = list(base.keys())
        perms = {
            "reverse": list(reversed(keys)),
            "cyclic": keys[size // 2:] + keys[:size // 2],
            "shuffle": rng.sample(keys, len(keys)),
        }
        for pkind, order in perms.items():
            pert = {k: base[k] for k in order}
            add_case(
                family="permutation",
                factors={"family": "permutation", "pool_size": size, "perturbation": pkind},
                base_pool=base,
                perturbed_pool=pert,
                expect_iia=True,
                expect_exact_probs=True,
            )

    # 2. Dominated distractors family: 15 pools (5 base sizes x 3 distractor counts: 1, 3, 5)
    for size in (5, 6, 7, 8, 9):
        base = _base_pool(rng, size)
        for n_dom in (1, 3, 5):
            pert = dict(base)
            dom_ids: list[str] = []
            pairs: list[list[str]] = []
            for j in range(n_dom):
                did = f"DOM{j + 1}"
                pert[did] = _strictly_dominated_item(base, j)
                dom_ids.append(did)
                for hk in base:
                    pairs.append([hk, did])
            add_case(
                family="dominated_distractors",
                factors={"family": "dominated_distractors", "pool_size": size, "perturbation": f"add_{n_dom}_dom"},
                base_pool=base,
                perturbed_pool=pert,
                dominance_pairs=pairs,
                bottom_ids=dom_ids,
                expect_iia=True,
                expect_exact_probs=True,
            )

    # 3. Non-dominated contender additions: 10 pools (5 sizes x 2 contender profiles)
    for size in (5, 6, 7, 8, 9):
        base = _base_pool(rng, size)
        for kind in ("frontier_star", "funding_star"):
            pert = dict(base)
            if kind == "frontier_star":
                pert["ADD1"] = _make_item(
                    chain_state=0.75, I=0.85, adequacy="direct_partial", feasibility=0.30,
                    scope="hallmark", N_score=0.98, trend_pubmed=1.2, ai_role="in_the_loop",
                    endpoint_clinical="clinical_event", best_design_outcome="animal", independent_outcome=3.0,
                )
            else:
                pert["ADD1"] = _make_item(
                    chain_state=0.80, I=0.75, adequacy="direct_rigorous", feasibility=0.98,
                    scope="organ", N_score=0.10, trend_pubmed=0.8, ai_role="analysis",
                    endpoint_clinical="clinical_event", best_design_outcome="rct", independent_outcome=5.0,
                )
            add_case(
                family="non_dominated_additions",
                factors={"family": "non_dominated_additions", "pool_size": size, "perturbation": kind},
                base_pool=base,
                perturbed_pool=pert,
                expect_iia=True,
                expect_exact_probs=False,  # a strong contender legitimately shifts p_topk/p_best of leaders
            )

    # 4. Strict Pareto dominance chains & single-axis ladders: 10 pools
    # 4a. 4 full Pareto chains across 5 levels
    for c_i in range(4):
        chain_pool = {}
        for r in range(5):
            frac = (4 - r) / 4.0  # H01 strongest -> H05 weakest
            chain_pool[f"H{r + 1:02d}"] = _make_item(
                chain_state=round(-0.4 + 1.2 * frac + 0.01 * c_i, 3),
                I=round(0.1 + 0.8 * frac, 3),
                adequacy=ADEQUACY_LEVELS[4 - r],
                feasibility=round(0.15 + 0.8 * frac, 3),
                scope=W_LEVELS[min(2, (4 - r) // 2)],
                N_score=round(0.1 + 0.85 * frac, 3),
                trend_pubmed=round(-0.2 + 1.4 * frac, 3),
                ai_role=AI_LEVELS[min(3, 4 - r)],
                endpoint_clinical=ENDPOINT_LEVELS[min(3, 4 - r)],
                best_design_outcome=DESIGN_LEVELS[min(7, 1 + (4 - r) * 2)],
                independent_outcome=float(4 - r),
            )
        pairs = [[f"H{a:02d}", f"H{b:02d}"] for a in range(1, 6) for b in range(a + 1, 6)]
        add_case(
            family="strict_dominance",
            factors={"family": "strict_dominance", "pool_size": 5, "perturbation": f"pareto_chain_{c_i + 1}"},
            base_pool=chain_pool,
            perturbed_pool=None,
            dominance_pairs=pairs,
            expect_iia=True,
            expect_exact_probs=False,
        )

    # 4b. 6 single-axis dominance ladders (one per primary v5 axis; all other axes held identical)
    axis_ladders: list[tuple[str, list[dict[str, Any]]]] = [
        ("chain_state", [{"chain_state": 0.8}, {"chain_state": 0.4}, {"chain_state": 0.0}, {"chain_state": -0.4}]),
        ("I", [{"I": 0.9}, {"I": 0.6}, {"I": 0.3}, {"I": 0.05}]),
        ("adequacy", [{"adequacy": lvl} for lvl in reversed(ADEQUACY_LEVELS)]),
        ("feasibility", [{"feasibility": 0.95}, {"feasibility": 0.70}, {"feasibility": 0.45}, {"feasibility": 0.20}]),
        ("W", [{"scope": "hallmark"}, {"scope": "organ"}, {"scope": "local"}]),
        ("N_score", [{"N_score": 0.95}, {"N_score": 0.65}, {"N_score": 0.35}, {"N_score": 0.05}]),
    ]
    for axis_name, steps in axis_ladders:
        ladder_pool = {f"H{i + 1:02d}": _make_item(**kw) for i, kw in enumerate(steps)}
        pairs = [[f"H{a:02d}", f"H{b:02d}"] for a in range(1, len(steps) + 1) for b in range(a + 1, len(steps) + 1)]
        add_case(
            family="strict_dominance",
            factors={"family": "strict_dominance", "pool_size": len(steps), "perturbation": f"axis_{axis_name}"},
            base_pool=ladder_pool,
            perturbed_pool=None,
            dominance_pairs=pairs,
            expect_iia=True,
            expect_exact_probs=False,
        )

    # 5. Gate filtering & legacy/v5.2 novelty pools: 10 pools
    for g_i in range(6):
        base = _base_pool(rng, 5 + (g_i % 3))
        pert = dict(base)
        excl = []
        for f_j in range(1 + (g_i % 3)):
            fid = f"FILT{f_j + 1}"
            # Even with top scores on every axis, gate="filtered" MUST be excluded!
            pert[fid] = _make_item(
                gate="filtered", chain_state=0.99, I=0.99, adequacy="direct_rigorous",
                feasibility=0.99, scope="hallmark", N_score=0.99,
            )
            excl.append(fid)
        add_case(
            family="gate_and_missing",
            factors={"family": "gate_and_missing", "pool_size": len(base), "perturbation": f"filtered_{len(excl)}"},
            base_pool=base,
            perturbed_pool=pert,
            excluded_ids=excl,
            expect_iia=True,
            expect_exact_probs=True,
        )

    # 4 legacy ordinal N pools (no N_score) verifying permutation & dominated-distractor invariance on ordinal N
    for leg_i in range(4):
        base = _base_pool(rng, 6, use_v52_n=False)
        if leg_i < 2:
            keys = list(reversed(list(base.keys())))
            pert = {k: base[k] for k in keys}
            add_case(
                family="gate_and_missing",
                factors={"family": "gate_and_missing", "pool_size": 6, "perturbation": f"legacy_n_perm_{leg_i + 1}"},
                base_pool=base,
                perturbed_pool=pert,
                expect_iia=True,
                expect_exact_probs=True,
            )
        else:
            pert = dict(base)
            pert["DOM1"] = _strictly_dominated_item(base, 0, use_v52_n=False)
            pairs = [[hk, "DOM1"] for hk in base]
            add_case(
                family="gate_and_missing",
                factors={"family": "gate_and_missing", "pool_size": 6, "perturbation": f"legacy_n_dom_{leg_i - 1}"},
                base_pool=base,
                perturbed_pool=pert,
                dominance_pairs=pairs,
                bottom_ids=["DOM1"],
                expect_iia=True,
                expect_exact_probs=True,
            )

    return {
        "name": "ranking-aspid-invariance-grid",
        "version": "v5-2026-12-15",
        "n_cases": len(cases),
        "profiles": list(PROFILES),
        "cases": cases,
    }


def _to_rank_input(pool: dict[str, dict[str, Any]]) -> dict[str, tuple[dict, dict]]:
    return {k: (v["v5"], v["extra"]) for k, v in pool.items()}


def _run_pool(pool: dict[str, dict[str, Any]], K: int = 3000, seed: int = 42) -> dict[str, Any]:
    out: dict[str, Any] = {}
    inp = _to_rank_input(pool)
    for prof in PROFILES:
        res = aspid_v3.rank_v5(inp, prof, K=K, seed=seed)
        assert res is not None
        out[prof] = {
            "order": list(res.order),
            "expected": {k: round(float(v), 6) for k, v in res.expected.items()},
            "p_best": {k: round(float(v), 6) for k, v in res.p_best.items()},
            "p_topk": {k: round(float(v), 6) for k, v in res.p_topk.items()},
            "pairwise": {k: {k2: round(float(v2), 6) for k2, v2 in d2.items()} for k, d2 in res.pairwise.items()},
        }
    return out


def evaluate_grid(grid: dict[str, Any], K: int = 3000, seed: int = 42) -> dict[str, Any]:
    """Run `aspid_v3.rank_v5` across all pools and profiles."""
    preds: dict[str, Any] = {}
    for case in grid["cases"]:
        cid = case["case_id"]
        preds[cid] = {
            "base": _run_pool(case["base_pool"], K=K, seed=seed),
            "perturbed": _run_pool(case["perturbed_pool"], K=K, seed=seed) if case["perturbed_pool"] is not None else None,
        }
    return {"engine": "aspid_v3.rank_v5", "K": K, "seed": seed, "n_cases": len(preds), "predictions": preds}


def _profile_has_axis(profile: str, axis_name: str) -> bool:
    prof_spec = aspid_v3.load(aspid_v3.PROFILES_V5)[profile][1]
    key = "N" if axis_name == "N_score" else axis_name
    return key in prof_spec


def score_grid(grid: dict[str, Any], pred_doc: dict[str, Any], tol: float = 1e-6) -> dict[str, Any]:
    """Score pool invariance, IIA, gate exclusion, and strict Pareto dominance across every family and profile."""
    preds = pred_doc["predictions"]
    by_family: dict[str, list[bool]] = collections.defaultdict(list)
    by_profile: dict[str, list[bool]] = collections.defaultdict(list)
    by_property: dict[str, list[bool]] = collections.defaultdict(list)
    failures: list[str] = []

    def record(prop: str, cond: bool, msg: str) -> bool:
        by_property[prop].append(bool(cond))
        if not cond:
            failures.append(f"[{prop}] {msg}")
        return bool(cond)

    passed_cases = 0
    for case in grid["cases"]:
        cid = case["case_id"]
        fam = case["family"]
        exp = case["expected"]
        p_case = preds[cid]
        case_ok = True

        for prof in PROFILES:
            prof_ok = True
            base_r = p_case["base"][prof]
            pert_r = p_case["perturbed"][prof] if p_case["perturbed"] is not None else None
            base_keys = list(case["base_pool"].keys())

            if pert_r is not None:
                # 1. Expected utility pool invariance on all base hypotheses
                exp_inv = all(abs(base_r["expected"][h] - pert_r["expected"][h]) <= tol for h in base_keys)
                prof_ok &= record("expected_pool_invariance", exp_inv, f"{cid}/{prof}: expected shifted")

                # 2. IIA: relative order of base hypotheses preserved
                base_ord = [h for h in base_r["order"] if h in base_keys]
                pert_ord = [h for h in pert_r["order"] if h in base_keys]
                if exp["expect_iia"]:
                    # Allow ties only when expected utilities are equal within tol
                    iia_ok = True
                    for i, ha in enumerate(base_ord):
                        for hb in base_ord[i + 1:]:
                            if base_r["expected"][ha] > base_r["expected"][hb] + tol:
                                if pert_ord.index(ha) > pert_ord.index(hb):
                                    iia_ok = False
                    prof_ok &= record("iia_relative_order", iia_ok, f"{cid}/{prof}: base={base_ord} pert={pert_ord}")

                # 3. Exact probability invariance (for permutations, dominated distractors, filtered items)
                if exp["expect_exact_probs"]:
                    prob_inv = all(
                        abs(base_r["p_best"][h] - pert_r["p_best"][h]) <= tol
                        and abs(base_r["p_topk"][h] - pert_r["p_topk"][h]) <= tol
                        for h in base_keys
                    )
                    prof_ok &= record("prob_invariance", prob_inv, f"{cid}/{prof}: p_best/p_topk shifted")

                # 4. Excluded gate="filtered" items absent
                if exp["excluded_ids"]:
                    excl_ok = all(eid not in pert_r["expected"] and eid not in pert_r["order"] for eid in exp["excluded_ids"])
                    prof_ok &= record("gate_exclusion", excl_ok, f"{cid}/{prof}: filtered item leaked into ranking")

                # 5. Globally dominated distractors placed strictly at bottom
                if exp["bottom_ids"]:
                    tail = set(pert_r["order"][-len(exp["bottom_ids"]):])
                    bot_ok = tail == set(exp["bottom_ids"])
                    prof_ok &= record("dominated_at_bottom", bot_ok, f"{cid}/{prof}: tail={tail} expected={exp['bottom_ids']}")

            # 6. Strict dominance pairs
            target_r = pert_r if pert_r is not None else base_r
            pert_name = str(case["factors"].get("perturbation") or "")
            if exp["dominance_pairs"]:
                if pert_name.startswith("axis_"):
                    axis_name = pert_name.replace("axis_", "", 1)
                    if _profile_has_axis(prof, axis_name):
                        dom_ok = all(
                            target_r["expected"][a] > target_r["expected"][b] + tol
                            and target_r["pairwise"][a][b] >= 1.0 - tol
                            for a, b in exp["dominance_pairs"]
                        )
                        prof_ok &= record("strict_dominance", dom_ok, f"{cid}/{prof} ({axis_name}): dominance violated")
                    else:
                        # Axis not in this profile -> hypotheses are identical under this profile
                        tie_ok = all(
                            abs(target_r["expected"][a] - target_r["expected"][b]) <= tol
                            for a, b in exp["dominance_pairs"]
                        )
                        prof_ok &= record("unused_axis_neutral", tie_ok, f"{cid}/{prof} ({axis_name}): unused axis shifted score")
                else:
                    dom_ok = all(
                        target_r["expected"][a] > target_r["expected"][b] + tol
                        and target_r["pairwise"][a][b] >= 1.0 - tol
                        for a, b in exp["dominance_pairs"]
                    )
                    prof_ok &= record("strict_dominance", dom_ok, f"{cid}/{prof}: Pareto dominance violated")

            by_profile[prof].append(prof_ok)
            case_ok &= prof_ok

        by_family[fam].append(case_ok)
        if case_ok:
            passed_cases += 1

    return {
        "n_cases": len(grid["cases"]),
        "cases_passed": passed_cases,
        "case_pass_rate": round(passed_cases / len(grid["cases"]), 4),
        "by_family": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_family.items())},
        "by_profile": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_profile.items())},
        "by_property": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_property.items())},
        "failures": failures[:20],
    }


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 9 synthetic ASPID ranking pool-invariance grid")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--out", required=True)
    p_eval = sub.add_parser("evaluate")
    p_eval.add_argument("grid")
    p_eval.add_argument("--out", required=True)
    p_eval.add_argument("--K", type=int, default=3000)
    p_score = sub.add_parser("score")
    p_score.add_argument("grid")
    p_score.add_argument("predictions")
    p_score.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "build":
        g = build_grid()
        raw = json.dumps(g, indent=2, ensure_ascii=False) + "\n"
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(raw, encoding="utf-8")
        print(f"Built {g['n_cases']} pools -> {args.out} (sha256={_sha256_text(raw)[:12]})")
    elif args.cmd == "evaluate":
        g = json.loads(Path(args.grid).read_text(encoding="utf-8"))
        res = evaluate_grid(g, K=args.K)
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_cases']} pools -> {args.out}")
    else:
        g = json.loads(Path(args.grid).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_grid(g, p)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
