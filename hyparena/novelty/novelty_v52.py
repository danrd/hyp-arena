"""Method v5.2 candidate novelty (`N`): pure-claim, relative system-gap 8-sublevel ladder with bounded within-sublevel PubMed ordering.

Design principles (strictly orthogonal to Experiment / Adequacy / Informativeness):
  1. Never reads `experiment_text` or control arms — only `Claim`, `Rationale`, and pre-cutoff literature.
  2. Measures the RELATIVE translational gap between `claim_system` (what the CLAIM itself is about:
     `human_in_vivo > animal_in_vivo > cells_or_ex_vivo`) and `prior_system` (what the closest prior
     interventional paper tested):
       - gap == 0 (same_level): human<-human, animal<-animal, or cells<-cells
         -> primitive cell or mouse repeats honestly drop to `1A_established.exact` (`new_context`)!
       - gap == 1 (one_step_below): human<-animal or animal<-cells -> `3A`/`3B` (`new_combination`)
       - gap == 2 (two_steps_below): human<-cells -> `4A` (`new_link`)
       - no relevant prior interventional study -> `4B` (`new_link.unexplored`)
  3. Scoring uses 4 uniform main quarters (`[0.00, 0.25, 0.50, 0.75, 1.00]`), split cleanly into
     2 named sub-levels per quarter (8 sub-levels total, zero hand-tuned weights), with pre-`T`
     PubMed `biblio_novelty` acting strictly as a bounded within-sublevel shift (`<= 0.11`) so it
     can break ties across thousands of hypotheses without ever crossing a sub-level boundary.
"""
from __future__ import annotations

from typing import Any, Optional

from hyparena.alternatives.alternatives_v3 import _span_grounded
from hyparena.alternatives.informativeness import _norm

MAIN_LEVELS_V52: tuple[str, ...] = (
    "new_context",
    "analog",
    "new_combination",
    "new_link",
)

SUBLEVELS_V52: tuple[str, ...] = (
    "1A_established.exact",
    "1B_established.same_class",
    "2A_early_same_system.same_condition",
    "2B_same_system.adjacent_condition",
    "3A_transfer.direct",
    "3B_transfer.indirect",
    "4A_new_link.two_step_gap_or_distant",
    "4B_new_link.unexplored",
)

# Uniform 4 quarters x 2 halves -> strictly disjoint [lo, hi] bands inside [0.0, 1.0]
SUBLEVEL_BANDS: dict[str, tuple[float, float]] = {
    "1A_established.exact": (0.00, 0.115),
    "1B_established.same_class": (0.125, 0.240),
    "2A_early_same_system.same_condition": (0.250, 0.365),
    "2B_same_system.adjacent_condition": (0.375, 0.490),
    "3A_transfer.direct": (0.500, 0.615),
    "3B_transfer.indirect": (0.625, 0.740),
    "4A_new_link.two_step_gap_or_distant": (0.750, 0.865),
    "4B_new_link.unexplored": (0.875, 1.000),
}

SYSTEM_RANK: dict[str, int] = {
    "cells_or_ex_vivo": 0,
    "animal_in_vivo": 1,
    "human_in_vivo": 2,
}

CLAIM_SYSTEM_VALUES: tuple[str, ...] = ("human_in_vivo", "animal_in_vivo", "cells_or_ex_vivo")
PRIOR_SYSTEM_VALUES: tuple[str, ...] = ("human_in_vivo", "animal_in_vivo", "cells_or_ex_vivo", "none")
PRIOR_CONDITION_VALUES: tuple[str, ...] = ("same_condition", "same_organ_adjacent", "healthy_or_unrelated", "none")
PRIOR_FACTOR_VALUES: tuple[str, ...] = ("exact_or_partial", "same_class", "none")
MATURITY_VALUES: tuple[str, ...] = ("established_same_level", "early_same_level", "lower_level_only", "none")


