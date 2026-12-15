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
import re
from typing import Any, Callable, Iterable, Optional

from hyparena.novelty.novelty_v52 import project_v52, verify_and_reduce_novelty_v52

TIE_BREAKS: dict[str, tuple[str, ...]] = {
    # the intervention is the core of a hypothesis: same agent beats a same-class agent first
    "factor_first": ("factor", "condition", "system", "maturity"),
    "condition_first": ("condition", "factor", "system", "maturity"),
    "system_first": ("system", "factor", "condition", "maturity"),
}
DEFAULT_TIE_BREAK = "factor_first"

# Maturity of a precedent = maturity of its source group (owner decisions 2026-12-13): the reader's own maturity label is
# replaced by code. Group of candidate c (c at or above the claim level): candidates d also at or above the claim level
# with condition gap(d) <= condition gap(c) + CONDITION_TOLERANCE (an adjacent condition counts, an unrelated one does
# not) and the SAME AGENT as c (maturity = replication of one agent; three siblings with one study each do not make
# an established class). When the reader names no agents (prompt v7), the factor axis stands in: factor gap(d) <=
# factor gap(c), so a sibling never matures an exact precedent.
MATURITY_MODES = ("group", "reader")
DEFAULT_MATURITY = "group"
CONDITION_TOLERANCE = 1
_PHASE = re.compile(r"phase:\s*([A-Za-z0-9_ ,/]+)", re.I)
_ALLOC = re.compile(r"allocation:\s*([A-Za-z_]+)", re.I)
_ENROLL = re.compile(r"enrollment:\s*(\d+)", re.I)


def agent_key(name: Any) -> str:
    """Normalised agent name: lowercase alphanumeric tokens of each component, components sorted ("Quercetin +
    dasatinib" == "dasatinib + quercetin")."""
    parts = re.split(r"\s*(?:\+|/|&|,|\band\b|\bwith\b|\bplus\b)\s*", str(name or "").lower())
    toks = sorted({re.sub(r"[^a-z0-9]", "", x) for x in parts} - {""})
    return "+".join(toks)


def source_strength(paper: dict[str, Any]) -> dict[str, bool]:
    """Design strength of one source: `known` (design readable), `rct2` (randomized phase 2+, or NA with n >= 100),
    `rct3` (randomized phase 3/4, NA with n >= 300, or a meta-analysis)."""
    design = str(paper.get("design") or "").lower()
    text = str(paper.get("text") or "")
    if "meta" in design:
        return {"known": True, "rct2": True, "rct3": True}
    ph = _PHASE.search(text)
    al = _ALLOC.search(text)
    en = _ENROLL.search(text)
    non_random = bool(re.search(r"non[- ]?randomi", design))
    randomized = (al.group(1).upper() == "RANDOMIZED") if al else (not non_random and ("rct" in design or "randomi" in design))
    if not ph and not randomized:
        return {"known": False, "rct2": False, "rct3": False}
    phases = {x.strip().upper() for x in re.split(r"[,/]", ph.group(1))} if ph else set()
    n = int(en.group(1)) if en else 0
    na = (not phases) or bool(phases & {"NA", "N"})
    rct2 = randomized and (bool(phases & {"PHASE2", "PHASE3", "PHASE4"}) or (na and n >= 100))
    rct3 = randomized and (bool(phases & {"PHASE3", "PHASE4"}) or (na and n >= 300))
    return {"known": True, "rct2": rct2, "rct3": rct3}


def group_maturity(claim_system: str, group: list[dict[str, Any]]) -> str:
    """Human level with readable trial design: one randomized phase 3/4 trial (or meta-analysis) or two randomized
    phase 2+ trials -> established. Otherwise (animal, cells, human literature without design): >= 3 sources."""
    if claim_system == "human_in_vivo":
        st = [source_strength(p) for p in group]
        if any(x["known"] for x in st):
            est = any(x["rct3"] for x in st) or sum(x["rct2"] for x in st) >= 2
            return "established_same_level" if est else "early_same_level"
    return "established_same_level" if len(group) >= 3 else "early_same_level"


def apply_group_maturity(raw: dict[str, Any], papers: list[dict[str, Any]],
                         condition_tolerance: int = CONDITION_TOLERANCE,
                         key_fn: Callable[[Any], str] = agent_key) -> dict[str, Any]:
    """Return `raw` with every candidate's `precedent_maturity` replaced by the maturity of its source group.

    `key_fn` names the substance of a candidate (default: the normalised string; v10:
    `substance_identity.identity_key`, so a code name and the INN fall into one group)."""
    claim = raw.get("claim_system")
    by_id = {str(p.get("source_id") or p.get("pmid")): p for p in papers}
    info = []
    for c in raw.get("candidates") or []:
        if not isinstance(c, dict):
            info.append((c, None, None))
            continue
        sid = str(c.get("pmid") or c.get("source_id") or "")
        pr = project_v52(claim, c.get("prior_system", "none"), c.get("prior_condition_match", "none"),
                         c.get("prior_factor_match", "none"), "none") if claim else None
        vec = pr["gap_vector"] if pr and pr["total_gap"] != 5 and sid in by_id else None
        info.append((c, sid, vec))
    by_agent = any(isinstance(c, dict) and key_fn(c.get("agent")) for c, _, v in info if v is not None)
    out = []
    for c, sid, v in info:
        if v is None:
            out.append(c)
            continue
        if v["system"] > 0:
            mat = "lower_level_only"
        else:
            ag = key_fn(c.get("agent"))

            def same_factor(d: dict[str, Any], w: dict[str, int]) -> bool:
                if by_agent:
                    return bool(ag) and key_fn(d.get("agent")) == ag
                return w["factor"] <= v["factor"]

            ids = sorted({s2 for d, s2, w in info if w is not None and w["system"] == 0 and same_factor(d, w)
                          and w["condition"] <= v["condition"] + condition_tolerance} | {sid})
            mat = group_maturity(claim, [by_id[i] for i in ids])
        out.append({**c, "precedent_maturity": mat})
    return {**raw, "candidates": out}


def candidate_key(proj: dict[str, Any], order: tuple[str, ...], position: int) -> tuple:
    vec = proj["gap_vector"]
    return (proj["total_gap"], proj["raw_gap_sum"], *(vec[a] for a in order), position)


def reduce_candidates(raw: dict[str, Any], *, papers: list[dict[str, Any]], tie_break: str = DEFAULT_TIE_BREAK,
                      biblio: Optional[dict[str, Any]] = None, maturity: str = DEFAULT_MATURITY,
                      key_fn: Callable[[Any], str] = agent_key) -> dict[str, Any]:
    """Verify every candidate with the production verifier and keep the closest one (see module doc).

    `maturity`: "group" (default) recomputes each candidate's maturity from its source group, "reader" keeps the label."""
    order = TIE_BREAKS[tie_break]
    raw = raw if isinstance(raw, dict) else {}
    if maturity == "group":
        raw = apply_group_maturity(raw, papers, key_fn=key_fn)
    elif maturity != "reader":
        raise ValueError(f"maturity must be one of {MATURITY_MODES}")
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
    best["maturity_mode"] = maturity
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
