"""Deterministic, pre-cutoff PubMed bibliometric novelty module (`$0` LLM, strictly orthogonal to Experiment/A/I).

Computes continuous novelty coordinates from pre-`T` PubMed publication & clinical-trial counts for a
hypothesis's core `(intervention/factor X, condition/phenotype Y)` pair:
  - `n_x`: total pre-`T` papers mentioning X
  - `n_y`: total pre-`T` papers mentioning Y
  - `n_xy`: total pre-`T` papers mentioning both X and Y
  - `n_xy_rct`: total pre-`T` clinical trials / RCTs mentioning both X and Y
  - `lit_rarity = 1 / (1 + log10(1 + n_xy))`  (monotonically non-increasing in time)
  - `trial_rarity = 1 / (1 + log10(1 + n_xy_rct))`  (monotonically non-increasing in time)
  - `biblio_novelty = 0.55 * trial_rarity + 0.45 * lit_rarity`  (primary continuous `[0, 1]` score)
  - `swanson_bridge`: measures whether rare `X ∩ Y` connects two well-studied literatures (`min(n_x, n_y)` high)
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable, Optional

from hyparena.tools import pubmed

_BOILERPLATE_RE = re.compile(
    r"\b(pen injector|injector|tablets?|capsules?|softgel|oral|topical|subcutaneous|intravenous|infusion|"
    r"injection|gel|patch|cream|solution|suspension|powder|supplement(?:ation)?|therapy|treatment|"
    r"administration|daily|twice daily|once daily|weeks?|months?|year\s*\d+|dose|dosing|mg|mcg|ug|ml|iu|"
    r"group|arm|protocol|intervention|dietary|low-protein diet\s*\+|standard|conventional)\b",
    re.I,
)
_TRADEMARK_RE = re.compile(r"[™®©]")
_PUNCT_RE = re.compile(r"[^\w\s\-/]+")
_STOPWORDS = frozenset({"of", "in", "the", "for", "with", "and", "or", "to", "by", "on", "at", "a", "an", "from", "into"})


def clean_concept_term(raw: str) -> str:
    """Normalize a raw trial intervention or condition name into a clean PubMed search phrase."""
    s = _TRADEMARK_RE.sub("", str(raw or "")).strip()
    if "+" in s:
        parts = [p.strip() for p in s.split("+") if p.strip()]
        non_generic = [p for p in parts if not re.search(r"\b(diet|exercise|protein|training|care|placebo)\b", p, re.I)]
        s = non_generic[0] if non_generic else parts[-1]
    alias = ""
    m_par = re.search(r"\(([^()]{2,20})\)", s)
    if m_par:
        cand = m_par.group(1).strip()
        if not re.search(r"\b(drug|device|supplement|year|dietary|other|mg|ml)\b", cand, re.I):
            alias = cand
    s_no_par = re.sub(r"\([^()]*\)", " ", s)
    s_clean = _BOILERPLATE_RE.sub(" ", s_no_par)
    s_clean = re.sub(r"\b\d+(?:\.\d+)?\b", " ", s_clean)
    s_clean = _PUNCT_RE.sub(" ", s_clean)
    s_clean = " ".join(s_clean.split()).strip()
    if not s_clean and alias:
        return alias
    if not s_clean:
        s_clean = " ".join(_PUNCT_RE.sub(" ", s_no_par).split()).strip()
    words = s_clean.split()
    if len(words) > 5:
        s_clean = " ".join(words[:5])
    return s_clean


def build_pubmed_term(concept: str) -> str:
    """Format a normalized concept for PubMed `[tiab]` search."""
    term = clean_concept_term(concept)
    if not term:
        return ""
    if " " in term or "-" in term:
        return f'"{term}"[tiab]'
    return f"{term}[tiab]"


def build_relaxed_term(concept: str) -> str:
    """Token-AND fallback when an exact multi-word phrase gets 0 hits (e.g. 'Frailty in Older Adults')."""
    term = clean_concept_term(concept)
    toks = [w for w in term.split() if len(w) >= 3 and w.lower() not in _STOPWORDS]
    if len(toks) <= 1:
        return build_pubmed_term(term)
    return "(" + " AND ".join(f"{t}[tiab]" for t in toks[:4]) + ")"


def resolve_pubmed_term(
    concept: str,
    *,
    as_of: Optional[str],
    count_fn: Callable[[str, Optional[str]], int],
) -> tuple[str, int]:
    """Return `(query_used, pre_cutoff_count)`, falling back to AND-tokens if an exact multi-word phrase yields 0."""
    q_exact = build_pubmed_term(concept)
    if not q_exact:
        return "", 0
    n = count_fn(q_exact, as_of)
    if n > 0 or " " not in clean_concept_term(concept):
        return q_exact, n
    q_rel = build_relaxed_term(concept)
    if q_rel != q_exact:
        n_rel = count_fn(q_rel, as_of)
        if n_rel > 0:
            return q_rel, n_rel
    return q_exact, n


def score_bibliometric_counts(
    n_x: int,
    n_y: int,
    n_xy: int,
    n_xy_rct: int,
) -> dict[str, Any]:
    """Deterministically map raw pre-cutoff PubMed counts into continuous `[0, 1]` novelty coordinates."""
    n_x = max(0, int(n_x))
    n_y = max(0, int(n_y))
    n_xy = max(0, int(n_xy))
    n_xy_rct = max(0, int(n_xy_rct))

    lit_rarity = 1.0 / (1.0 + math.log10(1.0 + n_xy))
    trial_rarity = 1.0 / (1.0 + math.log10(1.0 + n_xy_rct))
    biblio_novelty = 0.55 * trial_rarity + 0.45 * lit_rarity

    min_marg = min(n_x, n_y)
    if min_marg <= 0:
        swanson_bridge = 0.0
    else:
        log_min = math.log10(1.0 + min_marg)
        log_xy = math.log10(1.0 + n_xy)
        swanson_bridge = max(0.0, min(1.0, (log_min - log_xy) / max(log_min, 1.0)))

    return {
        "n_x": n_x,
        "n_y": n_y,
        "n_xy": n_xy,
        "n_xy_rct": n_xy_rct,
        "lit_rarity": round(lit_rarity, 4),
        "trial_rarity": round(trial_rarity, 4),
        "biblio_novelty": round(biblio_novelty, 4),
        "swanson_bridge": round(swanson_bridge, 4),
    }


def compute_bibliometric_novelty(
    intervention: str,
    condition: str,
    *,
    as_of: Optional[str] = None,
    count_fn: Callable[[str, Optional[str]], int] = pubmed.count,
    fixed_queries: Optional[tuple[str, str]] = None,
) -> dict[str, Any]:
    """Query pre-`as_of` PubMed counts for `(intervention, condition)` and return continuous novelty metrics.

    Pass `fixed_queries=(q_x, q_y)` for temporal pairs so both `T_early` and `T_late` evaluate the exact same query!
    """
    if fixed_queries is not None:
        q_x, q_y = fixed_queries
        if not q_x or not q_y:
            return {"q_x": q_x, "q_y": q_y, "as_of": as_of, "status": "empty_term", **score_bibliometric_counts(0, 0, 0, 0)}
        n_x = count_fn(q_x, as_of)
        n_y = count_fn(q_y, as_of)
    else:
        q_x, n_x = resolve_pubmed_term(intervention, as_of=as_of, count_fn=count_fn)
        q_y, n_y = resolve_pubmed_term(condition, as_of=as_of, count_fn=count_fn)
        if not q_x or not q_y:
            return {"q_x": q_x, "q_y": q_y, "as_of": as_of, "status": "empty_term", **score_bibliometric_counts(0, 0, 0, 0)}

    q_xy = f"({q_x}) AND ({q_y})"
    q_xy_rct = f"({q_x}) AND ({q_y}) AND (Randomized Controlled Trial[pt] OR Clinical Trial[pt])"

    n_xy = count_fn(q_xy, as_of) if (n_x > 0 and n_y > 0) else 0
    n_xy_rct = count_fn(q_xy_rct, as_of) if n_xy > 0 else 0

    return {
        "q_x": q_x,
        "q_y": q_y,
        "as_of": as_of,
        "status": "ok",
        **score_bibliometric_counts(n_x, n_y, n_xy, n_xy_rct),
    }