def translational_gap(claim_system: str, prior_system: str) -> str:
    """Compute relative translational gap between `claim_system` and `prior_system`.

    Returns: `"same_level" | "one_step_below" | "two_steps_below" | "none"`.
    If `prior_system` is at or ABOVE `claim_system` (e.g., human trial already exists for a cell/mouse claim),
    the gap is `"same_level"` (already established at or above the claim's biological level).
    """
    if prior_system not in SYSTEM_RANK:
        return "none"
    c_rank = SYSTEM_RANK.get(claim_system, 2)
    p_rank = SYSTEM_RANK[prior_system]
    diff = c_rank - p_rank
    if diff <= 0:
        return "same_level"
    if diff == 1:
        return "one_step_below"
    return "two_steps_below"


def project_v52(
    claim_system: str,
    prior_system: str,
    prior_condition: str,
    prior_factor: str,
    maturity: str,
    *,
    biblio_novelty: Optional[float] = None,
    n_xy: int = 0,
    n_xy_rct: int = 0,
) -> dict[str, Any]:
    """Deterministically map verified relative precedent signals + optional PubMed counts into 8 sub-levels and `[0, 1]` score."""
    gap = translational_gap(claim_system, prior_system)
    # Maturity / crowdedness at the SAME biological level:
    # - for human_in_vivo: established Phase 2/3 / meta-analysis OR >=5 clinical RCTs OR (>=100 papers & >=2 RCTs)
    # - for animal/cells: established_same_level (multiple prior animal/cell studies) OR >=30 joint PubMed papers
    if claim_system == "human_in_vivo":
        is_established = (maturity == "established_same_level") or (n_xy_rct >= 5) or (n_xy >= 100 and n_xy_rct >= 2)
    else:
        is_established = (maturity == "established_same_level") or (n_xy >= 30)

    if gap == "same_level":
        if prior_condition == "same_condition":
            if prior_factor == "exact_or_partial":
                sub = "1A_established.exact" if is_established else "2A_early_same_system.same_condition"
            elif prior_factor == "same_class":
                sub = "1B_established.same_class" if is_established else "2A_early_same_system.same_condition"
            else:
                sub = "4B_new_link.unexplored"
        elif prior_condition == "same_organ_adjacent":
            sub = "2B_same_system.adjacent_condition" if prior_factor == "exact_or_partial" else "3B_transfer.indirect"
        elif prior_condition == "healthy_or_unrelated":
            sub = "3A_transfer.direct" if prior_factor == "exact_or_partial" else "3B_transfer.indirect"
        else:
            sub = "4B_new_link.unexplored"
    elif gap == "one_step_below":
        if prior_condition == "same_condition" and prior_factor == "exact_or_partial":
            sub = "3A_transfer.direct"
        elif (prior_condition in ("same_organ_adjacent", "healthy_or_unrelated") and prior_factor == "exact_or_partial") or (
            prior_condition == "same_condition" and prior_factor == "same_class"
        ):
            sub = "3B_transfer.indirect"
        else:
            sub = "4A_new_link.two_step_gap_or_distant"
    elif gap == "two_steps_below":
        if (prior_condition == "same_condition" and prior_factor == "exact_or_partial") or n_xy > 0:
            sub = "4A_new_link.two_step_gap_or_distant"
        else:
            sub = "4B_new_link.unexplored"
    else:
        sub = "4B_new_link.unexplored"

    sub_idx = SUBLEVELS_V52.index(sub)
    main_idx = int(sub[0]) - 1
    main_level = MAIN_LEVELS_V52[main_idx]
    lo, hi = SUBLEVEL_BANDS[sub]

    # Bounded within-sublevel shift from pre-cutoff PubMed rarity (strictly inside [lo, hi])
    if biblio_novelty is None:
        score = round((lo + hi) / 2.0, 4)
    else:
        b = max(0.0, min(1.0, float(biblio_novelty)))
        score = round(lo + (hi - lo) * b, 4)

    return {
        "main_level": main_level,
        "main_index": main_idx,
        "sublevel": sub,
        "sublevel_index": sub_idx,
        "novelty_score": score,
        "translational_gap": gap,
        "is_established": is_established,
    }


