"""Method v5.1 candidate novelty (`N`): 3-signal structured decomposition with deterministic verbatim guards
and pluggable ladder projections (`4-level`, `5-level with translation`, `5-level with causal_fork`).

See `specs/novelty/novelty-v51-3signals-2026-12-07.yaml`.

Primary 4-level self-evident ladder (reusing established HypArena names):
  0. `new_context`      - same system + same condition + exact/partial factor, no verified isolating contrast
  1. `analog`           - same class in same condition, or exact/class in adjacent condition of same organ/domain
  2. `new_combination`  - transfer from healthy/unrelated condition or preclinical model, OR verified active
                          isolating contrast (`factorial_interaction`, `sign_or_information_reversal`,
                          `mechanistic_dissociation`) on a known factor/system
  3. `new_link`         - no prior interventional precedent in the target system, or preclinical-only precedent
                          combined with a verified active isolating contrast

Note: Does not modify frozen Method v5.0 defaults (`novelty_v34.py` / `profiles_v5.yaml`).
"""
from __future__ import annotations

from typing import Any, Optional

from hyparena.alternatives.alternatives_v3 import _span_grounded
from hyparena.alternatives.informativeness import _norm

LEVELS_V51: tuple[str, ...] = (
    "new_context",
    "analog",
    "new_combination",
    "new_link",
)

LEVELS_5_TRANSLATION: tuple[str, ...] = (
    "new_context",
    "analog",
    "translation",
    "new_combination",
    "new_link",
)

LEVELS_5_FORK: tuple[str, ...] = (
    "new_context",
    "analog",
    "transfer",
    "causal_fork",
    "new_link",
)

PRIOR_SYSTEM_VALUES: tuple[str, ...] = ("same_system", "other_species_or_in_vitro", "none")
PRIOR_CONDITION_VALUES: tuple[str, ...] = ("same_condition", "same_organ_adjacent", "healthy_or_unrelated", "none")
PRIOR_FACTOR_VALUES: tuple[str, ...] = ("exact_or_partial", "same_class", "none")
CONTRAST_VALUES: tuple[str, ...] = (
    "none",
    "schedule_dose_window",
    "factorial_interaction",
    "sign_or_information_reversal",
    "mechanistic_dissociation",
)
ISOLATING_CONTRASTS: frozenset[str] = frozenset(
    {"factorial_interaction", "sign_or_information_reversal", "mechanistic_dissociation"}
)


def infer_target_system(case: dict[str, Any]) -> str:
    """Infer target experimental system category (`human_in_vivo | human_ex_vivo | animal | cells | other`)."""
    card = case.get("card") or {}
    de = card.get("decisive_experiment") or {}
    sys_name = str(de.get("system") or "unknown").strip().lower()
    exp_l = (str(case.get("experiment_text") or "") + " " + str(de.get("span") or "")).lower()
    if sys_name == "human":
        if any(k in exp_l for k in ("ex vivo", "excised", "surgical margin", "resected", "tissue strip", "biopsy prep")):
            return "human_ex_vivo"
        return "human_in_vivo"
    if sys_name in ("mouse", "rat", "worm", "fly", "animal", "pig", "rabbit", "dog", "primate"):
        return "animal"
    if sys_name in ("cells", "in_vitro", "yeast", "organoid"):
        return "cells"
    return "other"


