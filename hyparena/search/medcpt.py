"""Local CPU ONNX biomedical cross-encoder reranker (`ncbi/MedCPT-Cross-Encoder`) + BM25 RRF fusion.

Validated on Argon Pack 18 (30 clinical trials, 12,532 unique candidate papers, 149 gold, 50 holdout;
2026-12-12 Kaggle 2xT4 & CPU ONNX benchmarks):
  - Unified hypothesis-level `MedCPT-CE + BM25 RRF` (w_medcpt=1.0, w_bm25=0.5, k=30):
      top-45/trial: recall 0.490, holdout 0.500, 28/30 trials hit ($0.00 marginal cost)
      top-80/trial: recall 0.537, holdout 0.560, 29/30 trials hit ($0.00 marginal cost)
  - Outperforms paid DeepSeek 0-3 relevance filter (recall 0.483, 27/30 trials, ~$0.04/hypothesis)
    and outperforms larger general-domain rerankers (`BGE-v2-m3`, `Qwen3-Reranker-0.6B/4B`),
    while deduplicating ~44.7% redundant per-claim rating calls across hypothesis links.

Dependencies (`onnxruntime`, `tokenizers`, `huggingface_hub`, `numpy`) are optional; callers check
`is_available()` and fall back cleanly to the LLM 0-3 relevance filter when unavailable.
"""
from __future__ import annotations

import os
import threading
from collections import defaultdict
from typing import Callable, Optional

DEFAULT_REPO = "SigmaHealth/MedCPT-Cross-Encoder-onnx"
DEFAULT_MODEL_FILE = "onnx/model.onnx"
DEFAULT_MAX_LEN = 384
DEFAULT_BATCH_SIZE = 16
DEFAULT_GPU_BATCH_SIZE = 64
DEFAULT_W_MEDCPT = 1.0
DEFAULT_W_BM25 = 0.5
DEFAULT_BALANCED_W_MEDCPT = 2.0
DEFAULT_BALANCED_W_BM25 = 0.5
DEFAULT_BALANCED_W_TIER0 = 0.5
DEFAULT_RRF_K = 30

_LOCK = threading.Lock()
_SINGLETON: Optional["MedCPTReranker"] = None


def select_onnx_providers(available: list[str], prefer_gpu: bool = True) -> list[str]:
    """Choose best available ONNX Runtime execution providers (CUDA -> DirectML -> CPU)."""
    if prefer_gpu:
        order = ("CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider")
    else:
        order = ("CPUExecutionProvider",)
    chosen = [p for p in order if p in available]
    return chosen or ["CPUExecutionProvider"]


def is_available() -> bool:
    """Return True if local ONNX runtime + tokenizer + HF Hub dependencies are installed."""
    for mod in ("numpy", "onnxruntime", "tokenizers", "huggingface_hub"):
        try:
            __import__(mod)
        except Exception:  # noqa: BLE001
            return False
    return True


def hypothesis_query(card, claim=None) -> str:
    """Build a concise hypothesis-level biomedical query for MedCPT-Cross-Encoder.

    Matches the unified trial query representation validated on Pack 18: plain hypothesis statement
    enriched with PICO intervention, population, and primary outcome when missing.
    """
    parts: list[str] = []
    plain = (getattr(card, "claim_plain", "") or "").strip() if card is not None else ""
    if plain:
        parts.append(plain)
    pico = getattr(card, "pico", None) if card is not None else None
    if pico is not None:
        ivs = [i.label.strip() for i in (getattr(pico, "intervention", None) or [])
               if getattr(i, "label", "") and i.label.strip().lower() != "unknown"]
        if ivs and not any(iv.lower() in plain.lower() for iv in ivs):
            parts.append("Intervention: " + ", ".join(ivs[:3]))
        pop = getattr(pico, "population", None)
        who = (getattr(pop, "who", "") or "").strip() if pop is not None else ""
        cond = (getattr(pop, "condition", "") or "").strip() if pop is not None else ""
        pop_bits = [x for x in (who, cond) if x and x.lower() != "unknown" and x.lower() not in plain.lower()]
        if pop_bits:
            parts.append("Population: " + ", ".join(pop_bits))
        out = getattr(pico, "outcome", None)
        ol = (getattr(out, "label", "") or "").strip() if out is not None else ""
        if ol and ol.lower() != "unknown" and ol.lower() not in plain.lower():
            parts.append("Outcome: " + ol)
    if claim is not None:
        subj = (getattr(getattr(claim, "subject", None), "label", "") or "").strip()
        obj = (getattr(getattr(claim, "object", None), "label", "") or "").strip()
        meas = (getattr(claim, "qualifiers", None) or {}).get("measure", "").strip()
        claim_bits = [x for x in (subj, meas or obj) if x and x.lower() not in " ".join(parts).lower()]
        if claim_bits:
            parts.append(" ".join(claim_bits))
    return " ".join(parts).strip()[:650]


