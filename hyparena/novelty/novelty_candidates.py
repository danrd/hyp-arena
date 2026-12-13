"""Candidate (not wired) novelty reduction: axes for EVERY source, the closest precedent chosen by code.

Method v5.2 asks the reader to pick one "closest" precedent, but "closest" is undefined when candidates differ on
different axes. Here the reader judges the v5.2 axes for each source (prompt `novelty_signals/v7_candidates`), every
candidate is verified and projected with `project_v52`, and the closest is the one with the smallest gap:
  1. smallest `total_gap` (0..5);
  2. smallest raw sum before the cap at 4;
  3. tie-break by axis priority (TIE_BREAKS), then maturity, then packet order.
The same ordering derives the expected answer from per-source truth (`_axes`) in the dated benchmark.
"""
from __future__ import annotations

import itertools
from typing import Any, Iterable, Optional

from hyparena.novelty.novelty_v52 import project_v52, verify_and_reduce_novelty_v52

TIE_BREAKS: dict[str, tuple[str, ...]] = {
    # the intervention is the core of a hypothesis: same agent beats a same-class agent first
    "factor_first": ("factor", "condition", "system", "maturity"),
    "condition_first": ("condition", "factor", "system", "maturity"),
    "system_first": ("system", "factor", "condition", "maturity"),
}
DEFAULT_TIE_BREAK = "factor_first"


def candidate_key(proj: dict[str, Any], order: tuple[str, ...], position: int) -> tuple:
    vec = proj["gap_vector"]
    return (proj["total_gap"], proj["raw_gap_sum"], *(vec[a] for a in order), position)


def reduce_candidates(raw: dict[str, Any], *, papers: list[dict[str, Any]], tie_break: str = DEFAULT_TIE_BREAK,
                      biblio: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Verify every candidate with the production verifier and keep the closest one (see module doc)."""
    order = TIE_BREAKS[tie_break]
    raw = raw if isinstance(raw, dict) else {}
    base = {k: v for k, v in raw.items() if k != "candidates"}
    scored = []
    for pos, cand in enumerate(raw.get("candidates") or []):
        if not isinstance(cand, dict):
            continue
        red = verify_and_reduce_novelty_v52({**base, "closest_precedent": cand}, papers=papers, biblio=biblio)
        if red["closest_precedent"]["source_id"] is None or red["closest_precedent"]["prior_factor_match"] == "none":
            continue
        scored.append((candidate_key(red, order, pos), red))
    if not scored:
        out = verify_and_reduce_novelty_v52({**base, "closest_precedent": {}}, papers=papers, biblio=biblio)
        out["candidates_scored"] = []
        return out
    scored.sort(key=lambda kv: kv[0])
    best = dict(scored[0][1])
    best["candidates_scored"] = [{"source_id": r["closest_precedent"]["source_id"], "total_gap": r["total_gap"],
                                  "raw_gap_sum": r["raw_gap_sum"], "gap_vector": r["gap_vector"]} for _, r in scored]
    best["tie_break"] = tie_break
    return best


def _realisations(axes: dict[str, list[str]], claim_system: str) -> Iterable[dict[str, Any]]:
    keys = ("prior_system", "prior_condition_match", "prior_factor_match", "precedent_maturity")
    for combo in itertools.product(*(axes[k] for k in keys)):
        if "*" in combo or combo[2] == "none":
            continue
        yield project_v52(claim_system, *combo)


def expected_from_axes(claim_system: str, papers: list[dict[str, Any]], tie_break: str = DEFAULT_TIE_BREAK) -> dict[str, Any]:
    """Expected total gap and closest-precedent ids under the min-gap rule, from per-source truth `_axes`.

    A source whose truth admits several axis values is represented by its most favourable (smallest-key) reading;
    the allowed total gaps span every value reachable as a minimum over the candidates.
    """
    order = TIE_BREAKS[tie_break]
    best: dict[str, tuple] = {}
    span: list[tuple[int, int]] = []
    for pos, p in enumerate(papers):
        ax = p.get("_axes")
        if not ax:
            continue
        reals = list(_realisations(ax, claim_system))
        if not reals:
            continue
        sid = p.get("source_id") or p.get("pmid")
        best[sid] = min(candidate_key(r, order, 0)[:-1] for r in reals)
        gaps = [r["total_gap"] for r in reals]
        span.append((min(gaps), max(gaps)))
    if not best:
        return {"total_gap": [5], "precedent_pmids": []}
    lo, hi = min(s[0] for s in span), min(s[1] for s in span)
    kmin = min(best.values())
    return {"total_gap": list(range(lo, hi + 1)), "precedent_pmids": sorted(s for s, k in best.items() if k == kmin),
            "min_gap_pmids": sorted(s for s, k in best.items() if k[0] == kmin[0])}