def build_papers_packet(case: dict[str, Any], *, include_background: bool = False,
                        stable_routes: bool = False) -> list[dict[str, Any]]:
    """Collect deduplicated pre-T evidence papers across all links (`c1+`, `c2+`, `alternatives`) for novelty checks."""
    by_pmid: dict[str, dict[str, Any]] = {}
    matches: dict[str, dict[str, set[str]]] = {}

    def _add(slot: str, rec: dict[str, Any]) -> None:
        from hyparena.novelty.novelty_v52 import normalize_precedent_source_id

        raw_id = str(rec.get("record_id") or rec.get("source_id") or rec.get("registry_id") or "").strip()
        norm_id, src_type = normalize_precedent_source_id(raw_id)
        if not norm_id:
            return
        entry = by_pmid.get(norm_id)
        match = str((rec.get("qualifiers_match") or {}).get("intervention_match") or "").strip().lower()
        if stable_routes:
            matches.setdefault(norm_id, {}).setdefault(slot, set()).add(match)
        quote = str(rec.get("quote") or "").strip()
        meta_bits = [
            str(rec.get(k) or "").strip()
            for k in ("actual_system", "actual_contrast", "actual_outcome")
            if str(rec.get(k) or "").strip()
        ]
        snippet = " | ".join([*meta_bits, quote]) if meta_bits and quote else (quote or " | ".join(meta_bits))
        if entry is None:
            by_pmid[norm_id] = {
                "pmid": norm_id,
                "source_id": norm_id,
                "source_type": src_type,
                **({"has_results": rec["has_results"]} if "has_results" in rec else {}),
                **({"results_posted": rec["results_posted"]} if "results_posted" in rec else {}),
                **({"phase": rec["phase"]} if "phase" in rec else {}),
                **({"study_type": rec["study_type"]} if "study_type" in rec else {}),
                **({"title": rec["title"]} if "title" in rec else {}),
                "slots": [slot],
                "design": str(rec.get("design") or "unknown").strip().lower(),
                "species": str(rec.get("species") or "unknown").strip().lower(),
                "system": str(rec.get("system") or "").strip().lower(),
                "intervention_match": match,
                "snippets": [snippet] if snippet else [],
            }
        else:
            if slot not in entry["slots"]:
                entry["slots"].append(slot)
            if snippet and snippet not in entry["snippets"]:
                entry["snippets"].append(snippet)
            for opt_k in ("has_results", "results_posted", "phase", "study_type", "title"):
                if opt_k in rec and opt_k not in entry:
                    entry[opt_k] = rec[opt_k]

    for v in case.get("verifications") or []:
        vid = str(v.get("id") or "")
        if not include_background and vid == "c0":
            continue
        for r in (v.get("evidence") or []) + (v.get("counterevidence") or []):
            if isinstance(r, dict):
                _add(vid, r)

    alternatives = (case.get("alternatives") or {}).items()
    if stable_routes:
        alternatives = sorted(alternatives)
    for aid, av in alternatives:
        if not isinstance(av, dict):
            continue
        for r in (av.get("evidence") or []) + (av.get("counterevidence") or []):
            if isinstance(r, dict):
                _add(f"alt:{aid}", r)

    out = []
    for pmid, item in sorted(by_pmid.items()):
        row = {
            "pmid": pmid,
            "source_id": item["source_id"],
            "source_type": item["source_type"],
            "slots": item["slots"],
            "design": item["design"],
            "species": item["species"],
            "system": item["system"],
            "intervention_match": item["intervention_match"],
            "text": " ; ".join(item["snippets"]),
        }
        if stable_routes and len(set().union(*matches[pmid].values())) > 1:
            # Matching is relative to each claim. No single paper-level label in this case.
            row["intervention_match"] = ""
            row["intervention_match_by_slot"] = {slot: sorted(values) for slot, values in matches[pmid].items()}
        for opt_k in ("has_results", "results_posted", "phase", "study_type", "title"):
            if opt_k in item:
                row[opt_k] = item[opt_k]
        out.append(row)
    return out


def project_signals(
    p_sys: str,
    p_cond: str,
    p_fac: str,
    c_type: str,
    *,
    scheme: str = "4level",
) -> tuple[str, int, str]:
    """Project verified 3-signal tuples onto one of the candidate novelty ladders.

    Schemes:
      - `4level`: `new_context < analog < new_combination < new_link` (default)
      - `5level_translation`: `new_context < analog < translation < new_combination < new_link`
      - `5level_fork`: `new_context < analog < transfer < causal_fork < new_link`
    """
    isolating_fork = c_type in ISOLATING_CONTRASTS

    # Determine atomic semantic bucket first
    if p_sys == "same_system":
        if p_cond == "same_condition" and p_fac == "exact_or_partial":
            bucket = "fork_on_known" if isolating_fork else "same_context"
        elif (p_cond == "same_condition" and p_fac == "same_class") or (
            p_cond == "same_organ_adjacent" and p_fac in ("exact_or_partial", "same_class")
        ):
            bucket = "fork_on_known" if isolating_fork else "analog_or_adj"
        elif p_cond == "none" and p_fac == "none":
            bucket = "no_precedent"
        else:
            bucket = "cross_condition_transfer"
    elif p_sys == "other_species_or_in_vitro":
        bucket = "preclinical_plus_fork" if isolating_fork else "preclinical_transfer"
    else:
        bucket = "no_precedent"

    if scheme == "4level":
        ladder = LEVELS_V51
        mapping = {
            "same_context": "new_context",
            "analog_or_adj": "analog",
            "preclinical_transfer": "new_combination",
            "cross_condition_transfer": "new_combination",
            "fork_on_known": "new_combination",
            "preclinical_plus_fork": "new_link",
            "no_precedent": "new_link",
        }
    elif scheme == "5level_translation":
        ladder = LEVELS_5_TRANSLATION
        mapping = {
            "same_context": "new_context",
            "analog_or_adj": "analog",
            "preclinical_transfer": "translation",
            "cross_condition_transfer": "new_combination",
            "fork_on_known": "new_combination",
            "preclinical_plus_fork": "new_link",
            "no_precedent": "new_link",
        }
    elif scheme == "5level_fork":
        ladder = LEVELS_5_FORK
        mapping = {
            "same_context": "new_context",
            "analog_or_adj": "analog",
            "preclinical_transfer": "transfer",
            "cross_condition_transfer": "transfer",
            "fork_on_known": "causal_fork",
            "preclinical_plus_fork": "new_link",
            "no_precedent": "new_link",
        }
    else:
        raise ValueError(f"unknown projection scheme: {scheme!r}")

    level = mapping[bucket]
    return level, ladder.index(level), bucket


