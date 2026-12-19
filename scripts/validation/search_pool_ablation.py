"""Stage 3 Search Pool Expansion Ablation (`S0 -> S1 -> S2 -> S3`, $0, strictly `as_of=T`).

Paired ablation on the exact same 30 domain-stratified targets (5/domain across 6 domains)
from `search-benchmark-2026-12-15/benchmark.json` + all 20 `post_T_leakage` traps:
  - S0: naive PubMed baseline (`words[:7]`, `words[:4]`, retmax=120) + MedCPT+BM25 RRF
  - S1: concept/MeSH decomposition + primary-only queries + review-backfill + MedCPT+BM25 RRF
  - S2: S1 + review-donor ref mining (`pubmed_pubmed_refs` from pre-T reviews) +
        MedCPT-seed `elink` expansion (`pubmed_pubmed` Related Articles + refs + citedin, <= T)
  - S3: S2 + external sources (`OpenAlex`, `CT.gov`, `Europe PMC` circuit-breaker, `DrugAge`)
        with protected entry into MedCPT+BM25 RRF reranking + primary-first/review-backfill

Usage:
    python -m scripts.validation.search_pool_ablation \
        ../longevity-kg/reviews/benchmarks/search-benchmark-2026-12-15/benchmark.json \
        --out-dir ../longevity-kg/reviews/benchmarks/search-benchmark-2026-12-15 \
        --per-domain 5
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from hyparena.search import medcpt, pool_expand as pe, search_rank
from hyparena.tools import pubmed
from scripts.validation.search_bench import score_search
from scripts.validation.search_live_baseline import _pubmed_query_variants, _select_stratified


def _rerank_and_select(
    q_raw: str,
    pool_pmids: list[str],
    recs: dict[str, dict[str, Any]],
    reranker,
    *,
    primary_first: bool = True,
    max_medcpt_candidates: int = 140,
    protected_pmids: set[str] | None = None,
    mc_cache: dict[str, float] | None = None,
) -> list[str]:
    """BM25 + MedCPT-CE RRF reranking over `pool_pmids` with protected external-source entry,
    per-target MedCPT score caching (avoids re-scoring the same PMID across S0..S3), and
    optional primary-first + review-backfill ordering.
    """
    if not pool_pmids:
        return []
    uniq = list(dict.fromkeys(pool_pmids))
    q_terms = search_rank.query_terms([q_raw])
    doc_toks = {p: search_rank.tokens(medcpt.doc_text(recs.get(p))) for p in uniq}
    bm_order = search_rank.bm25(q_terms, doc_toks)

    if reranker is None:
        ranked = bm_order
    else:
        cache = mc_cache if mc_cache is not None else {}
        prot = [p for p in (protected_pmids or ()) if p in recs]
        top_bm = bm_order[:max_medcpt_candidates]
        to_score = list(dict.fromkeys(top_bm + [p for p in prot if p not in top_bm]))
        missing = [p for p in to_score if p not in cache]
        if missing:
            docs = [medcpt.doc_text(recs.get(p)) for p in missing]
            raw_sc = reranker.score_pairs(q_raw, docs)
            for p, s in zip(missing, raw_sc):
                cache[p] = float(s)
        mc_scores = {p: cache[p] for p in to_score if p in cache}
        fused = medcpt.fuse_order_and_scores([p for p in bm_order if p in mc_scores], mc_scores)
        tail = [p for p in bm_order if p not in mc_scores]
        ranked = fused + tail

    if not primary_first:
        return ranked
    return pe.select_primary_first_with_review_backfill(ranked, recs, len(ranked))


def _fmt_preds(order: list[str], recs: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"pmid": p, "pub_date": (recs.get(p) or {}).get("date", "")} for p in order]


def run_ablation(
    bench_path: Path,
    out_dir: Path,
    *,
    per_domain: int = 5,
    use_mesh: bool = True,
) -> dict[str, Any]:
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    subset = _select_stratified(bench, per_domain=per_domain)
    reranker = medcpt.get_reranker() if medcpt.is_available() else None

    stage_names = ("S0_naive_baseline", "S1_pico_primary_first", "S2_graph_and_review_donor", "S3_multi_source_protected")
    preds_by_stage: dict[str, dict[str, list[dict[str, Any]]]] = {s: {} for s in stage_names}
    ceilings_by_stage: dict[str, list[float]] = {s: [] for s in stage_names}
    pool_sizes_by_stage: dict[str, list[int]] = {s: [] for s in stage_names}
    review_share_top45: dict[str, list[float]] = {s: [] for s in stage_names}

    # Track unique gold hits contributed by each mechanism
    gold_hits_by_origin = Counter()
    unique_gold_by_stage_add = Counter()
    source_counts_total = Counter()
    epmc_consecutive_empty = 0
    epmc_disabled = False

    t0 = time.time()
    per_target_diag: list[dict[str, Any]] = []

    for idx, target in enumerate(subset, start=1):
        tid = target["target_id"]
        cutoff = target["as_of"]
        q_raw = target["query"]
        gold_set = {g["pmid"] for g in target["gold_studies"]}

        # Shared pubmed abstract & MedCPT score cache for this target
        recs: dict[str, dict[str, Any]] = {}
        mc_cache: dict[str, float] = {}

        def _ensure_recs(pmids: list[str]) -> None:
            missing = [p for p in dict.fromkeys(pmids) if p not in recs]
            if missing:
                recs.update(pubmed.fetch(missing))

        # --- S0: Naive baseline (same as search_live_baseline.py) ---
        s0_pmids: list[str] = []
        s0_qs = _pubmed_query_variants(q_raw)
        for q in s0_qs:
            try:
                hits = pubmed.search(q, retmax=120 // max(len(s0_qs), 1), as_of=cutoff)
            except Exception:  # noqa: BLE001
                hits = []
            for p in hits:
                if p not in s0_pmids:
                    s0_pmids.append(p)
        s0_pmids = pe._dated(s0_pmids, cutoff)
        _ensure_recs(s0_pmids)
        s0_ranked = _rerank_and_select(q_raw, s0_pmids, recs, reranker, primary_first=False, mc_cache=mc_cache)

        # --- S1: PICO/MeSH decomposition + primary-only queries + review backfill ---
        qplan = pe.build_pubmed_queries(q_raw, use_mesh=use_mesh)
        concepts = qplan["concepts"]
        s1_prim: list[str] = []
        for q in qplan["primary_queries"]:
            try:
                hits = pubmed.search(q, retmax=60, as_of=cutoff)
            except Exception:  # noqa: BLE001
                hits = []
            for p in hits:
                if p not in s1_prim:
                    s1_prim.append(p)

        s1_revs: list[str] = []
        for q in qplan["review_queries"]:
            try:
                hits = pubmed.search(q, retmax=15, as_of=cutoff)
            except Exception:  # noqa: BLE001
                hits = []
            for p in hits:
                if p not in s1_revs:
                    s1_revs.append(p)

        s1_pool = pe._dated(list(dict.fromkeys(s1_prim + s1_revs)), cutoff)
        s1_revs_dated = [p for p in s1_revs if p in set(s1_pool)]
        _ensure_recs(s1_pool)
        s1_ranked = _rerank_and_select(q_raw, s1_pool, recs, reranker, primary_first=True, mc_cache=mc_cache)

        # --- S2: Review-donor ref mining + MedCPT-seed elink (Related Articles + refs + citedin) ---
        top_prim_seeds = [p for p in s1_ranked if not pe.is_review_record(recs.get(p))][:4]
        rev_ranked = [p for p in s1_ranked if p in set(s1_revs_dated)] or s1_revs_dated
        rev_donor_refs = pe.mine_review_donor_refs(
            rev_ranked[:4],
            existing=set(s1_pool),
            as_of=cutoff,
            max_reviews=4,
            max_out=70,
        )
        seed_graph_hits = pe.elink_expand(
            top_prim_seeds,
            existing=set(s1_pool) | set(rev_donor_refs),
            linknames=("pubmed_pubmed", "pubmed_pubmed_refs", "pubmed_pubmed_citedin"),
            as_of=cutoff,
            max_seeds=4,
            per_seed_cap=30,
            max_out=80,
        )
        s2_added = list(dict.fromkeys(rev_donor_refs + seed_graph_hits))
        s2_pool = list(dict.fromkeys(s1_pool + s2_added))
        _ensure_recs(s2_added)
        s2_ranked = _rerank_and_select(
            q_raw,
            s2_pool,
            recs,
            reranker,
            primary_first=True,
            protected_pmids=set(rev_donor_refs[:50]),
            mc_cache=mc_cache,
        )

        # --- S3: Multi-source external leads (OpenAlex, CT.gov, Europe PMC circuit-breaker, DrugAge) ---
        oa_pmids = pe.openalex_pmid_leads(concepts, as_of=cutoff, limit=35, timeout=8.0)
        ct_pmids = pe.ctgov_concept_leads(concepts, as_of=cutoff, limit=15, timeout=8.0)
        da_pmids = pe.drugage_concept_leads(concepts, as_of=cutoff, limit=15)
        ep_pmids: list[str] = []
        if not epmc_disabled:
            ep_pmids = pe.europe_pmc_relaxed_leads(concepts, as_of=cutoff, limit=25, timeout=5.0)
            if not ep_pmids:
                epmc_consecutive_empty += 1
                if epmc_consecutive_empty >= 3:
                    epmc_disabled = True
            else:
                epmc_consecutive_empty = 0

        source_counts_total["openalex"] += len(oa_pmids)
        source_counts_total["ctgov"] += len(ct_pmids)
        source_counts_total["drugage"] += len(da_pmids)
        source_counts_total["europe_pmc"] += len(ep_pmids)
        source_counts_total["review_donor_refs"] += len(rev_donor_refs)
        source_counts_total["elink_related_cit"] += len(seed_graph_hits)

        ext_all = list(dict.fromkeys(oa_pmids + ct_pmids + da_pmids + ep_pmids))
        ext_new = [p for p in ext_all if p not in set(s2_pool)]
        s3_pool = list(dict.fromkeys(s2_pool + ext_new))
        _ensure_recs(ext_new)
        s3_ranked = _rerank_and_select(
            q_raw,
            s3_pool,
            recs,
            reranker,
            primary_first=True,
            protected_pmids=set(rev_donor_refs[:40]) | set(ext_all),
            mc_cache=mc_cache,
        )

        # Record origin gold hit breakdown
        for oname, oset in (
            ("s0_naive", set(s0_pmids)),
            ("s1_pubmed_decomp", set(s1_pool)),
            ("review_donor_refs", set(rev_donor_refs)),
            ("elink_related_cit", set(seed_graph_hits)),
            ("openalex", set(oa_pmids)),
            ("ctgov", set(ct_pmids)),
            ("drugage", set(da_pmids)),
            ("europe_pmc", set(ep_pmids)),
        ):
            gold_hits_by_origin[oname] += len(oset & gold_set)

        unique_gold_by_stage_add["s1_over_s0"] += len((set(s1_pool) - set(s0_pmids)) & gold_set)
        unique_gold_by_stage_add["s2_rev_donor_new_gold"] += len((set(rev_donor_refs) - set(s1_pool)) & gold_set)
        unique_gold_by_stage_add["s2_elink_new_gold"] += len((set(seed_graph_hits) - set(s1_pool) - set(rev_donor_refs)) & gold_set)
        unique_gold_by_stage_add["s3_ext_new_gold"] += len((set(ext_new)) & gold_set)

        for sname, sp, sr in (
            ("S0_naive_baseline", s0_pmids, s0_ranked),
            ("S1_pico_primary_first", s1_pool, s1_ranked),
            ("S2_graph_and_review_donor", s2_pool, s2_ranked),
            ("S3_multi_source_protected", s3_pool, s3_ranked),
        ):
            preds_by_stage[sname][tid] = _fmt_preds(sr, recs)
            ceilings_by_stage[sname].append(len(set(sp) & gold_set) / max(len(gold_set), 1))
            pool_sizes_by_stage[sname].append(len(sp))
            top45 = sr[:45]
            rev_n = sum(1 for p in top45 if pe.is_review_record(recs.get(p)))
            review_share_top45[sname].append(rev_n / max(len(top45), 1))

        per_target_diag.append(
            {
                "target_id": tid,
                "domain": target["domain"],
                "n_gold": len(gold_set),
                "concepts": concepts,
                "pool_hits": {
                    "S0": len(set(s0_pmids) & gold_set),
                    "S1": len(set(s1_pool) & gold_set),
                    "S2": len(set(s2_pool) & gold_set),
                    "S3": len(set(s3_pool) & gold_set),
                },
                "pool_sizes": {"S0": len(s0_pmids), "S1": len(s1_pool), "S2": len(s2_pool), "S3": len(s3_pool)},
            }
        )

        if idx % 2 == 0 or idx == len(subset):
            c_s0 = sum(ceilings_by_stage["S0_naive_baseline"]) / idx
            c_s1 = sum(ceilings_by_stage["S1_pico_primary_first"]) / idx
            c_s2 = sum(ceilings_by_stage["S2_graph_and_review_donor"]) / idx
            c_s3 = sum(ceilings_by_stage["S3_multi_source_protected"]) / idx
            print(
                f"  Ablation {idx:2d}/{len(subset)} ({time.time() - t0:5.1f}s) | "
                f"ceiling S0={c_s0:.3f} -> S1={c_s1:.3f} -> S2={c_s2:.3f} -> S3={c_s3:.3f} "
                f"| scored={len(mc_cache)} | epmc_off={epmc_disabled}",
                flush=True,
            )

    # Check all 20 post_T_leakage traps with the full S3 pipeline!
    leak_traps = [tr for tr in bench.get("traps", []) if tr["trap_type"] == "post_T_leakage"]
    s3_trap_leaks = 0
    s3_trap_details: list[dict[str, Any]] = []
    for tr in leak_traps:
        cutoff = tr["as_of"]
        qplan = pe.build_pubmed_queries(tr["query"], use_mesh=False)
        got: set[str] = set()
        for q in qplan["primary_queries"][:2]:
            try:
                got.update(pe._dated(pubmed.search(q, retmax=40, as_of=cutoff), cutoff))
            except Exception:  # noqa: BLE001
                pass
        got.update(pe.openalex_pmid_leads(qplan["concepts"], as_of=cutoff, limit=25, timeout=8.0))
        leaked = sorted(got & set(tr["forbidden_pmids"]))
        s3_trap_leaks += len(leaked)
        if leaked:
            s3_trap_details.append({"trap_id": tr["trap_id"], "as_of": cutoff, "leaked_pmids": leaked})

    sub_bench = {**bench, "targets": subset}
    stage_scores: dict[str, Any] = {}
    for sname in stage_names:
        sc = score_search(sub_bench, {"predictions": preds_by_stage[sname]})
        stage_scores[sname] = {
            "mean_pool_ceiling_recall": round(sum(ceilings_by_stage[sname]) / max(len(ceilings_by_stage[sname]), 1), 4),
            "mean_pool_size": round(sum(pool_sizes_by_stage[sname]) / max(len(pool_sizes_by_stage[sname]), 1), 1),
            "mean_review_share_top45": round(sum(review_share_top45[sname]) / max(len(review_share_top45[sname]), 1), 4),
            **sc,
        }

    summary = {
        "experiment": "stage3_search_pool_expansion_ablation_1A",
        "date": "2026-12-15",
        "n_targets": len(subset),
        "per_domain": per_domain,
        "use_mesh": use_mesh,
        "medcpt_used": reranker is not None,
        "epmc_circuit_breaker_tripped": epmc_disabled,
        "elapsed_s": round(time.time() - t0, 1),
        "stages": stage_scores,
        "source_counts_total": dict(source_counts_total),
        "gold_hits_by_origin": dict(gold_hits_by_origin),
        "unique_gold_added_by_step": dict(unique_gold_by_stage_add),
        "post_T_traps_checked": len(leak_traps),
        "post_T_trap_leaks_total": s3_trap_leaks,
        "post_T_trap_leak_details": s3_trap_details,
        "per_target": per_target_diag,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pool_ablation_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 3 search pool expansion ablation (S0->S3, $0, as_of=T).")
    ap.add_argument("benchmark", type=Path)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--per-domain", type=int, default=5)
    ap.add_argument("--no-mesh", action="store_true")
    args = ap.parse_args()
    summary = run_ablation(args.benchmark, args.out_dir, per_domain=args.per_domain, use_mesh=not args.no_mesh)
    print("\n=== STAGE 3 POOL EXPANSION ABLATION SUMMARY ===")
    for sname, sc in summary["stages"].items():
        print(
            f"{sname:28s} | pool={sc['mean_pool_size']:5.1f} | ceil={sc['mean_pool_ceiling_recall']:.4f} "
            f"| R@20={sc['recall_at_20']:.4f} | R@45={sc['recall_at_45']:.4f} | R@80={sc['recall_at_80']:.4f} "
            f"| MRR={sc['mrr']:.4f} | rev@45={sc['mean_review_share_top45']:.3f} | leaks={sc['post_T_leaks']}"
        )
    print("Unique gold added:", summary["unique_gold_added_by_step"])
    print("Gold hits by origin:", summary["gold_hits_by_origin"])
    print(f"post_T traps: {summary['post_T_trap_leaks_total']}/{summary['post_T_traps_checked']} leaks")


if __name__ == "__main__":
    main()