def doc_text(rec: Optional[dict]) -> str:
    """Concatenate PubMed title + abstract prefix for MedCPT cross-encoding."""
    rec = rec or {}
    title = (rec.get("title") or "").strip()
    abstract = (rec.get("abstract") or "").strip()[:1200]
    if title and abstract:
        return f"{title}. {abstract}"
    return title or abstract


class MedCPTReranker:
    """Thread-safe ONNX `MedCPT-Cross-Encoder` wrapper with length-sorted batching and optional GPU (CUDA/DirectML)."""

    def __init__(
        self,
        repo: str = DEFAULT_REPO,
        model_file: str = DEFAULT_MODEL_FILE,
        max_len: int = DEFAULT_MAX_LEN,
        threads: Optional[int] = None,
        prefer_gpu: bool = True,
        allow_quantized: bool = False,
    ):
        if "quantized" in (model_file or "").lower() and not allow_quantized:
            raise ValueError(
                f"Refusing to load {model_file!r}: SigmaHealth/MedCPT-Cross-Encoder-onnx/onnx/model_quantized.onnx "
                "was verified degenerate on Pack 18 (constant ~-0.88 logits, recall 0.034). Use FP32 onnx/model.onnx."
            )
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        tok_path = hf_hub_download(repo, "tokenizer.json")
        mod_path = hf_hub_download(repo, model_file)
        self.tok = Tokenizer.from_file(tok_path)
        if not hasattr(self.tok, "enable_truncation"):
            raise RuntimeError("Incompatible tokenizers>=1.0 detected; install tokenizers<1 for MedCPT-Cross-Encoder ONNX.")
        self.tok.enable_truncation(max_len)
        self.tok.enable_padding()
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads or min(8, max(1, os.cpu_count() or 4))
        provs = select_onnx_providers(list(ort.get_available_providers()), prefer_gpu=prefer_gpu)
        self.sess = ort.InferenceSession(mod_path, sess_options=so, providers=provs)
        self.active_providers = list(self.sess.get_providers())
        self.uses_gpu = any(p in self.active_providers for p in ("CUDAExecutionProvider", "DmlExecutionProvider"))
        self.in_names = {i.name for i in self.sess.get_inputs()}
        self._lock = threading.Lock()

    def score_pairs(self, query: str, docs: list[str], batch_size: Optional[int] = None) -> list[float]:
        """Return relevance logits for `(query, doc)` pairs in input order."""
        if not docs:
            return []
        import numpy as np

        bs = batch_size or (DEFAULT_GPU_BATCH_SIZE if self.uses_gpu else DEFAULT_BATCH_SIZE)
        order = sorted(range(len(docs)), key=lambda idx: len(docs[idx]))
        out_scores = [0.0] * len(docs)
        with self._lock:
            for i in range(0, len(order), bs):
                idxs = order[i : i + bs]
                enc = self.tok.encode_batch([(query, docs[j]) for j in idxs])
                feed = {
                    "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                    "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64),
                }
                feed = {k: v for k, v in feed.items() if k in self.in_names}
                raw = self.sess.run(None, feed)[0]
                logits = raw[:, 0] if raw.ndim == 2 else raw
                for j, val in zip(idxs, logits.tolist()):
                    out_scores[j] = float(val)
        return out_scores