def verify_and_reduce_novelty_v51(
    raw_signals: dict[str, Any],
    *,
    experiment_text: str,
    papers: list[dict[str, Any]],
    target_system: str = "human_in_vivo",
    scheme: str = "4level",
) -> dict[str, Any]:
    """Deterministically verify verbatim grounding of LLM-extracted novelty signals and reduce to the chosen ladder."""
    guards: list[str] = []
    paper_by_pmid = {str(p.get("pmid") or "").removeprefix("PMID:").strip(): p for p in (papers or [])}

    prec_in = raw_signals.get("closest_precedent") if isinstance(raw_signals.get("closest_precedent"), dict) else {}
    raw_pmid = str(prec_in.get("pmid") or "").removeprefix("PMID:").strip()
    if raw_pmid.lower() in ("", "none", "null"):
        raw_pmid = ""

    p_sys = str(prec_in.get("prior_system_match") or "none").strip().lower()
    p_cond = str(prec_in.get("prior_condition_match") or "none").strip().lower()
    p_fac = str(prec_in.get("prior_factor_match") or "none").strip().lower()
    p_quote = str(prec_in.get("precedent_quote") or "").strip()

    if p_sys not in PRIOR_SYSTEM_VALUES:
        p_sys = "none"
    if p_cond not in PRIOR_CONDITION_VALUES:
        p_cond = "none"
    if p_fac not in PRIOR_FACTOR_VALUES:
        p_fac = "none"

    cited_paper: Optional[dict[str, Any]] = paper_by_pmid.get(raw_pmid) if raw_pmid else None
    if raw_pmid and cited_paper is None:
        guards.append("unverified_precedent_pmid_dropped")
        raw_pmid = ""
        p_sys, p_cond, p_fac, p_quote = "none", "none", "none", ""
    elif cited_paper is not None:
        norm_paper = _norm(str(cited_paper.get("text") or ""))
        if p_quote and norm_paper and not _span_grounded(p_quote, norm_paper):
            guards.append("ungrounded_precedent_quote_cleared")
            p_quote = ""
        des = str(cited_paper.get("design") or "").lower()
        sys_p = str(cited_paper.get("system") or "").lower()
        if target_system == "human_in_vivo" and p_sys == "same_system":
            if des in ("cells", "animal") or sys_p in ("in_vitro", "ex_vivo"):
                p_sys = "other_species_or_in_vitro"
                guards.append("human_in_vivo_capped_preclinical_paper")
    else:
        if p_sys != "none" or p_cond != "none" or p_fac != "none":
            guards.append("precedent_without_pmid_reset")
        p_sys, p_cond, p_fac, p_quote = "none", "none", "none", ""

    cont_in = raw_signals.get("active_contrast") if isinstance(raw_signals.get("active_contrast"), dict) else {}
    c_type = str(cont_in.get("contrast_type") or "none").strip().lower()
    c_span = str(cont_in.get("contrast_span") or "").strip()
    if c_type not in CONTRAST_VALUES:
        c_type = "none"

    norm_exp = _norm(experiment_text or "")
    if c_type in ISOLATING_CONTRASTS:
        if not _span_grounded(c_span, norm_exp):
            guards.append("ungrounded_contrast_span_downgraded")
            c_type = "none"
            c_span = ""
    elif c_type == "schedule_dose_window":
        if c_span and not _span_grounded(c_span, norm_exp):
            c_span = ""
    else:
        c_span = ""

    level, level_idx, bucket = project_signals(p_sys, p_cond, p_fac, c_type, scheme=scheme)
    projections = {
        sc: project_signals(p_sys, p_cond, p_fac, c_type, scheme=sc)[0]
        for sc in ("4level", "5level_translation", "5level_fork")
    }

    return {
        "novelty_v51": level,
        "level_index": level_idx,
        "atomic_bucket": bucket,
        "projections": projections,
        "closest_precedent": {
            "pmid": raw_pmid or None,
            "prior_system_match": p_sys,
            "prior_condition_match": p_cond,
            "prior_factor_match": p_fac,
            "precedent_quote": p_quote,
        },
        "active_contrast": {
            "contrast_type": c_type,
            "contrast_span": c_span,
        },
        "guards_triggered": guards,
        "rationale_brief": str(raw_signals.get("rationale_brief") or "").strip(),
    }
