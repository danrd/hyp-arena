"""Method v5.2 candidate novelty (`N`): pure-claim unified `total_gap` (`0..5`) with transparent 4-axis breakdown
and bounded within-step pre-cutoff PubMed ordering.

Design principles (strictly orthogonal to Experiment / Adequacy / Informativeness):
  1. Never reads `experiment_text` or control arms — only `Claim`, `Rationale`, and pre-cutoff literature.
  2. Measures the 4-axis integer gap between the CLAIM itself and the closest prior interventional study:
       - `gap_system`    in {0, 1, 2}: relative translational gap (`claim_system` vs `prior_system`)
           0 = same biological level (`human<-human`, `animal<-animal`, `cells<-cells`)
           1 = 1 step below (`human<-animal`, `animal<-cells`)
           2 = 2 steps below (`human<-cells`)
       - `gap_condition` in {0, 1, 2}: 0 = same_condition, 1 = same_organ_adjacent, 2 = healthy_or_unrelated
       - `gap_factor`    in {0, 1}:    0 = exact_or_partial, 1 = same_class
       - `gap_maturity`  in {0, 1}:    0 = established at same level (or crowded PubMed), 1 = early / lower-level only
  3. Exhaustively covers all 25 valid combinations without gaps or inversions:
       - Any existing precedent (24 combinations): `total_gap = min(4, gap_system + gap_condition + gap_factor + gap_maturity)` in `0..4`.
       - No relevant prior interventional precedent (1 combination): `total_gap = 5` (strictly above all precedent cells).
  4. Maps cleanly to 6 disjoint bands in `[0.0, 1.0]` (and 4 human labels `new_context / analog / new_combination / new_link`),
     with pre-`T` PubMed `biblio_novelty` acting strictly as a bounded within-step shift so it orders thousands of hypotheses
     and guarantees temporal monotonicity without ever crossing an integer `total_gap` boundary.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from hyparena.alternatives.alternatives_v3 import _span_grounded
from hyparena.alternatives.informativeness import _norm

_REGISTRY_ID_RE = re.compile(
    r"^(?:NCT\d{6,10}|ISRCTN\d{6,10}|EUCT[\w-]+|\d{4}-\d{6}-\d{2}|CTRI/[\w/-]+|ACTRN\d+|UMIN\d+|ChiCTR[\w-]+|DRKS\d+|JPRN-[\w-]+)$",
    re.IGNORECASE,
)
MIN_NOVELTY_PAPERS_FOR_MAX_GAP = 3
_PHASE1_OR_PK_RE = re.compile(
    r"\b(?:early\s+)?phase\s*(?:1|i)\b(?!\s*[/\-]\s*(?:2|ii))|\b(?:phase1|early_phase1)\b"
    r"|\b(?:pharmacokinetic|bioequivalence|dose[\-\s]escalation|first[\-\s]in[\-\s]human)\b",
    re.IGNORECASE,
)


def _is_phase1_or_pk_registry(cited: dict[str, Any]) -> bool:
    """True when an unposted registry record is explicitly Phase 1 / PK / bioequivalence / safety-only."""
    phases = cited.get("phase") or cited.get("phases") or ""
    if isinstance(phases, (list, tuple, set)):
        phase_str = " ".join(str(x) for x in phases)
    else:
        phase_str = str(phases)
    hay = f"{phase_str} {cited.get('title') or ''} {cited.get('text') or ''}"
    if re.search(r"\bphase\s*(?:2|3|4|ii|iii|iv)\b|\bphase[234]\b", hay, re.IGNORECASE):
        return False
    return bool(_PHASE1_OR_PK_RE.search(hay))


def _is_non_interventional_registry(cited: dict[str, Any]) -> bool:
    """True when an unposted registry record is explicitly observational / non-interventional."""
    st = str(cited.get("study_type") or "").strip().lower()
    des = str(cited.get("design") or "").strip().lower()
    return st == "observational" or des == "observational"


def normalize_precedent_source_id(raw: Any) -> tuple[str, str]:
    """Normalize a precedent identifier to `(canonical_id, source_type)` where `source_type in {'pmid', 'registry', 'other', ''}`."""
    text = str(raw or "").strip()
    if not text or text.lower() in ("none", "null"):
        return "", ""
    if text.upper().startswith("PMID:"):
        text = text[5:].strip()
    if text.isdigit():
        return text, "pmid"
    cleaned = re.sub(r"^(?:CT\.?GOV:|CLINICALTRIALS:|REG:|REGISTRY:|A-(?=NCT\d))", "", text, flags=re.IGNORECASE).strip()
    if _REGISTRY_ID_RE.match(cleaned):
        return (cleaned.upper() if cleaned.upper().startswith(("NCT", "ISRCTN", "EUCT", "ACTRN", "UMIN", "DRKS")) else cleaned), "registry"
    return cleaned, "other"

MAIN_LEVELS_V52: tuple[str, ...] = (
    "new_context",
    "analog",
    "new_combination",
    "new_link",
)

GAP_LABELS_V52: dict[int, str] = {
    0: "gap0_established_repeat",
    1: "gap1_one_step",
    2: "gap2_two_steps",
    3: "gap3_three_steps",
    4: "gap4_distant_precedent",
    5: "gap5_no_precedent",
}

GAP_TO_MAIN_LEVEL: dict[int, str] = {
    0: "new_context",
    1: "analog",
    2: "new_combination",
    3: "new_combination",
    4: "new_link",
    5: "new_link",
}

# 6 uniform, strictly disjoint bands in [0.0, 1.0] (width ~0.16 each, >=0.006 margin between adjacent bands)
GAP_BANDS: dict[int, tuple[float, float]] = {
    0: (0.000, 0.160),
    1: (0.167, 0.327),
    2: (0.333, 0.493),
    3: (0.500, 0.660),
    4: (0.667, 0.827),
    5: (0.833, 1.000),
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

_SYS_GAP_INT = {"same_level": 0, "one_step_below": 1, "two_steps_below": 2}
_COND_GAP_INT = {"same_condition": 0, "same_organ_adjacent": 1, "healthy_or_unrelated": 2}
_FAC_GAP_INT = {"exact_or_partial": 0, "same_class": 1}


def translational_gap(claim_system: str, prior_system: str) -> str:
    """Compute relative translational gap between `claim_system` and `prior_system`.

    Returns: `"same_level" | "one_step_below" | "two_steps_below" | "none"`.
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


