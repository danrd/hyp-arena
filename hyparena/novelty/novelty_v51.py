"""Method v5.1 candidate novelty (`N`): 3-signal structured decomposition with deterministic verbatim guards.

See `specs/novelty/novelty-v51-3signals-2026-12-07.yaml`.

Derives a compact 4-level ordinal novelty ladder directly from verifiable observables:
  0. `incremental`         - same system + same condition + exact/partial factor, no verified isolating contrast
  1. `analog_or_adjacent`  - same class in same condition, or exact/class in adjacent condition of same organ/domain
  2. `substantive_new`     - transfer from healthy/unrelated condition or preclinical model, OR verified active
                             isolating contrast (`factorial_interaction`, `sign_or_information_reversal`,
                             `mechanistic_dissociation`) on a known factor/system
  3. `novel_link`          - no prior interventional precedent in the target system, or preclinical-only precedent
                             combined with a verified active isolating contrast

Note: Does not modify frozen Method v5.0 defaults (`novelty_v34.py` / `profiles_v5.yaml`).
"""
from __future__ import annotations

from typing import Any, Optional

from hyparena.alternatives.alternatives_v3 import _span_grounded
from hyparena.alternatives.informativeness import _norm

LEVELS_V51: tuple[str, ...] = (
    "incremental",
    "analog_or_adjacent",
    "substantive_new",
    "novel_link",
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


def build_papers_packet(case: dict[str, Any], *, include_background: bool = False) -> list[dict[str, Any]]:
    """Collect deduplicated pre-T evidence papers across all links (`c1+`, `c2+`, `alternatives`) for novelty checks.

    Keeps full quotes and metadata so the novelty prompt sees clinical RCTs already retrieved on earlier links
    or alternatives (not only narrow `c2` records).
    """
    by_pmid: dict[str, dict[str, Any]] = {}

    def _add(slot: str, rec: dict[str, Any]) -> None:
        raw_id = str(rec.get("record_id") or "").strip()
        pmid = raw_id.removeprefix("PMID:").strip()
        if not pmid:
            return
        entry = by_pmid.get(pmid)
        quote = str(rec.get("quote") or "").strip()
        meta_bits = [
            str(rec.get(k) or "").strip()
            for k in ("actual_system", "actual_contrast", "actual_outcome")
            if str(rec.get(k) or "").strip()
        ]
        snippet = " | ".join([*meta_bits, quote]) if meta_bits and quote else (quote or " | ".join(meta_bits))
        if entry is None:
            by_pmid[pmid] = {
                "pmid": pmid,
                "slots": [slot],
                "design": str(rec.get("design") or "unknown").strip().lower(),
                "species": str(rec.get("species") or "unknown").strip().lower(),
                "system": str(rec.get("system") or "").strip().lower(),
                "intervention_match": str((rec.get("qualifiers_match") or {}).get("intervention_match") or "").strip().lower(),
                "snippets": [snippet] if snippet else [],
            }
        else:
            if slot not in entry["slots"]:
                entry["slots"].append(slot)
            if snippet and snippet not in entry["snippets"]:
                entry["snippets"].append(snippet)

    for v in case.get("verifications") or []:
        vid = str(v.get("id") or "")
        if not include_background and vid == "c0":
            continue
        for r in (v.get("evidence") or []) + (v.get("counterevidence") or []):
            if isinstance(r, dict):
                _add(vid, r)

    for aid, av in (case.get("alternatives") or {}).items():
        if not isinstance(av, dict):
            continue
        for r in (av.get("evidence") or []) + (av.get("counterevidence") or []):
            if isinstance(r, dict):
                _add(f"alt:{aid}", r)

    out = []
    for pmid, item in sorted(by_pmid.items()):
        out.append({
            "pmid": pmid,
            "slots": item["slots"],
            "design": item["design"],
            "species": item["species"],
            "system": item["system"],
            "intervention_match": item["intervention_match"],
            "text": " ; ".join(item["snippets"]),
        })
    return out


def verify_and_reduce_novelty_v51(
    raw_signals: dict[str, Any],
    *,
    experiment_text: str,
    papers: list[dict[str, Any]],
    target_system: str = "human_in_vivo",
) -> dict[str, Any]:
    """Deterministically verify verbatim grounding of LLM-extracted novelty signals and reduce to `LEVELS_V51`.

    Guards enforced in code:
      1. `closest_precedent.pmid` must exist in `papers`; if `precedent_quote` is provided it must match
         verbatim (or verbatim ellipsis segments >= 15 chars) in that paper's `text`.
      2. If `target_system == "human_in_vivo"` and the cited paper is preclinical (`design in {"cells", "animal"}`
         or `system in {"in_vitro", "ex_vivo"}`), `prior_system_match` is deterministically capped to
         `"other_species_or_in_vitro"` (eliminating human-cell-culture misclassification).
      3. `active_contrast.contrast_type` in `ISOLATING_CONTRASTS` requires a verbatim `contrast_span` in
         `experiment_text`; otherwise it is downgraded to `"none"`.
      4. `schedule_dose_window` never upgrades an `incremental` or `analog_or_adjacent` case.
    """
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
        # No cited PMID -> cannot claim a grounded prior precedent
        if p_sys != "none" or p_cond != "none" or p_fac != "none":
            guards.append("precedent_without_pmid_reset")
        p_sys, p_cond, p_fac, p_quote = "none", "none", "none", ""

    # Verify active contrast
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

    isolating_fork = c_type in ISOLATING_CONTRASTS

    # Deterministic 4-level reduction
    if p_sys == "same_system":
        if p_cond == "same_condition" and p_fac == "exact_or_partial":
            if isolating_fork:
                level, subtag = "substantive_new", c_type
            else:
                level, subtag = "incremental", "schedule_dose_window" if c_type == "schedule_dose_window" else "same_condition_refinement"
        elif (p_cond == "same_condition" and p_fac == "same_class") or (
            p_cond == "same_organ_adjacent" and p_fac in ("exact_or_partial", "same_class")
        ):
            if isolating_fork:
                level, subtag = "substantive_new", c_type
            else:
                level, subtag = "analog_or_adjacent", "same_class" if p_cond == "same_condition" else "adjacent_condition"
        elif p_cond == "none" and p_fac == "none":
            level, subtag = "novel_link", "no_prior_precedent"
        else:
            level, subtag = "substantive_new", "cross_condition_transfer"
    elif p_sys == "other_species_or_in_vitro":
        if isolating_fork:
            level, subtag = "novel_link", f"preclinical+{c_type}"
        else:
            level, subtag = "substantive_new", "preclinical_transfer"
    else:
        level, subtag = "novel_link", "no_prior_precedent"

    return {
        "novelty_v51": level,
        "level_index": LEVELS_V51.index(level),
        "subtag": subtag,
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