def get_reranker() -> MedCPTReranker:
    """Return a lazily initialized process-wide MedCPTReranker singleton."""
    global _SINGLETON
    if _SINGLETON is None:
        with _LOCK:
            if _SINGLETON is None:
                repo = os.environ.get("HYPARENA_MEDCPT_REPO", DEFAULT_REPO)
                mfile = os.environ.get("HYPARENA_MEDCPT_FILE", DEFAULT_MODEL_FILE)
                _SINGLETON = MedCPTReranker(repo=repo, model_file=mfile)
    return _SINGLETON


def rrf_fuse(
    bm25_scores: dict[str, float],
    medcpt_scores: dict[str, float],
    *,
    w_medcpt: float = DEFAULT_W_MEDCPT,
    w_bm25: float = DEFAULT_W_BM25,
    rrf_k: int = DEFAULT_RRF_K,
) -> list[str]:
    """Fuse MedCPT cross-encoder scores and BM25 scores by Reciprocal Rank Fusion (RRF).

    Exact winning formula from Experiment A (Pack 18): `w_medcpt / (30 + rank_mc) + w_bm25 / (30 + rank_bm25)`.
    """
    all_ids = list(dict.fromkeys([*medcpt_scores.keys(), *bm25_scores.keys()]))
    if not all_ids:
        return []
    fused: dict[str, float] = defaultdict(float)
    if medcpt_scores:
        mc_order = sorted(medcpt_scores, key=lambda p: -medcpt_scores[p])
        for idx, p in enumerate(mc_order):
            fused[p] += w_medcpt / (rrf_k + idx + 1)
    if bm25_scores:
        bm_order = sorted(bm25_scores, key=lambda p: -bm25_scores[p])
        for idx, p in enumerate(bm_order):
            fused[p] += w_bm25 / (rrf_k + idx + 1)
    return sorted(all_ids, key=lambda p: (-fused[p], -medcpt_scores.get(p, -1e9)))


def fuse_order_and_scores(
    order: list[str],
    medcpt_scores: dict[str, float],
    *,
    w_medcpt: float = DEFAULT_W_MEDCPT,
    w_bm25: float = DEFAULT_W_BM25,
    rrf_k: int = DEFAULT_RRF_K,
) -> list[str]:
    """Fuse a single BM25-ordered candidate list with MedCPT scores."""
    bm_scores = {p: float(len(order) - idx) for idx, p in enumerate(order)}
    return rrf_fuse(bm_scores, medcpt_scores, w_medcpt=w_medcpt, w_bm25=w_bm25, rrf_k=rrf_k)


def rrf_fuse_balanced(
    best_bm25_rank: dict[str, int],
    medcpt_scores: dict[str, float],
    tier0_order: Optional[list[str]] = None,
    *,
    w_medcpt: float = DEFAULT_BALANCED_W_MEDCPT,
    w_bm25: float = DEFAULT_BALANCED_W_BM25,
    w_tier0: float = DEFAULT_BALANCED_W_TIER0,
    rrf_k: int = DEFAULT_RRF_K,
) -> list[str]:
    """Balanced 3-way RRF combining MedCPT-CE, best per-claim BM25 rank, and optional Tier 0 semantic rank.

    Validated on Pack 18 (2026-12-24, FP32 MedCPT-CE, guard=ON, exact dates <= T, $0):
      - K=100 Tier 0 @ top-80: recall 0.611 (91/149), holdout 0.660, 30/30 trials hit (+0.074 over K=0, +0.094 over DeepSeek 0-3)
      - K=200 Tier 0 @ top-88: recall 0.651 (97/149), holdout 0.680, 30/30 trials hit
    """
    t0 = list(tier0_order or [])
    all_ids = list(dict.fromkeys([*medcpt_scores.keys(), *best_bm25_rank.keys(), *t0]))
    if not all_ids:
        return []
    fused: dict[str, float] = defaultdict(float)
    if medcpt_scores:
        mc_order = sorted(medcpt_scores, key=lambda p: -medcpt_scores[p])
        for idx, p in enumerate(mc_order):
            fused[p] += w_medcpt / (rrf_k + idx + 1)
    for p, best_idx in best_bm25_rank.items():
        fused[p] += w_bm25 / (rrf_k + best_idx + 1)
    for idx, p in enumerate(t0):
        fused[p] += w_tier0 / (rrf_k + idx + 1)
    return sorted(all_ids, key=lambda p: (-fused[p], -medcpt_scores.get(p, -1e9)))