def format_gap_summary(total_gap: int, gap_vector: dict[str, int], *, claim_system: str, prior_system: str, has_precedent: bool) -> str:
    """Human-readable transparent breakdown of the total novelty gap."""
    if not has_precedent:
        return "gap 5 (no prior interventional precedent)"
    parts = []
    if gap_vector["system"] > 0:
        parts.append(f"system +{gap_vector['system']} ({prior_system}->{claim_system})")
    if gap_vector["condition"] > 0:
        parts.append(f"condition +{gap_vector['condition']}")
    if gap_vector["factor"] > 0:
        parts.append(f"factor +{gap_vector['factor']}")
    if gap_vector["maturity"] > 0:
        parts.append(f"maturity +{gap_vector['maturity']}")
    if not parts:
        return "gap 0 (established exact precedent at same level)"
    raw_sum = sum(gap_vector.values())
    cap_note = f", capped from {raw_sum}" if raw_sum > total_gap else ""
    return f"gap {total_gap} = " + " · ".join(parts) + cap_note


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
    """Deterministically compute unified `total_gap` (`0..5`), 4-axis breakdown, main label, and bounded `[0, 1]` score."""
    g_sys_str = translational_gap(claim_system, prior_system)
    has_precedent = (
        g_sys_str in _SYS_GAP_INT
        and prior_condition in _COND_GAP_INT
        and prior_factor in _FAC_GAP_INT
    )

    if claim_system == "human_in_vivo":
        is_established = (maturity == "established_same_level") or (n_xy_rct >= 5) or (n_xy >= 100 and n_xy_rct >= 2)
    else:
        is_established = (maturity == "established_same_level") or (n_xy >= 30)

    if not has_precedent:
        gap_vec = {"system": 2, "condition": 2, "factor": 1, "maturity": 1}
        raw_gap_sum = 6
        total_gap = 5
    else:
        gs = _SYS_GAP_INT[g_sys_str]
        gc = _COND_GAP_INT[prior_condition]
        gf = _FAC_GAP_INT[prior_factor]
        gm = 0 if (gs == 0 and is_established) else 1
        gap_vec = {"system": gs, "condition": gc, "factor": gf, "maturity": gm}
        raw_gap_sum = gs + gc + gf + gm
        total_gap = min(4, raw_gap_sum)

    main_level = GAP_TO_MAIN_LEVEL[total_gap]
    main_idx = MAIN_LEVELS_V52.index(main_level)
    gap_label = GAP_LABELS_V52[total_gap]
    lo, hi = GAP_BANDS[total_gap]

    if biblio_novelty is None:
        score = round((lo + hi) / 2.0, 4)
    else:
        b = max(0.0, min(1.0, float(biblio_novelty)))
        score = round(lo + (hi - lo) * b, 4)

    return {
        "total_gap": total_gap,
        "raw_gap_sum": raw_gap_sum,
        "gap_label": gap_label,
        "gap_vector": gap_vec,
        "gap_summary": format_gap_summary(
            total_gap, gap_vec, claim_system=claim_system, prior_system=prior_system, has_precedent=has_precedent
        ),
        "main_level": main_level,
        "main_index": main_idx,
        "novelty_score": score,
        "translational_gap": g_sys_str,
        "is_established": is_established,
    }