def verify_and_reduce_novelty_v52(
    raw_signals: dict[str, Any],
    *,
    papers: list[dict[str, Any]],
    biblio: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Deterministically verify cited PMID & verbatim quote and project to the 8-sublevel v5.2 novelty vector."""
    guards: list[str] = []
    paper_by_pmid = {str(p.get("pmid") or "").removeprefix("PMID:").strip(): p for p in (papers or [])}

    claim_sys = str(raw_signals.get("claim_system") or "human_in_vivo").strip().lower()
    if claim_sys not in CLAIM_SYSTEM_VALUES:
        claim_sys = "human_in_vivo"

    prec = raw_signals.get("closest_precedent") if isinstance(raw_signals.get("closest_precedent"), dict) else {}
    raw_pmid = str(prec.get("pmid") or "").removeprefix("PMID:").strip()
    if raw_pmid.lower() in ("", "none", "null"):
        raw_pmid = ""

    p_sys = str(prec.get("prior_system") or "none").strip().lower()
    p_cond = str(prec.get("prior_condition_match") or "none").strip().lower()
    p_fac = str(prec.get("prior_factor_match") or "none").strip().lower()
    mat = str(prec.get("precedent_maturity") or "none").strip().lower()
    p_quote = str(prec.get("precedent_quote") or "").strip()

    if p_sys not in PRIOR_SYSTEM_VALUES:
        p_sys = "none"
    if p_cond not in PRIOR_CONDITION_VALUES:
        p_cond = "none"
    if p_fac not in PRIOR_FACTOR_VALUES:
        p_fac = "none"
    if mat not in MATURITY_VALUES:
        mat = "none"

    cited = paper_by_pmid.get(raw_pmid) if raw_pmid else None
    if raw_pmid and cited is None:
        guards.append("unverified_precedent_pmid_dropped")
        raw_pmid, p_sys, p_cond, p_fac, mat, p_quote = "", "none", "none", "none", "none", ""
    elif cited is not None:
        norm_paper = _norm(str(cited.get("text") or ""))
        if p_quote and norm_paper and not _span_grounded(p_quote, norm_paper):
            guards.append("ungrounded_precedent_quote_cleared")
            p_quote = ""
        # Enforce metadata consistency: never allow a cells/animal paper to be reported as human_in_vivo
        des = str(cited.get("design") or "").lower()
        sys_p = str(cited.get("system") or "").lower()
        if p_sys == "human_in_vivo":
            if des == "cells" or sys_p in ("in_vitro", "ex_vivo"):
                p_sys = "cells_or_ex_vivo"
                guards.append("paper_design_capped_cells")
            elif des == "animal":
                p_sys = "animal_in_vivo"
                guards.append("paper_design_capped_animal")
    else:
        if p_sys != "none" or p_cond != "none" or p_fac != "none":
            guards.append("precedent_without_pmid_reset")
        p_sys, p_cond, p_fac, mat, p_quote = "none", "none", "none", "none", ""

    b_nov = biblio.get("biblio_novelty") if isinstance(biblio, dict) else None
    n_xy = int(biblio.get("n_xy", 0)) if isinstance(biblio, dict) else 0
    n_rct = int(biblio.get("n_xy_rct", 0)) if isinstance(biblio, dict) else 0

    proj = project_v52(
        claim_sys,
        p_sys,
        p_cond,
        p_fac,
        mat,
        biblio_novelty=b_nov,
        n_xy=n_xy,
        n_xy_rct=n_rct,
    )
    return {
        **proj,
        "claim_system": claim_sys,
        "closest_precedent": {
            "pmid": raw_pmid or None,
            "prior_system": p_sys,
            "prior_condition_match": p_cond,
            "prior_factor_match": p_fac,
            "precedent_maturity": mat,
            "precedent_quote": p_quote,
        },
        "canonical_query": raw_signals.get("canonical_query") if isinstance(raw_signals.get("canonical_query"), dict) else {},
        "guards_triggered": guards,
        "rationale_brief": str(raw_signals.get("rationale_brief") or "").strip(),
    }
