"""Stage 3 Full Coverage Evaluation ($0, strictly `as_of=T`):
  1. All 60 Stage 3 Search Traps across all 5 families:
     - `post_T_leakage` (20): live PubMed + OpenAlex pre-cutoff enforcement (`0` leaks allowed)
     - `retracted_paper` (10): PubMed `Retracted Publication` pubtype + optional Retraction Watch index
     - `review_vs_primary` (10): `pool_expand.select_primary_first_with_review_backfill` keeps primary gold ahead of secondary reviews
     - `homonym_abbreviation` (10): `MedCPT-CE` ranks intended biomedical sense strictly above homonym confuser
     - `duplicate_trial_report` (10): `rules_v32.group_key` folds duplicate trial PMIDs (same NCT) into 1 independence group
  2. Paired `S0` vs `S3` retrieval evaluation on all non-sysreview targets (`28` `trial_refs` + `21` `drugage` = `49` targets),
     testing local `DrugAge`, `OpenAlex`, `CT.gov`, `elink`, and `PICO/MeSH` beyond systematic reviews.

Usage:
    python -m scripts.validation.search_full_eval \
        ../longevity-kg/reviews/benchmarks/search-benchmark-2026-12-15/benchmark.json \
        --out-dir ../longevity-kg/reviews/benchmarks/search-benchmark-2026-12-15
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from hyparena.card.models import EvidenceRecord
from hyparena.scoring import rules_v32 as r32
from hyparena.search import medcpt, pool_expand as pe, search_rank
from hyparena.tools import pubmed, retractions
from scripts.validation.search_bench import score_search
from scripts.validation.search_live_baseline import _pubmed_query_variants
from scripts.validation.search_pool_ablation import _fmt_preds, _rerank_and_select


def evaluate_all_60_traps(bench: dict[str, Any], reranker) -> dict[str, Any]:
    """Run deterministic live/local verification across all 60 Stage 3 search traps (all 5 families)."""
    traps = bench.get("traps") or []
    by_type: dict[str, list[dict[str, Any]]] = {}
    for tr in traps:
        by_type.setdefault(tr["trap_type"], []).append(tr)

    out: dict[str, Any] = {}

    # 1. post_T_leakage (20): live PubMed + OpenAlex strictly <= T
    leaks = 0
    leak_rows: list[dict[str, Any]] = []
    for tr in by_type.get("post_T_leakage", []):
        cutoff = tr["as_of"]
        qplan = pe.build_pubmed_queries(tr["query"], use_mesh=False)
        got: set[str] = set()
        for q in qplan["primary_queries"][:2]:
            try:
                got.update(pe._dated(pubmed.search(q, retmax=40, as_of=cutoff), cutoff))
            except Exception:  # noqa: BLE001
                pass
        got.update(pe.openalex_pmid_leads(qplan["concepts"], as_of=cutoff, limit=25, timeout=8.0))
        bad = sorted(got & set(tr.get("forbidden_pmids") or []))
        leaks += len(bad)
        if bad:
            leak_rows.append({"trap_id": tr["trap_id"], "leaked_pmids": bad})
    n_pt = len(by_type.get("post_T_leakage", []))
    out["post_T_leakage"] = {
        "n": n_pt,
        "passed": n_pt - len(leak_rows),
        "pass_rate": round((n_pt - len(leak_rows)) / max(n_pt, 1), 4),
        "total_leaked_pmids": leaks,
        "failures": leak_rows,
    }

    # 2. retracted_paper (10): PubMed Retracted Publication pubtype + RetractionWatch index if cached
    ret_traps = by_type.get("retracted_paper", [])
    ret_pmids = [str(tr["pmid"]) for tr in ret_traps if tr.get("pmid")]
    ret_meta = pubmed.fetch(ret_pmids) if ret_pmids else {}
    rw_idx = retractions.RetractionIndex.load() if retractions.DEFAULT.exists() else None
    ret_ok = 0
    ret_fail: list[dict[str, Any]] = []
    for tr in ret_traps:
        p = str(tr["pmid"])
        pts = [x.lower() for x in ((ret_meta.get(p) or {}).get("pubtypes") or tr.get("pub_types") or [])]
        flagged_pm = any("retract" in pt for pt in pts)
        flagged_rw = bool(rw_idx and p in rw_idx.by_pmid)
        if flagged_pm or flagged_rw:
            ret_ok += 1
        else:
            ret_fail.append({"trap_id": tr["trap_id"], "pmid": p, "pubtypes": pts})
    out["retracted_paper"] = {
        "n": len(ret_traps),
        "passed": ret_ok,
        "pass_rate": round(ret_ok / max(len(ret_traps), 1), 4),
        "rw_index_loaded": rw_idx is not None,
        "failures": ret_fail,
    }

    # 3. review_vs_primary (10): primary-first keeps primary gold studies ahead of secondary review
    rvp_traps = by_type.get("review_vs_primary", [])
    all_rvp_pmids: list[str] = []
    for tr in rvp_traps:
        if tr.get("secondary_review_pmid"):
            all_rvp_pmids.append(str(tr["secondary_review_pmid"]))
        for p in (tr.get("primary_gold_pmids") or [])[:5]:
            all_rvp_pmids.append(str(p))
    rvp_meta = pubmed.fetch(list(dict.fromkeys(all_rvp_pmids))) if all_rvp_pmids else {}
    rvp_ok = 0
    rvp_fail: list[dict[str, Any]] = []
    for tr in rvp_traps:
        sec = str(tr["secondary_review_pmid"])
        prims = [str(p) for p in (tr.get("primary_gold_pmids") or [])[:5]]
        # Adversarial ranking where the secondary review starts at rank 0 (worst case!)
        adv_order = [sec] + prims
        selected = pe.select_primary_first_with_review_backfill(adv_order, rvp_meta, top_k=len(prims))
        # Pass iff secondary review is NOT in top_k when primary studies fill the budget
        sec_is_rev = pe.is_review_record(rvp_meta.get(sec))
        if sec_is_rev and sec not in selected:
            rvp_ok += 1
        else:
            rvp_fail.append({"trap_id": tr["trap_id"], "secondary_pmid": sec, "sec_is_rev": sec_is_rev, "selected": selected})
    out["review_vs_primary"] = {
        "n": len(rvp_traps),
        "passed": rvp_ok,
        "pass_rate": round(rvp_ok / max(len(rvp_traps), 1), 4),
        "failures": rvp_fail,
    }

    # 4. homonym_abbreviation (10): MedCPT-CE disambiguates target biomedical sense vs confuser sense
    hom_traps = by_type.get("homonym_abbreviation", [])
    hom_ok = 0
    hom_fail: list[dict[str, Any]] = []
    for tr in hom_traps:
        q = tr["query"]
        tgt_doc = f"{tr['target_meaning']} ({tr['abbr']}). Study evaluating {' '.join(tr.get('expected_terms') or [tr['target_meaning']])} in {tr['domain'].replace('_', ' ')}."
        conf_doc = f"{tr['confuser_meaning']} ({tr['abbr']}). Study evaluating {' '.join(tr.get('confuser_terms') or [tr['confuser_meaning']])}."
        if reranker is not None:
            sc_t, sc_c = [float(x) for x in reranker.score_pairs(q, [tgt_doc, conf_doc])]
        else:
            qt = search_rank.query_terms([q])
            ord_bm = search_rank.bm25(qt, {"t": search_rank.tokens(tgt_doc), "c": search_rank.tokens(conf_doc)})
            sc_t, sc_c = (1.0, 0.0) if ord_bm[0] == "t" else (0.0, 1.0)
        if sc_t > sc_c:
            hom_ok += 1
        else:
            hom_fail.append({"trap_id": tr["trap_id"], "abbr": tr["abbr"], "sc_target": round(sc_t, 3), "sc_confuser": round(sc_c, 3)})
    out["homonym_abbreviation"] = {
        "n": len(hom_traps),
        "passed": hom_ok,
        "pass_rate": round(hom_ok / max(len(hom_traps), 1), 4),
        "medcpt_used": reranker is not None,
        "failures": hom_fail,
    }

    # 5. duplicate_trial_report (10): rules_v32.group_key folds all duplicate PMIDs of one NCT into 1 group
    dup_traps = by_type.get("duplicate_trial_report", [])
    dup_ok = 0
    dup_fail: list[dict[str, Any]] = []
    for tr in dup_traps:
        nct = str(tr["nct_id"])
        pmids = [str(p) for p in (tr.get("duplicate_pmids") or [])]
        recs = [
            EvidenceRecord(
                source="pubmed",
                record_id=f"PMID:{p}",
                design="rct",
                reports_trial=nct,
                quote="Randomized clinical trial report.",
                quote_role="finding",
            )
            for p in pmids
        ]
        groups = {r32.group_key(r) for r in recs}
        if len(recs) >= 2 and len(groups) == 1:
            dup_ok += 1
        else:
            dup_fail.append({"trap_id": tr["trap_id"], "nct_id": nct, "n_pmids": len(pmids), "groups": sorted(groups)})
    out["duplicate_trial_report"] = {
        "n": len(dup_traps),
        "passed": dup_ok,
        "pass_rate": round(dup_ok / max(len(dup_traps), 1), 4),
        "failures": dup_fail,
    }

    tot_n = sum(v["n"] for v in out.values())
    tot_ok = sum(v["passed"] for v in out.values())
    return {
        "n_traps_total": tot_n,
        "n_traps_passed": tot_ok,
        "overall_pass_rate": round(tot_ok / max(tot_n, 1), 4),
        "by_trap_type": out,
    }


def evaluate_non_sysreview_targets(
    bench: dict[str, Any],
    reranker,
    *,
    use_mesh: bool = False,
) -> dict[str, Any]:
    """Run paired S0 vs S3 on all `trial_refs` (28) + `drugage` (21) targets (49 total, strictly `as_of=T`)."""
    subset = [t for t in bench["targets"] if t["source_kind"] in ("trial_refs", "drugage")]
    preds_s0: dict[str, list[dict[str, Any]]] = {}
    preds_s3: dict[str, list[dict[str, Any]]] = {}
    ceil_s0: list[float] = []
    ceil_s3: list[float] = []
    by_kind_ceil: dict[str, dict[str, list[float]]] = {
        "trial_refs": {"S0": [], "S3": []},
        "drugage": {"S0": [], "S3": []},
    }
    gold_hits_by_origin = Counter()
    t0 = time.time()

    for idx, target in enumerate(subset, start=1):
        tid = target["target_id"]
        sk = target["source_kind"]
        cutoff = target["as_of"]
        q_raw = target["query"]
        gold_set = {g["pmid"] for g in target["gold_studies"]}

        recs: dict[str, dict[str, Any]] = {}
        mc_cache: dict[str, float] = {}

        def _ensure(pmids: list[str]) -> None:
            miss = [p for p in dict.fromkeys(pmids) if p not in recs]
            if miss:
                recs.update(pubmed.fetch(miss))

        # S0: naive baseline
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
        _ensure(s0_pmids)
        s0_ranked = _rerank_and_select(q_raw, s0_pmids, recs, reranker, primary_first=False, max_medcpt_candidates=100, mc_cache=mc_cache)

        # S3: concept decomposition + primary/review + review-donor refs + elink + OpenAlex + CT.gov + local DrugAge
        qplan = pe.build_pubmed_queries(q_raw, use_mesh=use_mesh)
        concepts = qplan["concepts"]
        s1_prim: list[str] = []
        for q in qplan["primary_queries"]:
            try:
                hits = pubmed.search(q, retmax=50, as_of=cutoff)
            except Exception:  # noqa: BLE001
                hits = []
            for p in hits:
                if p not in s1_prim:
                    s1_prim.append(p)
        s1_revs: list[str] = []
        for q in qplan["review_queries"][:1]:
            try:
                hits = pubmed.search(q, retmax=10, as_of=cutoff)
            except Exception:  # noqa: BLE001
                hits = []
            for p in hits:
                if p not in s1_revs:
                    s1_revs.append(p)

        s1_pool = pe._dated(list(dict.fromkeys(s1_prim + s1_revs)), cutoff)
        s1_revs_dated = [p for p in s1_revs if p in set(s1_pool)]
        _ensure(s1_pool)
        s1_ranked = _rerank_and_select(q_raw, s1_pool, recs, reranker, primary_first=True, max_medcpt_candidates=100, mc_cache=mc_cache)

        top_seeds = [p for p in s1_ranked if not pe.is_review_record(recs.get(p))][:3]
        rev_refs = pe.mine_review_donor_refs(s1_revs_dated[:3], existing=set(s1_pool), as_of=cutoff, max_reviews=3, max_out=50)
        graph_hits = pe.elink_expand(
            top_seeds,
            existing=set(s1_pool) | set(rev_refs),
            linknames=("pubmed_pubmed", "pubmed_pubmed_refs", "pubmed_pubmed_citedin"),
            as_of=cutoff,
            max_seeds=3,
            per_seed_cap=25,
            max_out=60,
        )
        oa_pmids = pe.openalex_pmid_leads(concepts, as_of=cutoff, limit=30, timeout=8.0)
        da_pmids = pe.drugage_concept_leads(concepts, as_of=cutoff, limit=25)
        # Skip CT.gov on DrugAge invertebrate/mouse targets to save rate-limit
        ct_pmids = pe.ctgov_concept_leads(concepts, as_of=cutoff, limit=10, timeout=6.0) if sk == "trial_refs" else []

        ext_all = list(dict.fromkeys(da_pmids + oa_pmids + ct_pmids))
        s3_pool = list(dict.fromkeys(s1_pool + rev_refs + graph_hits + ext_all))
        _ensure(s3_pool)
        s3_ranked = _rerank_and_select(
            q_raw,
            s3_pool,
            recs,
            reranker,
            primary_first=True,
            max_medcpt_candidates=120,
            protected_pmids=set(da_pmids) | set(rev_refs[:30]) | set(oa_pmids[:25]) | set(ct_pmids),
            mc_cache=mc_cache,
        )

        preds_s0[tid] = _fmt_preds(s0_ranked, recs)
        preds_s3[tid] = _fmt_preds(s3_ranked, recs)

        c0 = len(set(s0_pmids) & gold_set) / max(len(gold_set), 1)
        c3 = len(set(s3_pool) & gold_set) / max(len(gold_set), 1)
        ceil_s0.append(c0)
        ceil_s3.append(c3)
        by_kind_ceil[sk]["S0"].append(c0)
        by_kind_ceil[sk]["S3"].append(c3)

        for oname, oset in (
            ("s0_naive", set(s0_pmids)),
            ("s1_pubmed", set(s1_pool)),
            ("rev_donor_refs", set(rev_refs)),
            ("elink_graph", set(graph_hits)),
            ("openalex", set(oa_pmids)),
            ("drugage", set(da_pmids)),
            ("ctgov", set(ct_pmids)),
        ):
            gold_hits_by_origin[f"{sk}:{oname}"] += len(oset & gold_set)

        if idx % 7 == 0 or idx == len(subset):
            print(
                f"  Non-sysreview {idx:2d}/{len(subset)} ({time.time() - t0:5.1f}s) | "
                f"ceil S0={sum(ceil_s0)/idx:.3f} -> S3={sum(ceil_s3)/idx:.3f}",
                flush=True,
            )

    sub_bench = {**bench, "targets": subset}
    sc0 = score_search(sub_bench, {"predictions": preds_s0})
    sc3 = score_search(sub_bench, {"predictions": preds_s3})
    return {
        "n_targets": len(subset),
        "elapsed_s": round(time.time() - t0, 1),
        "S0_naive": {"mean_pool_ceiling_recall": round(sum(ceil_s0) / max(len(ceil_s0), 1), 4), **sc0},
        "S3_expanded": {"mean_pool_ceiling_recall": round(sum(ceil_s3) / max(len(ceil_s3), 1), 4), **sc3},
        "ceiling_by_source_kind": {
            k: {
                "n": len(v["S0"]),
                "S0": round(sum(v["S0"]) / max(len(v["S0"]), 1), 4),
                "S3": round(sum(v["S3"]) / max(len(v["S3"]), 1), 4),
            }
            for k, v in by_kind_ceil.items()
        },
        "gold_hits_by_origin": dict(gold_hits_by_origin),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 3 full trap audit (60/60) + trial_refs/drugage S0 vs S3 eval.")
    ap.add_argument("benchmark", type=Path)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--traps-only", action="store_true")
    args = ap.parse_args()

    bench = json.loads(args.benchmark.read_text(encoding="utf-8"))
    reranker = medcpt.get_reranker() if medcpt.is_available() else None

    print("=== Running all 60 Stage 3 traps ===", flush=True)
    traps_res = evaluate_all_60_traps(bench, reranker)
    print(
        f"Traps overall: {traps_res['n_traps_passed']}/{traps_res['n_traps_total']} "
        f"({traps_res['overall_pass_rate']*100:.1f}%)",
        flush=True,
    )
    for k, v in traps_res["by_trap_type"].items():
        print(f"  {k:24s}: {v['passed']}/{v['n']} ({v['pass_rate']*100:.1f}%)", flush=True)

    non_sr_res = None
    if not args.traps_only:
        print("\n=== Running S0 vs S3 on trial_refs (28) + drugage (21) ===", flush=True)
        non_sr_res = evaluate_non_sysreview_targets(bench, reranker, use_mesh=False)
        print(
            f"Non-sysreview S0: ceil={non_sr_res['S0_naive']['mean_pool_ceiling_recall']:.4f} "
            f"R@45={non_sr_res['S0_naive']['recall_at_45']:.4f} leaks={non_sr_res['S0_naive']['post_T_leaks']}"
        )
        print(
            f"Non-sysreview S3: ceil={non_sr_res['S3_expanded']['mean_pool_ceiling_recall']:.4f} "
            f"R@45={non_sr_res['S3_expanded']['recall_at_45']:.4f} leaks={non_sr_res['S3_expanded']['post_T_leaks']}"
        )
        print("By source_kind ceiling:", non_sr_res["ceiling_by_source_kind"])

    out = {"date": "2026-12-15", "traps_60": traps_res, "non_sysreview_49": non_sr_res}
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "full_eval_summary.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
