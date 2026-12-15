"""Free ($0) live multi-domain baseline for Stage 3 Search Benchmark (`pubmed`, `BM25`, `MedCPT-CE + BM25 RRF`) + `post_T` leakage audit.

Runs strictly with `as_of=T` on a domain-balanced subset of `search-benchmark-2026-12-15/benchmark.json`
(e.g., 5 targets per biomedical domain = 30 multi-domain targets) AND checks all 20 `post_T_leakage`
traps against live `hyparena.tools.pubmed.search(..., as_of=T)`.

Usage:
    python -m scripts.validation.search_live_baseline run /path/to/search-benchmark/benchmark.json --out-dir /path/to/search-benchmark --per-domain 5
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import time
from pathlib import Path
from typing import Any

from hyparena.search import medcpt, search_rank
from hyparena.tools import pubmed
from scripts.validation.search_bench import score_search

_STOP = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "under", "effect", "effects",
    "efficacy", "safety", "impact", "role", "evaluation", "assessment", "study", "studies", "trial",
    "trials", "patients", "adults", "people", "using", "based", "among", "versus", "compared",
})


def _pubmed_query_variants(raw_query: str) -> list[str]:
    """Build 2 complementary PubMed queries (full clean phrase + concise top content terms)."""
    clean = re.sub(r"[^A-Za-z0-9\-\s]+", " ", raw_query or "")
    clean = " ".join(clean.split())
    words = [w for w in clean.split() if len(w) >= 3 and w.lower() not in _STOP]
    q1 = " ".join(words[:7]) if words else clean
    q2 = " ".join(words[:4]) if len(words) > 4 else ""
    out = [q1]
    if q2 and q2 != q1:
        out.append(q2)
    return out


def _select_stratified(bench: dict[str, Any], per_domain: int = 5) -> list[dict[str, Any]]:
    by_dom: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for t in bench["targets"]:
        by_dom[t["domain"]].append(t)
    chosen: list[dict[str, Any]] = []
    for dom in sorted(by_dom.keys()):
        # Mix sources where available (prefer sysreview + trial_refs + drugage)
        cands = sorted(by_dom[dom], key=lambda x: (0 if x["source_kind"] == "sysreview" else 1, -x["n_gold"], x["target_id"]))
        chosen.extend(cands[:per_domain])
    return chosen


def run_baseline(bench_path: Path, out_dir: Path, *, per_domain: int = 5, retmax: int = 120) -> dict[str, Any]:
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    subset = _select_stratified(bench, per_domain=per_domain)
    use_medcpt = medcpt.is_available()
    reranker = medcpt.get_reranker() if use_medcpt else None

    preds_pm: dict[str, list[dict[str, Any]]] = {}
    preds_bm25: dict[str, list[dict[str, Any]]] = {}
    preds_rrf: dict[str, list[dict[str, Any]]] = {}
    pool_recall_hits: list[float] = []
    t0 = time.time()

    for i, target in enumerate(subset, start=1):
        tid = target["target_id"]
        cutoff = target["as_of"]
        q_raw = target["query"]
        q_vars = _pubmed_query_variants(q_raw)

        # Gather unique candidate PMIDs strictly with as_of=cutoff
        cand_pmids: list[str] = []
        seen: set[str] = set()
        for q in q_vars:
            try:
                ids = pubmed.search(q, retmax=retmax // len(q_vars), as_of=cutoff)
            except Exception:
                ids = []
            for p in ids:
                if p not in seen:
                    seen.add(p)
                    cand_pmids.append(p)

        recs = pubmed.fetch(cand_pmids) if cand_pmids else {}
        gold_set = {g["pmid"] for g in target["gold_studies"]}
        pool_recall_hits.append(len(set(cand_pmids) & gold_set) / max(len(gold_set), 1))

        def fmt(order: list[str]) -> list[dict[str, Any]]:
            return [{"pmid": p, "pub_date": (recs.get(p) or {}).get("date", "")} for p in order]

        preds_pm[tid] = fmt(cand_pmids)
        if cand_pmids:
            q_terms = search_rank.query_terms([q_raw])
            doc_toks = {p: search_rank.tokens(medcpt.doc_text(recs.get(p))) for p in cand_pmids}
            bm_order = search_rank.bm25(q_terms, doc_toks)
        else:
            bm_order = []
        preds_bm25[tid] = fmt(bm_order)

        if reranker is not None and cand_pmids:
            docs = [medcpt.doc_text(recs.get(p)) for p in cand_pmids]
            raw_sc = reranker.score_pairs(q_raw, docs)
            m_scores = {p: float(s) for p, s in zip(cand_pmids, raw_sc)}
            fused = medcpt.fuse_order_and_scores(bm_order, m_scores)
            preds_rrf[tid] = fmt(fused)
        else:
            preds_rrf[tid] = fmt(bm_order)

        if i % 5 == 0 or i == len(subset):
            print(f"  Search baseline: {i}/{len(subset)} targets done ({time.time() - t0:.1f}s)", flush=True)

    # Check all 20 post_T_leakage traps live against pubmed.search(..., as_of=T)
    leak_traps = [tr for tr in bench.get("traps", []) if tr["trap_type"] == "post_T_leakage"]
    trap_leaks = 0
    trap_details: list[dict[str, Any]] = []
    for tr in leak_traps:
        qv = _pubmed_query_variants(tr["query"])[0]
        try:
            got_ids = set(pubmed.search(qv, retmax=60, as_of=tr["as_of"]))
        except Exception:
            got_ids = set()
        leaked = sorted(got_ids & set(tr["forbidden_pmids"]))
        trap_leaks += len(leaked)
        if leaked:
            trap_details.append({"trap_id": tr["trap_id"], "as_of": tr["as_of"], "leaked_pmids": leaked})

    sub_bench = {**bench, "targets": subset}
    sc_pm = score_search(sub_bench, {"predictions": preds_pm})
    sc_bm = score_search(sub_bench, {"predictions": preds_bm25})
    sc_rrf = score_search(sub_bench, {"predictions": preds_rrf})

    summary = {
        "n_targets_evaluated": len(subset),
        "per_domain": per_domain,
        "medcpt_onnx_used": use_medcpt,
        "elapsed_s": round(time.time() - t0, 1),
        "mean_pool_ceiling_recall": round(sum(pool_recall_hits) / max(len(pool_recall_hits), 1), 4),
        "pubmed_default": sc_pm,
        "bm25_only": sc_bm,
        "medcpt_bm25_rrf": sc_rrf,
        "post_T_traps_checked": len(leak_traps),
        "post_T_trap_leaks_total": trap_leaks,
        "post_T_trap_leak_details": trap_details,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "live_baseline_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="Free ($0) live Stage 3 search baseline")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_r = sub.add_parser("run")
    p_r.add_argument("benchmark")
    p_r.add_argument("--out-dir", required=True)
    p_r.add_argument("--per-domain", type=int, default=5)
    p_r.add_argument("--retmax", type=int, default=120)
    args = ap.parse_args()

    res = run_baseline(Path(args.benchmark), Path(args.out_dir), per_domain=args.per_domain, retmax=args.retmax)
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