def verify_and_reduce_novelty_v52(
    raw_signals: dict[str, Any],
    *,
    papers: list[dict[str, Any]],
    biblio: Optional[dict[str, Any]] = None,
    exclude_source_ids: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Deterministically verify cited PMID or pre-cutoff registry precedent & verbatim quote and compute v5.2 `total_gap`."""
    guards: list[str] = []
    excluded_ids: set[str] = set()
    for raw_ex in exclude_source_ids or set():
        ex_norm, _ = normalize_precedent_source_id(raw_ex)
        if ex_norm:
            excluded_ids.add(ex_norm.upper())

    paper_by_id: dict[str, dict[str, Any]] = {}
    unique_paper_keys: set[str] = set()
    for p in papers or []:
        if not isinstance(p, dict):
            continue
        canonical_p_key = ""
        for key in ("pmid", "source_id", "registry_id", "record_id"):
            val = p.get(key)
            if not val:
                continue
            raw_k = str(val).strip()
            norm_k, _ = normalize_precedent_source_id(raw_k)
            if not canonical_p_key and (norm_k or raw_k):
                canonical_p_key = (norm_k or raw_k).upper()
            if raw_k:
                paper_by_id[raw_k] = p
                paper_by_id[raw_k.upper()] = p
            if norm_k:
                paper_by_id[norm_k] = p
                paper_by_id[norm_k.upper()] = p
        if canonical_p_key and canonical_p_key not in excluded_ids:
            unique_paper_keys.add(canonical_p_key)
    n_papers_checked = len(unique_paper_keys)

    claim_sys = str(raw_signals.get("claim_system") or "human_in_vivo").strip().lower()
    if claim_sys not in CLAIM_SYSTEM_VALUES:
        claim_sys = "human_in_vivo"

    prec = raw_signals.get("closest_precedent") if isinstance(raw_signals.get("closest_precedent"), dict) else {}
    raw_input_id = prec.get("source_id") or prec.get("registry_id") or prec.get("pmid") or ""
    norm_id, src_type = normalize_precedent_source_id(raw_input_id)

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

    cited = (
        paper_by_id.get(norm_id)
        or paper_by_id.get(norm_id.upper())
        or paper_by_id.get(str(raw_input_id).strip())
    ) if norm_id else None

    if norm_id and norm_id.upper() in excluded_ids:
        guards.append("self_registry_precedent_dropped")
        norm_id, src_type, p_sys, p_cond, p_fac, mat, p_quote = "", "", "none", "none", "none", "none", ""
    elif norm_id and cited is None:
        guards.append("unverified_precedent_pmid_dropped" if src_type == "pmid" else "unverified_precedent_source_dropped")
        norm_id, src_type, p_sys, p_cond, p_fac, mat, p_quote = "", "", "none", "none", "none", "none", ""
    elif cited is not None:
        dropped_unposted = False
        if src_type == "registry" and (cited.get("has_results") is False or cited.get("results_posted") is False):
            if _is_phase1_or_pk_registry(cited):
                guards.append("registry_phase1_without_results_dropped")
                norm_id, src_type, p_sys, p_cond, p_fac, mat, p_quote = "", "", "none", "none", "none", "none", ""
                dropped_unposted = True
            elif _is_non_interventional_registry(cited):
                guards.append("registry_non_interventional_without_results_dropped")
                norm_id, src_type, p_sys, p_cond, p_fac, mat, p_quote = "", "", "none", "none", "none", "none", ""
                dropped_unposted = True
            else:
                # Pre-cutoff interventional Phase 2/3 registry protocol without posted results still proves
                # the question was already asked before cutoff (never established_same_level since unposted).
                guards.append("registry_unposted_precedent_admitted")
                if mat == "established_same_level":
                    mat = "early_same_level"
                    guards.append("registry_unposted_maturity_capped")
        if not dropped_unposted:
            norm_paper = _norm(str(cited.get("text") or ""))
            if p_quote and norm_paper and not _span_grounded(p_quote, norm_paper):
                guards.append("ungrounded_precedent_quote_cleared")
                p_quote = ""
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
    thin_packet = bool(proj["total_gap"] == 5 and n_papers_checked < MIN_NOVELTY_PAPERS_FOR_MAX_GAP)
    if thin_packet:
        guards.append("thin_literature_packet")
    return {
        **proj,
        "claim_system": claim_sys,
        "n_papers_checked": n_papers_checked,
        "thin_packet": thin_packet,
        "novelty_confidence": "low_thin_packet" if thin_packet else "normal",
        "closest_precedent": {
            "pmid": norm_id if src_type == "pmid" else None,
            "source_id": norm_id or None,
            "source_type": src_type or None,
            "prior_system": p_sys,
            "prior_condition_match": p_cond,
            "prior_factor_match": p_fac,
            "precedent_maturity": mat,
            "precedent_quote": p_quote,
        },
        "canonical_query": raw_signals.get("canonical_query") if isinstance(raw_signals.get("canonical_query"), dict) else {},
        "biblio": biblio if isinstance(biblio, dict) else None,
        "guards_triggered": guards,
        "rationale_brief": str(raw_signals.get("rationale_brief") or "").strip(),
    }


def _packet_from_live(
    cvs: list[Any],
    alt_ver: Optional[dict[str, Any]] = None,
    posted_trials: Optional[list[dict[str, Any]]] = None,
    unposted_trials: Optional[list[dict[str, Any]]] = None,
    *,
    policy_id: str = "legacy",
) -> list[dict[str, Any]]:
    """Build the deduplicated pre-cutoff papers packet from live Pydantic or dict `ClaimVerification` objects,
    plus pre-cutoff ClinicalTrials.gov entries (both directly posted results and unposted interventional protocols)."""
    from hyparena.novelty.novelty_v51 import build_papers_packet

    if policy_id not in ("legacy", "v62a"):
        raise ValueError(f"Unknown novelty packet policy: {policy_id}")
    vers_d = [
        cv.model_dump(by_alias=True) if hasattr(cv, "model_dump") else dict(cv)
        for cv in (cvs or [])
    ]
    alts_d = {
        k: (v.model_dump(by_alias=True) if hasattr(v, "model_dump") else dict(v))
        for k, v in (alt_ver or {}).items()
    }
    packet = build_papers_packet({"verifications": vers_d, "alternatives": alts_d},
                                 stable_routes=policy_id == "v62a")
    existing = {str(p.get("source_id") or p.get("pmid") or "").upper() for p in packet}
    for tr in posted_trials or []:
        if not isinstance(tr, dict):
            continue
        nct, src_type = normalize_precedent_source_id(tr.get("nct_id") or tr.get("source_id") or "")
        if not nct or src_type != "registry" or nct.upper() in existing:
            continue
        existing.add(nct.upper())
        parts = [
            str(tr.get("brief_title") or "").strip(),
            f"Conditions: {', '.join(tr.get('conditions') or [])}" if tr.get("conditions") else "",
            str(tr.get("summary") or "").strip(),
        ]
        text = " | ".join(p for p in parts if p)
        packet.append({
            "pmid": nct,
            "source_id": nct,
            "source_type": "registry",
            "has_results": True,
            "results_posted": tr.get("results_posted") or True,
            "slots": ["ctgov_posted"],
            "design": "rct",
            "species": "human",
            "system": "human_in_vivo",
            "intervention_match": "exact",
            "text": text,
        })
    for tr in unposted_trials or []:
        if not isinstance(tr, dict):
            continue
        nct, src_type = normalize_precedent_source_id(tr.get("nct_id") or tr.get("source_id") or "")
        if not nct or src_type != "registry" or nct.upper() in existing:
            continue
        existing.add(nct.upper())
        parts = [
            str(tr.get("brief_title") or tr.get("title") or "").strip(),
            f"Conditions: {', '.join(tr.get('conditions') or [])}" if tr.get("conditions") else "",
            str(tr.get("summary") or "").strip(),
        ]
        text = " | ".join(p for p in parts if p)
        st_type = str(tr.get("study_type") or "").strip()
        des_val = "observational" if st_type.lower() == "observational" else "rct"
        packet.append({
            "pmid": nct,
            "source_id": nct,
            "source_type": "registry",
            "has_results": False,
            "phase": tr.get("phase") or tr.get("phases") or "",
            "study_type": st_type,
            "title": str(tr.get("brief_title") or tr.get("title") or "").strip(),
            "slots": ["ctgov_unposted"],
            "design": des_val,
            "species": "human",
            "system": "human_in_vivo",
            "intervention_match": "exact",
            "text": text,
        })
    return packet


def assess_novelty_v52(
    client: Any,
    card: Any,
    cvs: list[Any],
    alt_ver: Optional[dict[str, Any]] = None,
    *,
    claim_text: str = "",
    rationale_text: str = "",
    as_of: str = "",
    family: Optional[str] = None,
    avoid: frozenset[str] = frozenset(),
    log: Optional[list[dict[str, Any]]] = None,
    version: str = "v6_rel_pm",
    biblio_fn: Any = None,
    posted_trials: Optional[list[dict[str, Any]]] = None,
    unposted_trials: Optional[list[dict[str, Any]]] = None,
    policy_id: str = "legacy",
) -> dict[str, Any]:
    """Run Method v5.2/v6.0 pure-claim novelty assessment (`v6_rel_pm` + pre-cutoff PubMed within-step ordering).

    Intentionally NEVER passes `experiment_text` or control arms to the LLM so `N` stays strictly orthogonal
    to `Adequacy` and `Informativeness`.
    """
    from hyparena.card.llm import ask
    from hyparena.novelty.bibliometric import compute_bibliometric_novelty

    papers = _packet_from_live(cvs, alt_ver, posted_trials=posted_trials, unposted_trials=unposted_trials,
                               policy_id=policy_id)
    claim = (claim_text or getattr(card, "claim_plain", "") or "").strip()
    if not claim and isinstance(card, dict):
        claim = str(card.get("claim_plain") or "").strip()
    raw, _ = ask(
        client,
        role="novelty_signals",
        family=family,
        avoid=avoid,
        template="novelty_signals",
        version=version,
        variables={
            "as_of": as_of or "",
            "claim": claim,
            "rationale": (rationale_text or "").strip(),
            "papers": papers,
        },
        log=log,
    )
    raw_dict = raw if isinstance(raw, dict) else {"closest_precedent": {}, "canonical_query": {}}
    cq = raw_dict.get("canonical_query") if isinstance(raw_dict.get("canonical_query"), dict) else {}
    inv_term = str(cq.get("intervention_term") or "").strip()
    cond_term = str(cq.get("condition_term") or "").strip()

    biblio = None
    fn = compute_bibliometric_novelty if biblio_fn is None else biblio_fn
    if inv_term and cond_term and fn is not False:
        try:
            biblio = fn(inv_term, cond_term, as_of=as_of or None)
        except Exception:  # noqa: BLE001 - PubMed hiccup never fails a card; falls back to band midpoint
            biblio = None

    own_ids: set[str] = set()
    reg_dict = None
    if isinstance(card, dict):
        cid = str(card.get("id") or "")
        reg_dict = (card.get("decisive_experiment") or {}).get("registry")
    else:
        cid = str(getattr(card, "id", "") or "")
        de = getattr(card, "decisive_experiment", None)
        reg_dict = getattr(de, "registry", None) if de is not None else None
    for cand_id in (cid, (reg_dict or {}).get("nct_id") if isinstance(reg_dict, dict) else None):
        n_id, s_tp = normalize_precedent_source_id(cand_id)
        if n_id and s_tp == "registry":
            own_ids.add(n_id)

    return verify_and_reduce_novelty_v52(
        raw_dict, papers=papers, biblio=biblio, exclude_source_ids=own_ids or None
    )