def select_unified(
    bm25_orders: dict[str, list[str]],
    recs: dict[str, dict],
    query: str,
    *,
    curated_pmids: Optional[list[str]] = None,
    tier0_pmids: Optional[list[str]] = None,
    top_k: int = 45,
    per_claim_cap: int = 100,
    max_curated_guarantee: int = 10,
    score_fn: Optional[Callable[[str, list[str]], list[float]]] = None,
    w_medcpt: float = DEFAULT_W_MEDCPT,
    w_bm25: float = DEFAULT_W_BM25,
    rrf_k: int = DEFAULT_RRF_K,
) -> tuple[list[str], dict[str, float]]:
    """Deduplicate per-claim BM25 orders (and optional Tier 0 candidates) into one unified hypothesis pool,
    score each unique paper once with MedCPT-Cross-Encoder, fuse by RRF, and return `(selected, medcpt_scores)`.

    When `tier0_pmids` is provided, uses the S2-validated Balanced 3-way RRF (`2.0/(30+r_ce) + 0.5/(30+best_bm25) + 0.5/(30+r_t0)`).
    Dated curated leads (`CT.gov` prior-trial results, `DrugAge`) present in `recs` are guaranteed up to
    `min(max_curated_guarantee, top_k)` slots in the final selection even if BM25/MedCPT ranks them lower.
    """
    curated_set = set(curated_pmids or [])
    unique_ids: list[str] = []
    seen: set[str] = set()
    bm25_rrf: dict[str, float] = defaultdict(float)
    best_bm25_rank: dict[str, int] = {}

    for order in bm25_orders.values():
        for idx, p in enumerate(order[:per_claim_cap]):
            bm25_rrf[p] += 1.0 / (rrf_k + idx + 1)
            if p not in best_bm25_rank or idx < best_bm25_rank[p]:
                best_bm25_rank[p] = idx
            if p not in seen:
                seen.add(p)
                unique_ids.append(p)

    # Ensure optional Tier 0 candidates present in recs enter the unified scoring pool
    t0_valid: list[str] = []
    for p in (tier0_pmids or []):
        if p in recs:
            t0_valid.append(p)
            if p not in seen:
                seen.add(p)
                unique_ids.append(p)

    # Ensure curated leads present in recs also enter the unified scoring pool
    for p in (curated_pmids or []):
        if p in recs and p not in seen:
            seen.add(p)
            unique_ids.append(p)
            bm25_rrf.setdefault(p, 0.0)

    if not unique_ids:
        return [], {}

    scorer = score_fn or get_reranker().score_pairs
    docs = [doc_text(recs.get(p)) for p in unique_ids]
    raw_scores = scorer(query, docs)
    medcpt_scores = {p: float(s) for p, s in zip(unique_ids, raw_scores)}

    if t0_valid:
        fused_order = rrf_fuse_balanced(
            best_bm25_rank,
            medcpt_scores,
            t0_valid,
            rrf_k=rrf_k,
        )
    else:
        fused_order = rrf_fuse(bm25_rrf, medcpt_scores, w_medcpt=w_medcpt, w_bm25=w_bm25, rrf_k=rrf_k)
    selected = fused_order[:top_k]

    # Protect curated leads (CT.gov / DrugAge) by swapping out lowest-ranked non-curated tail if needed
    curated_in_fused = [p for p in fused_order if p in curated_set and p in recs][: min(max_curated_guarantee, top_k)]
    missing_curated = [p for p in curated_in_fused if p not in selected]
    if missing_curated:
        selected_set = set(selected)
        non_curated_tail = [p for p in reversed(selected) if p not in curated_set]
        drop = set(non_curated_tail[: len(missing_curated)])
        selected = [p for p in selected if p not in drop] + missing_curated
        # Preserve fused order across the final top_k
        rank_pos = {p: i for i, p in enumerate(fused_order)}
        selected = sorted(dict.fromkeys(selected), key=lambda p: rank_pos.get(p, 10**9))[:top_k]

    return selected, medcpt_scores
