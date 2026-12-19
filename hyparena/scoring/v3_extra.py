"""Additional indicators of a v3 result, computed by code from the card and the saved records (no model calls), for the lower
tiers of the ASPID profiles over the v3 axes (hyparena/scoring/aspid_v3.py; method-v3.md section 13).

Candidates (user, 2026-11-05: compute all of them on the calibration for a rough look, use four first):
- best_design_outcome: the best design among the usable records for the outcome link (ordinal, as the v2 effect ladder);
- independent_outcome: independent sources for the outcome link (count);
- against_share: A / (F + A) over the chain (the share of the weight against; lower is better);
- feasibility: section 9.4, the mean of the applicable scores in [0, 1], with a reserved slot for intervention readiness;
- weakest_level: the level of the weakest link (ordinal);
- human_outcome: any usable record about humans for the outcome link;
- best_effect_outcome: the largest effect class among the outcome link's records for (ordinal; unclear in the middle);
- unverified_links: links without any usable record (count; lower is better);
- momentum: share of the supporting records published in the five years up to T.
"""
from __future__ import annotations

import math
import re
from typing import Optional

from hyparena.scoring import rules_v3 as r3
from hyparena.card.models import ClaimVerification, DecisiveExperiment, HypothesisCard

DESIGN_LADDER = ("none", "cells", "animal", "observational", "review", "non_randomised", "meta_analysis", "rct")
EFFECT_LADDER = ("none", "small", "unclear", "medium", "large")
FIRST_FOUR = ("best_design_outcome", "independent_outcome", "against_share", "feasibility")

SYSTEM_COST = {"data_analysis": 1.0, "cells": 1.0, "yeast": 0.9, "worm": 0.85, "fly": 0.85, "mouse": 0.5, "rat": 0.5, "human": 0.0}
EX_VIVO_HUMAN_SYSTEM_COST = 0.5
DURATION_COST = {"weeks": 1.0, "months": 2 / 3, "years": 1 / 3, "decades": 0.0}
MODALITY_COST = {
    "non_invasive": 1.0,
    "oral_or_device": 0.75,
    "invasive_procedure": 0.5,
    "gene_or_cell": 0.25,
}
_INVASIVE_DEVICE_TOKENS = (
    "patch", "clamp", "implant", "electrode", "intracranial", "intravitreal",
    "catheter", "stereotax", "optogenetic", "opsin", "deep brain", "microinjection",
    "biopsy", "surgery", "surgical", "cannula", "infusion pump",
)


def intervention_modality(card: HypothesisCard) -> tuple[Optional[float], str]:
    """Uniform 4-tier operational burden & baseline safety scale (`1.0 / 0.75 / 0.5 / 0.25`, Method v4.4)
    derived deterministically from `card.pico.intervention` (`type` + `route`).
    Uses the heaviest/riskiest resolved component for combinations; returns `(None, 'unspecified')` when unknown.
    Zero is reserved for `readiness == 0.0` / hard safety caps rather than valid high-complexity modalities.
    """
    interventions = card.pico.intervention or []
    if not interventions:
        return None, "unspecified"
    resolved: list[tuple[float, str]] = []
    for iv in interventions:
        itype = str(getattr(iv, "type", "") or "").strip().lower()
        route = str(getattr(iv, "route", "") or "").strip().lower()
        label = str(getattr(iv, "label", "") or "").strip().lower()
        if itype in ("", "unspecified", "other") or label in ("", "unknown"):
            continue
        if itype in ("gene", "cell"):
            cls = "gene_or_cell"
        elif itype == "procedure":
            cls = "invasive_procedure"
        elif itype == "device":
            cls = "invasive_procedure" if any(t in label for t in _INVASIVE_DEVICE_TOKENS) else "oral_or_device"
        elif itype == "compound":
            if route == "topical":
                cls = "non_invasive"
            elif route == "injection":
                cls = "invasive_procedure"
            else:
                cls = "oral_or_device"
        elif itype in ("behavioural", "exercise", "diet", "exposure"):
            cls = "non_invasive"
        else:
            continue
        resolved.append((MODALITY_COST[cls], cls))
    if not resolved:
        return None, "unspecified"
    score, cls = min(resolved, key=lambda x: x[0])
    return score, cls


def _n_score(n: Optional[int]) -> Optional[float]:
    if n is None:
        return None
    return 1.0 if n < 50 else 2 / 3 if n < 200 else 1 / 3 if n < 1000 else 0.0


EX_VIVO_TOKENS = (
    "explant",
    "ex vivo",
    "discarded",
    "surgical donor",
    "organ donor",
    "donor-heart",
    "donor heart",
    "explanted heart",
    "explanted diseased heart",
    "perfused human",
    "atrial preparation",
    "trabecular core",
    "perifus",
    "intact islet",
    "pseudoislet",
    "bronchial brushing",
    "air-liquid",
    "air–liquid",
    "ussing",
    "vastus lateralis sample",
    "low-passage",
    "myoblast",
    "stromal cell",
    "osteoblast",
    "neurosurgical",
    "cortical tissue",
    "capillary-arteriole",
    "capillary–arteriole",
    "eye-bank",
    "eye bank",
    "postmortem",
    "organoid",
    "biopsy culture",
    "acutely isolated",
    "sinoatrial myocyte",
)


_STRUCTURAL_EX_VIVO_TOKENS = tuple(tok for tok in EX_VIVO_TOKENS if tok != "ex vivo")


def is_human_ex_vivo(card: HypothesisCard, implementation: Optional[dict] = None) -> bool:
    """True when `system == 'human'` refers to ex vivo donor organs, explants, or primary tissue/cell preparations
    rather than an in vivo clinical intervention in living participants.

    A secondary biomarker phrase such as "blood samples are analysed ex vivo" inside a `direct` living-human
    clinical RCT (`design in {'rct', 'cluster_rct'}`, `tested_scope == 'direct'`) does NOT convert the clinical
    trial into an ex vivo model unless the primary outcome itself or a structural tissue/explant/organ preparation
    token indicates an ex vivo experiment.
    """
    e = card.decisive_experiment
    if str(e.system or "").lower() != "human":
        return False
    outcome_hay = " ".join([e.primary_outcome or "", " ".join(e.primary_outcomes or [])]).lower()
    span_low = (e.span or "").lower()
    hay = f"{span_low} {outcome_hay}"

    if any(tok in hay for tok in _STRUCTURAL_EX_VIVO_TOKENS):
        return True
    if "ex vivo" in outcome_hay:
        return True
    if "ex vivo" in span_low:
        is_direct_clinical_rct = (
            str(e.design or "").lower() in ("rct", "cluster_rct")
            and str(getattr(e, "tested_scope", None) or "").lower() == "direct"
        )
        if not is_direct_clinical_rct:
            return True
    if isinstance(implementation, dict):
        comp_text = " ".join(
            str(cc.get("target_system") or "")
            for cc in (implementation.get("component_checks") or [])
            if isinstance(cc, dict)
        ).lower()
        if any(tok in comp_text for tok in EX_VIVO_TOKENS):
            return True
    return False


def endpoint_for_experiment(
    endpoint: Optional[str],
    system: Optional[str],
    card: Optional[HypothesisCard] = None,
    implementation: Optional[dict] = None,
) -> Optional[str]:
    """Clinical endpoint levels apply only to in vivo studies in living humans (v3.13 / v4.0)."""
    from hyparena.scoring.aspid_v3 import endpoint_level

    endpoint = endpoint_level(endpoint)
    if endpoint in ("patient_reported", "function", "clinical_event"):
        if system and system != "human":
            return "biomarker"
        if card is not None and is_human_ex_vivo(card, implementation):
            return "biomarker"
    return endpoint


def _chembl_component(label: str, compounds_mod) -> tuple[Optional[float], Optional[str], str]:
    """(phase_score, entity_id, reason) from ChEMBL/PubChem alone."""
    try:
        match = compounds_mod.lookup(label, raise_on_error=True)
    except compounds_mod.LookupError_:
        return None, None, "lookup_failed"
    if match is None:
        return None, None, "unresolved"
    given = compounds_mod.key(compounds_mod.resolve_alias(label))
    if given not in {compounds_mod.key(name) for name in [match.name, *match.synonyms]}:
        return None, None, "identity_unverified"
    if not match.chembl or match.max_phase is None:
        return None, None, "phase_unknown"
    ph = match.max_phase
    score = 1.0 if ph >= 4 else 0.5 if ph >= 1 else 0.0
    return score, match.chembl, ("approved" if ph >= 4 else "clinical" if ph >= 1 else "preclinical")


def readiness_assessment(card: HypothesisCard, as_of: str = "",
                         implementation: Optional[dict] = None) -> tuple[Optional[float], str]:
    """Use documented regulatory status. Intervention type alone earns no readiness.
    When `as_of` is given and ChEMBL has no verified phase for a compound, fall back to
    ClinicalTrials.gov trials submitted on or before `as_of` (v3.13).
    For non-compound interventions, when a code-verified Channel B `implementation` assessment
    (`verified_status` in demonstrated/conditional/missing) is supplied, map it to 1.0 / 0.5 / 0.0 (v3.13)."""
    from hyparena.reading import implementation as impl_mod
    from hyparena.tools import clinicaltrials, compounds

    interventions = card.pico.intervention
    if not interventions or any(i.type == "unspecified" or i.label.strip().casefold() in {"", "unknown"}
                                for i in interventions):
        return None, "unspecified"
    drugs = [i for i in interventions if i.type == "compound"]
    if any(i.type == "other" for i in interventions):
        return None, "unclassified"
    if len(drugs) != len(interventions):
        if isinstance(implementation, dict):
            if "min_readiness_score" in implementation and "overall_evidence_status" in implementation:
                ov = str(implementation.get("overall_evidence_status") or "insufficient")
                sc = float(implementation.get("min_readiness_score") or 0.0)
                return max(0.0, min(1.0, sc)), f"v4_{ov}"
            st = str(implementation.get("verified_status") or "").strip().lower()
            if st in ("demonstrated", "conditional") and not impl_mod.has_checked_quote(implementation):
                st = "missing"
            if st in impl_mod.STATUS_SCORE:
                return impl_mod.STATUS_SCORE[st], impl_mod.STATUS_REASON[st]
        return None, "implementation_unverified"
    components = [compounds.split(drug.label) for drug in drugs]
    if not all(components):
        return None, "unresolved"
    labels = list(dict.fromkeys(part for parts in components for part in parts))

    scores: list[float] = []
    entity_ids: set[str] = set()
    used_ct = False
    for label in labels:
        score, ent_id, reason = _chembl_component(label, compounds)
        if score is not None and ent_id is not None:
            scores.append(score)
            entity_ids.add(ent_id)
            continue
        if as_of:
            ct = clinicaltrials.compound_phase(label, as_of)
            if ct and ct.get("matched"):
                ph = ct.get("max_phase")
                ct_score = (1.0 if ph >= 4 else 0.5 if ph >= 1 else 0.0) if ph is not None else 0.5
                scores.append(ct_score)
                entity_ids.add(f"CT:{clinicaltrials._norm_key(label)}")
                used_ct = True
                continue
        if isinstance(implementation, dict) and "min_readiness_score" in implementation and implementation.get("component_checks"):
            comp_min = max(0.0, min(1.0, float(implementation["min_readiness_score"] or 0.0)))
            return comp_min, f"v4_{implementation.get('overall_evidence_status') or 'literature_components'}"
        return None, reason

    min_score = min(scores)
    if isinstance(implementation, dict) and "min_readiness_score" in implementation and implementation.get("component_checks"):
        comp_min = max(0.0, min(1.0, float(implementation["min_readiness_score"] or 0.0)))
        if comp_min < min_score:
            return comp_min, f"v4_{implementation.get('overall_evidence_status') or 'component_capped'}"
    if min_score >= 1.0 and len(entity_ids) > 1:
        return 0.5, ("ct_combination_unverified" if used_ct else "combination_unverified")
    prefix = "ct_" if used_ct else ""
    if min_score >= 1.0:
        return 1.0, f"{prefix}approved"
    if min_score >= 0.5:
        return 0.5, f"{prefix}clinical"
    return 0.0, f"{prefix}preclinical"


def readiness(card: HypothesisCard, as_of: str = "", implementation: Optional[dict] = None) -> Optional[float]:
    if not as_of and implementation is None:
        return readiness_assessment(card)[0]
    try:
        return readiness_assessment(card, as_of, implementation)[0]
    except TypeError:
        try:
            return readiness_assessment(card, as_of)[0]
        except TypeError:
            return readiness_assessment(card)[0]


def _call_readiness(card: HypothesisCard, as_of: str = "", implementation: Optional[dict] = None) -> Optional[float]:
    if not as_of and implementation is None:
        return readiness(card)
    try:
        return readiness(card, as_of, implementation)
    except TypeError:
        try:
            return readiness(card, as_of)
        except TypeError:
            return readiness(card)


_HUMAN_POPULATION_TOKENS = ("older adult", "older people", "older women", "older men", "adults aged", "patients", "human")


def claim_is_human(card: HypothesisCard, source_text: str = "", *, field_local: bool = False) -> bool:
    """True when the card's claimed target population, outcome claim, or opening thesis in `source_text` is human."""
    pop = card.pico.population
    tax = (pop.taxon or "").lower()
    fields = (pop.label or "", pop.condition or "", card.claim_plain or "")
    labels = tuple(value.lower() for value in fields) if field_local else (" ".join(fields).lower(),)
    if "9606" in tax or "homo sapiens" in tax:
        return True
    if any(w in label for label in labels for w in _HUMAN_POPULATION_TOKENS):
        return True
    head = (source_text or "")[:400].lower()
    if any(w in head for w in ("older adult", "older people", "older women", "older men", "adults aged", "in patients with")):
        return True
    return any(r3.human_claim(c) for c in card.claims if c.role == "outcome" or c.link == "outcome")


SAFETY_MONITOR_TOKENS = ("titrat", "run-in", "tolerab", "monitor", "ecg", "safety")


def collect_safety_flags(card: HypothesisCard, implementation: Optional[dict] = None) -> set[str]:
    flags = set(getattr(card.decisive_experiment, "safety_flags", None) or [])
    if isinstance(implementation, dict):
        flags |= {str(x) for x in (implementation.get("safety_flags") or []) if str(x).strip()}
    return flags


def safety_readiness_cap(
    card: HypothesisCard,
    readiness_score: Optional[float],
    readiness_reason: str,
    implementation: Optional[dict] = None,
    experiment_text: str = "",
) -> tuple[Optional[float], str]:
    """In vivo living-human safety caps on readiness (`Method v4.1`)."""
    e = card.decisive_experiment
    if str(e.system or "").lower() != "human" or is_human_ex_vivo(card, implementation):
        return readiness_score, readiness_reason
    s_flags = collect_safety_flags(card, implementation)
    if "unjustified_risk_in_healthy_older" in s_flags:
        return 0.0, "safety_unjustified_risk"
    if "on_target_pleiotropy" in s_flags:
        span_l = (experiment_text or e.span or "").lower()
        if not any(tok in span_l for tok in SAFETY_MONITOR_TOKENS):
            return 0.0, "safety_unmonitored_pleiotropy"
        cur = readiness_score if readiness_score is not None else 0.0
        if cur > 0.5:
            return 0.5, "safety_pleiotropy_capped"
    return readiness_score, readiness_reason


def sample_size_score(experiment: DecisiveExperiment) -> Optional[float]:
    """Reserve the sample-size component for a stated empirical system."""
    n = experiment.n_planned
    if experiment.system in SYSTEM_COST and experiment.system != "data_analysis" and (n is None or n <= 0):
        return 0.0
    return _n_score(n)


PRECLINICAL_SCALE_FEE = 0.5
READINESS_FLOOR_MULT = 0.5


_HUMAN_CELLULAR_CLAIM_TOKENS = (
    "fibroblast", "keratinocyte", "myoblast", "chondrocyte", "osteocyte",
    "osteoblast", "macrophage", "monocyte", "lymphocyte", "t cell", "b cell",
    "pbmc", "ipsc", "organoid", "cultured human", "primary human",
    "low-passage", "dermal cell", "endothelial cell", "smooth muscle cell",
    "epithelial cell", "in vitro",
)
_ORGANISMAL_CLINICAL_CLAIM_TOKENS = (
    "patients", "in older adults", "of older adults", "older women", "older men",
    "adults aged", "clinical trial", "hospitalization", "mortality", "survival",
    "frailty", "dementia", "alzheimer", "walking speed", "grip strength",
)


def is_human_cellular_claim(card: HypothesisCard, source_text: str = "", *, field_local: bool = False) -> bool:
    """True when a hypothesis's claim itself targets isolated/cultured human cells directly
    (`system == 'cells'` and `tested_scope == 'direct'`) rather than making a living-human
    clinical/organismal claim tested via a cellular proxy (`Method v4.4`).
    """
    e = card.decisive_experiment
    if str(e.system or "").lower() != "cells":
        return False
    if getattr(e, "tested_scope", None) != "direct":
        return False
    if not claim_is_human(card, source_text, field_local=field_local):
        return False
    plain = (card.claim_plain or "").lower()
    head = (source_text or "")[:400].lower()
    if any(tok in plain for tok in _ORGANISMAL_CLINICAL_CLAIM_TOKENS):
        return False
    if any(tok in head for tok in ("in older adults", "in patients with", "older women", "older men")):
        return False
    pop = card.pico.population
    fields = (plain, pop.label or "", pop.condition or "")
    labels = tuple(value.lower() for value in fields) if field_local else (" ".join(fields).lower(),)
    return any(tok in label for label in labels for tok in _HUMAN_CELLULAR_CLAIM_TOKENS)


def claim_is_human_organismal(card: HypothesisCard, source_text: str = "") -> bool:
    """True when the card claims a living-human / intact-tissue human target (excluding direct
    in vitro human primary cell claims where `system == 'cells'` and `tested_scope == 'direct'`).
    """
    return claim_is_human(card, source_text) and not is_human_cellular_claim(card, source_text)


def _is_human_prerequisite(card: HypothesisCard, implementation: Optional[dict] = None, source_text: str = "") -> bool:
    """True when the card claims an intact-human population while the proposed experiment only tests a
    prerequisite (non-human species, ex vivo human tissue, or explicit `tested_scope == 'prerequisite'`).
    """
    if not claim_is_human_organismal(card, source_text):
        return False
    e = card.decisive_experiment
    sys_name = str(e.system or "unknown").lower()
    if sys_name not in ("human", "unknown"):
        return True
    if is_human_ex_vivo(card, implementation):
        return True
    return getattr(e, "tested_scope", None) == "prerequisite"


def feasibility(
    card: HypothesisCard,
    as_of: str = "",
    implementation: Optional[dict] = None,
    *,
    claim_aligned: bool = False,
    experiment_text: str = "",
) -> float:
    e = card.decisive_experiment
    is_hum = claim_is_human_organismal(card, experiment_text) if claim_aligned else False
    is_prereq = _is_human_prerequisite(card, implementation, experiment_text) if claim_aligned else False
    sys_score = 0.0 if (claim_aligned and is_hum and e.system in SYSTEM_COST) else SYSTEM_COST.get(e.system)
    dur_raw = DURATION_COST.get(e.duration_class)
    n_raw = sample_size_score(e)
    dur_score = (dur_raw * PRECLINICAL_SCALE_FEE) if (is_prereq and dur_raw is not None) else dur_raw
    n_score = (n_raw * PRECLINICAL_SCALE_FEE) if (is_prereq and n_raw is not None) else n_raw
    parts = [sys_score, dur_score, n_score]
    known = [p for p in parts if p is not None]
    r_score = _call_readiness(card, as_of, implementation)
    if claim_aligned:
        r_score, _ = safety_readiness_cap(card, r_score, "", implementation, experiment_text)
    r_val = r_score or 0.0
    base = (sum(known) + r_val) / (len(known) + 1)
    if claim_aligned and (r_score is not None or isinstance(implementation, dict)):
        base *= READINESS_FLOOR_MULT + (1.0 - READINESS_FLOOR_MULT) * r_val
    return round(base, 3)


def feasibility_breakdown(
    card: HypothesisCard,
    as_of: str = "",
    implementation: Optional[dict] = None,
    *,
    claim_aligned: bool = False,
    experiment_text: str = "",
) -> dict:
    """Component-level breakdown of feasibility(card) for display in the evaluation tab."""
    e = card.decisive_experiment
    is_hum = claim_is_human_organismal(card, experiment_text)
    is_prereq = _is_human_prerequisite(card, implementation, experiment_text) if claim_aligned else False
    human_claim_override = bool(claim_aligned and is_hum and e.system in SYSTEM_COST and e.system != "human")
    sys_score = 0.0 if (claim_aligned and is_hum and e.system in SYSTEM_COST) else SYSTEM_COST.get(e.system)
    dur_raw = DURATION_COST.get(e.duration_class)
    n_raw = sample_size_score(e)
    dur_score = (dur_raw * PRECLINICAL_SCALE_FEE) if (is_prereq and dur_raw is not None) else dur_raw
    n_score = (n_raw * PRECLINICAL_SCALE_FEE) if (is_prereq and n_raw is not None) else n_raw
    n_missing_reserved = (
        e.system in SYSTEM_COST and e.system != "data_analysis"
        and (e.n_planned is None or e.n_planned <= 0)
    )
    try:
        if as_of or implementation is not None:
            readiness_score, readiness_reason = readiness_assessment(card, as_of, implementation)
        else:
            readiness_score, readiness_reason = readiness_assessment(card)
    except TypeError:
        readiness_score, readiness_reason = readiness_assessment(card)
    if claim_aligned:
        readiness_score, readiness_reason = safety_readiness_cap(
            card, readiness_score, readiness_reason, implementation, experiment_text
        )
    known = [p for p in (sys_score, dur_score, n_score) if p is not None]
    denom = len(known) + 1
    r_val = readiness_score or 0.0
    base = (sum(known) + r_val) / denom
    r_mult = 1.0
    if claim_aligned and (readiness_score is not None or isinstance(implementation, dict)):
        r_mult = round(READINESS_FLOOR_MULT + (1.0 - READINESS_FLOOR_MULT) * r_val, 3)
        base *= r_mult
    total = round(base, 3)
    readiness_part = {
        "key": "readiness",
        "value": readiness_reason,
        "score": round(readiness_score, 3) if readiness_score is not None else 0.0,
        "known": readiness_score is not None,
        "in_denominator": True,
        "reason": readiness_reason,
    }
    if claim_aligned and r_mult < 1.0:
        readiness_part["uncertainty_multiplier"] = r_mult
    if isinstance(implementation, dict) and readiness_reason.startswith("impl_"):
        if readiness_reason in ("impl_demonstrated", "impl_conditional"):
            readiness_part["evidence_pmid"] = implementation["evidence_pmid"]
        if implementation.get("issue"):
            readiness_part["issue"] = implementation["issue"]
        if implementation.get("gap"):
            readiness_part["gap"] = implementation["gap"]
    elif isinstance(implementation, dict) and readiness_reason.startswith("v4_"):
        readiness_part["resource_tier"] = implementation.get("resource_tier") or resource_tier(card)
        readiness_part["overall_evidence_status"] = implementation.get("overall_evidence_status")
        comps = implementation.get("component_checks") or []
        if comps:
            readiness_part["component_checks"] = comps
            pmids = [str(c.get("evidence_pmid") or "") for c in comps if isinstance(c, dict) and c.get("evidence_pmid")]
            if pmids:
                readiness_part["evidence_pmid"] = ", ".join(dict.fromkeys(pmids))
        if implementation.get("issue"):
            readiness_part["issue"] = implementation["issue"]
    sys_part = {
        "key": "system",
        "value": e.system,
        "score": round(sys_score, 3) if sys_score is not None else None,
        "in_denominator": sys_score is not None,
    }
    if human_claim_override:
        sys_part["reason"] = "human_claim_aligned"
    dur_part = {
        "key": "duration",
        "value": e.duration_class,
        "score": round(dur_score, 3) if dur_score is not None else None,
        "in_denominator": dur_score is not None,
    }
    if is_prereq and dur_raw is not None:
        dur_part["reason"] = "prerequisite_scale_fee"
    parts = [
        sys_part,
        dur_part,
        {
            "key": "sample_size",
            "value": e.n_planned,
            "score": round(n_score, 3) if n_score is not None else None,
            "in_denominator": n_score is not None,
            "reason": (
                "missing_reserved"
                if n_missing_reserved
                else ("not_applicable" if n_score is None else ("prerequisite_scale_fee" if is_prereq else "stated"))
            ),
        },
        readiness_part,
    ]
    return {"score": total, "denominator": denom, "readiness_multiplier": r_mult, "parts": parts}


def extras(card: HypothesisCard, ver_claims: list[ClaimVerification], v3: dict, as_of: str = "",
           variant: str = "v3", implementation: Optional[dict] = None,
           *, claim_aligned: bool = False, experiment_text: str = "") -> dict:
    """All candidate indicators of one hypothesis; `v3` is its V3Result.as_dict()."""
    by_id = {cv.id: cv for cv in ver_claims}
    links = r3.chain(card)
    outs, primary = r3.outcome_group(card, links)
    out_claims = [primary] if primary is not None else outs
    out_recs = [(r, c) for c in out_claims for r in (by_id.get(c.id).evidence if by_id.get(c.id) else [])
                if r3.record_weight(r, c, False, variant) > 0]
    designs = [r3.record_design(r) for r, _ in out_recs]
    best_design = max(designs, key=lambda d: DESIGN_LADDER.index(d) if d in DESIGN_LADDER else 0, default="none")
    if best_design not in DESIGN_LADDER:
        best_design = "none"
    effects = [r.effect_class for r, _ in out_recs if r.effect_class in EFFECT_LADDER]
    F = sum(v3["weights"].get(c.id, [0, 0])[0] for c in links)
    A = sum(v3["weights"].get(c.id, [0, 0])[1] for c in links)
    lw = lambda lv_: r3._lw(lv_, variant)
    levels = [v3["links"].get(c.id, "unverified") for c in links]
    support = [r for c in links for r in (by_id.get(c.id).evidence if by_id.get(c.id) else [])
               if r3.record_weight(r, c, False, variant) > 0]
    years = [int(r.retrieved_at[:4]) for r in support if (r.retrieved_at or "")[:4].isdigit()]
    t_year = int(as_of[:4]) if as_of[:4].isdigit() else None
    return {
        "best_design_outcome": best_design,
        "independent_outcome": r3._independent([r for r, _ in out_recs]),
        "against_share": round(A / (F + A), 3) if F + A > 0 else 0.0,
        "feasibility": feasibility(card, as_of, implementation, claim_aligned=claim_aligned, experiment_text=experiment_text),
        "weakest_level": min(levels, key=lw) if levels else "unverified",
        "human_outcome": any(r3.species_key(r.species) == "human" or r3.human_claim(c) and r3.context_level(r) == "exact"
                             for r, c in out_recs),
        "best_effect_outcome": max(effects, key=EFFECT_LADDER.index, default="none"),
        "unverified_links": sum(1 for x in levels if x == "unverified"),
        "momentum": round(sum(1 for y in years if t_year and y >= t_year - 4) / len(years), 3) if years and t_year else None,
    }


def resource_tier(card: HypothesisCard, implementation: Optional[dict] = None) -> Optional[str]:
    """Separate resource class (Tier 1..4) from within-tier execution readiness
    (evaluation-calibration-2026-11-25.md section 3).
    """
    if isinstance(implementation, dict):
        saved_tier = implementation.get("resource_tier")
        if saved_tier in ("1_in_vitro", "2_animal", "3_human_ex_vivo_or_pilot", "4_clinical_in_vivo"):
            return saved_tier
    e = card.decisive_experiment
    sys_name = str(e.system or "unknown").lower()
    if sys_name in ("cells", "yeast", "data_analysis"):
        return "1_in_vitro"
    if sys_name in ("mouse", "rat", "worm", "fly"):
        return "2_animal"
    if sys_name == "human":
        if e.design == "pilot" or is_human_ex_vivo(card, implementation):
            return "3_human_ex_vivo_or_pilot"
        return "4_clinical_in_vivo"
    return None


def feasibility_diagnostic(
    card: HypothesisCard,
    as_of: str = "",
    implementation: Optional[dict] = None,
    *,
    offline_readiness: Optional[tuple[Optional[float], str]] = None,
) -> dict:
    """Diagnostic split of feasibility into `resource_tier` (cost class) and `execution_readiness`
    (within-class readiness, duration, precision/unit adequacy cues, and safety/external-validity flags).
    Does not alter feasibility() or feasibility_breakdown().
    """
    e = card.decisive_experiment
    tier = resource_tier(card, implementation)
    if offline_readiness is not None:
        r_score, r_reason = offline_readiness
    else:
        r_score, r_reason = readiness_assessment(card, as_of, implementation)
    dur_score = DURATION_COST.get(e.duration_class)
    n_score = sample_size_score(e)
    return {
        "resource_tier": tier,
        "execution_readiness": {
            "readiness_score": round(r_score, 3) if r_score is not None else None,
            "readiness_reason": r_reason,
            "duration_class": e.duration_class,
            "duration_score": round(dur_score, 3) if dur_score is not None else None,
            "n_planned": e.n_planned,
            "n_per_contrast": getattr(e, "n_per_contrast", None),
            "n_score": round(n_score, 3) if n_score is not None else None,
            "experimental_unit": getattr(e, "experimental_unit", ""),
            "precision_basis_present": bool((getattr(e, "precision_basis", "") or "").strip()),
            "tested_scope": getattr(e, "tested_scope", None),
            "endpoint_best_class": getattr(e, "endpoint_best_class", None),
        },
        "external_validity_flags": list(getattr(e, "external_validity_flags", None) or []),
        "safety_flags": list(getattr(e, "safety_flags", None) or []),
    }


ARM_BURDEN_MULT = {2: 1.0, 3: 0.90, 4: 0.82}
_PAIRED_TOKENS = (
    "crossover", "cross-over", "within-subject", "within-patient", "within-participant",
    "paired", "split-body", "split-mouth", "contralateral",
)
_PSEUDOREPL_TOKENS = (
    "cells per", "slices per", "sections per", "fields per", "replicates per",
    "technical replicates", "measurements per",
)
_PROTOCOL_MDE_RE = re.compile(
    r"(?:powered\s+(?:for|to\s+detect)|(?:80|85|90)\s*%\s*power|\bmcid\b|minimal\s+clinically\s+important|"
    r"detect\s+(?:a|an)\s+[^.;]{1,50}?(?:difference|change|effect|reduction|increase|improvement))",
    re.I,
)


def _parse_experiment_arms(e: DecisiveExperiment, text: str) -> int:
    """Count distinct experimental arms from structured fields or protocol text."""
    explicit = [str(a).strip() for a in (e.arms or []) if str(a).strip()]
    if len(explicit) >= 2:
        return len(explicit)
    reg_arms = (e.registry or {}).get("arms") if isinstance(e.registry, dict) else None
    if isinstance(reg_arms, list) and len(reg_arms) >= 2:
        return len(reg_arms)
    low = (text or e.span or "").lower()
    if re.search(r"\b2\s*[x×]\s*2\b|\bfactorial\b|\b(?:four|4)[- ]arms?\b", low):
        return 4
    if re.search(r"\b(?:three|3)[- ]arms?\b", low):
        return 3
    if re.search(r"\b(?:two|2)[- ]arms?\b", low):
        return 2
    if e.design == "single_arm" or re.search(r"\bsingle[- ]arm\b", low):
        return 1
    if e.control in ("placebo", "active", "usual_care"):
        return 2
    return max(1, len(explicit))


def _parse_independent_n(
    e: DecisiveExperiment,
    text: str,
    arm_count: int,
    is_paired: bool,
) -> tuple[Optional[int], str]:
    """Return `(n_per_contrast_unit, source)` without inflating by total multi-arm N."""
    npc = str(getattr(e, "n_per_contrast", None) or "").strip()
    if npc:
        m = re.search(r"\b(\d+)\b", npc)
        if m:
            val = int(m.group(1))
            if val > 0:
                if "total" in npc.lower() and not is_paired and arm_count >= 2:
                    return max(1, val // arm_count), "n_per_contrast_total_divided"
                return val, "n_per_contrast"
    low = (text or e.span or "").lower()
    m_arm = re.search(r"\b(\d+)\s*(?:participants?|patients?|subjects?|adults?|mice|animals?|donors?)?\s*(?:per|/)\s*(?:arm|group)\b", low)
    if m_arm:
        val = int(m_arm.group(1))
        if val > 0:
            return val, "text_per_arm"
    if e.n_planned is not None and e.n_planned > 0:
        if is_paired or arm_count <= 1:
            return int(e.n_planned), "n_planned_paired_or_single"
        return max(1, int(e.n_planned) // arm_count), "n_planned_per_arm"
    return None, "missing"


def precision_diagnostic(card: HypothesisCard, *, experiment_text: str = "") -> dict:
    """4-tier precision & MDE diagnostic for the proposed decisive experiment:
    1. `protocol_target`: author states target effect / precision basis for the contrast.
    2. `mcid_catalog`: outcome matches a published clinical MCID in `effect_class._MCIDS`
       (with explicit individual-vs-group caveat).
    3. `resolvable_d_only`: independent unit count & pairing allow scale-free `d_min` diagnostic
       (`1.96 * sqrt(2/n)` parallel vs `1.96 / sqrt(n)` paired), without clinical MDE.
    4. `unknown`: missing independent N / variance / target — null inference unsupported.
    """
    e = card.decisive_experiment
    exp_txt = experiment_text or e.span or ""
    reg_model = str((e.registry or {}).get("model") or "").lower() if isinstance(e.registry, dict) else ""
    is_paired = ("crossover" in reg_model) or any(tok in exp_txt.lower() for tok in _PAIRED_TOKENS)
    return _precision_for_pairing(card, exp_txt, is_paired)


def _precision_for_pairing(card: HypothesisCard, exp_txt: str, is_paired: bool) -> dict:
    """Shared calculation after the source of the pairing decision has been selected."""
    from hyparena.reading import effect_class as ec

    if type(is_paired) is not bool:
        raise TypeError("explicit pairing required")
    e = card.decisive_experiment
    arm_count = _parse_experiment_arms(e, exp_txt)
    n_unit, n_source = _parse_independent_n(e, exp_txt, arm_count, is_paired)

    d_min_95ci: Optional[float] = None
    d_min_80power: Optional[float] = None
    precision_class = "unknown"
    if n_unit is not None and n_unit >= 2:
        se = (1.0 / math.sqrt(n_unit)) if is_paired else math.sqrt(2.0 / n_unit)
        d_min_95ci = round(1.96 * se, 3)
        d_min_80power = round(2.80 * se, 3)
        if d_min_80power <= 0.35:
            precision_class = "high"
        elif d_min_80power <= 0.65:
            precision_class = "moderate"
        elif d_min_80power <= 1.0:
            precision_class = "coarse"
        else:
            precision_class = "underpowered_for_typical"

    outcome_hay = " ".join([
        e.primary_outcome or "",
        " ".join(e.primary_outcomes or []),
        card.pico.outcome.metric or "",
    ])
    mcid_match: Optional[dict] = None
    for name, rx, _num_rx, mcid in ec._MCIDS:
        if re.search(rx, outcome_hay, re.I):
            mcid_match = {
                "measure": name,
                "mcid": mcid,
                "unit": ec._MCID_UNITS[name],
                "individual_vs_group_caveat": True,
            }
            break

    proto_basis = (getattr(e, "precision_basis", "") or "").strip()
    proto_status = getattr(e, "precision_status", None)
    has_protocol_target = bool(
        proto_basis
        or proto_status == "stated_for_contrast"
        or _PROTOCOL_MDE_RE.search(exp_txt)
    )

    sys_name = str(e.system or "unknown").lower()
    is_ex_vivo = is_human_ex_vivo(card, None)
    is_human_clinical = (sys_name == "human") and (not is_ex_vivo)
    # Human clinical trials must resolve at least moderate effects (d_min_80power <= 0.65);
    # preclinical / ex-vivo models typically target larger effects (d_min_80power <= 1.0).
    adequate_classes = ("high", "moderate") if is_human_clinical else ("high", "moderate", "coarse")
    precision_adequate = precision_class in adequate_classes
    typical_effect_underpowered = bool(
        n_unit is not None and n_unit >= 2 and not precision_adequate
    )

    if has_protocol_target:
        tier = "protocol_target"
        mde_source = "protocol"
        clinical_mde_known = True
        null_inference_supported = bool(
            n_unit is not None and n_unit >= 2 and precision_adequate
        )
        null_inference_reason = (
            "protocol_target_powered"
            if null_inference_supported
            else (
                "protocol_target_missing_n"
                if (n_unit is None or n_unit < 2)
                else f"protocol_target_underpowered:{precision_class}"
            )
        )
    elif mcid_match is not None:
        tier = "mcid_catalog"
        mde_source = "mcid_catalog"
        clinical_mde_known = True
        # Guard: underpowered N on an MCID-catalog endpoint cannot support null inference
        null_inference_supported = bool(
            n_unit is not None and n_unit >= 2 and precision_adequate
        )
        null_inference_reason = (
            "mcid_catalog_powered"
            if null_inference_supported
            else (
                "mcid_catalog_missing_n"
                if (n_unit is None or n_unit < 2)
                else f"mcid_catalog_underpowered:{precision_class}"
            )
        )
    elif n_unit is not None and n_unit >= 2:
        tier = "resolvable_d_only"
        mde_source = "standardized_d_only"
        clinical_mde_known = False
        null_inference_supported = False
        null_inference_reason = "no_protocol_target_or_mcid"
    else:
        tier = "unknown"
        mde_source = "unknown"
        clinical_mde_known = False
        null_inference_supported = False
        null_inference_reason = "missing_n_and_mde"

    exp_unit = (getattr(e, "experimental_unit", "") or "").strip()
    pseudorepl = any(tok in exp_txt.lower() for tok in _PSEUDOREPL_TOKENS) or (
        bool(exp_unit) and any(tok in exp_unit.lower() for tok in ("cell", "slice", "section", "field", "well"))
        and "donor" not in exp_unit.lower() and "animal" not in exp_unit.lower()
    )

    return {
        "tier": tier,
        "mde_source": mde_source,
        "clinical_mde_known": clinical_mde_known,
        "null_inference_supported": null_inference_supported,
        "null_inference_reason": null_inference_reason,
        "typical_effect_underpowered": typical_effect_underpowered,
        "design_pairing": "paired" if is_paired else "parallel",
        "arm_count": arm_count,
        "n_per_contrast_unit": n_unit,
        "n_source": n_source,
        "d_min_95ci": d_min_95ci,
        "d_min_80power": d_min_80power,
        "precision_class": precision_class,
        "protocol_basis": proto_basis,
        "mcid_match": mcid_match,
        "experimental_unit": exp_unit,
        "pseudoreplication_risk": pseudorepl,
    }


def _model_already_insufficient(implementation: Optional[dict]) -> bool:
    if not isinstance(implementation, dict) or not implementation.get("component_checks"):
        return False
    return any(
        isinstance(cc, dict)
        and str(cc.get("component") or "").lower() in ("population_or_model", "system_or_population_fit")
        and str(cc.get("evidence_status") or "").lower() == "insufficient"
        for cc in implementation["component_checks"]
    )


def operational_feasibility(
    card: HypothesisCard,
    as_of: str = "",
    implementation: Optional[dict] = None,
    *,
    claim_aligned: bool = True,
    experiment_text: str = "",
    offline_readiness: Optional[tuple[Optional[float], str]] = None,
) -> dict:
    """Operational feasibility decoupled from raw sample-size (`n_score`) bonus:
    - Uses claim-aligned `system`, `duration` (with `PRECLINICAL_SCALE_FEE` for human prerequisites),
      and weak-link `readiness` (including safety caps and readiness floor multiplier).
    - Bare `n_planned` no longer adds a free feasibility boost; statistical precision is reported
      separately in `precision_diagnostic`.
    - Adds a non-double-counted multi-arm control burden (`3` arms -> `0.90x`, `4+` arms -> `0.82x`)
      unless `population_or_model` is already penalized as `insufficient` in readiness.
    """
    e = card.decisive_experiment
    exp_txt = experiment_text or e.span or ""
    is_hum_org = claim_is_human_organismal(card, exp_txt) if claim_aligned else False
    ex_vivo = is_human_ex_vivo(card, implementation) if claim_aligned else False
    is_prereq = _is_human_prerequisite(card, implementation, exp_txt) if claim_aligned else False
    if claim_aligned and ex_vivo:
        sys_score = EX_VIVO_HUMAN_SYSTEM_COST
    elif claim_aligned and is_hum_org and e.system in SYSTEM_COST:
        sys_score = 0.0
    else:
        sys_score = SYSTEM_COST.get(e.system)
    dur_raw = DURATION_COST.get(e.duration_class)
    dur_score = (dur_raw * PRECLINICAL_SCALE_FEE) if (is_prereq and dur_raw is not None) else dur_raw
    mod_score, mod_class = intervention_modality(card)

    if offline_readiness is not None:
        r_score, r_reason = offline_readiness
    else:
        r_score, r_reason = readiness_assessment(card, as_of, implementation)
    if claim_aligned:
        r_score, r_reason = safety_readiness_cap(card, r_score, r_reason, implementation, exp_txt)

    known = [p for p in (sys_score, dur_score, mod_score) if p is not None]
    r_val = r_score or 0.0
    base = (sum(known) + r_val) / (len(known) + 1)

    r_mult = 1.0
    if claim_aligned and (r_score is not None or isinstance(implementation, dict)):
        r_mult = round(READINESS_FLOOR_MULT + (1.0 - READINESS_FLOOR_MULT) * r_val, 3)
        base *= r_mult

    arm_count = _parse_experiment_arms(e, exp_txt)
    if arm_count <= 2:
        arm_mult = 1.0
        arm_reason = "standard_arms"
    elif _model_already_insufficient(implementation):
        arm_mult = 1.0
        arm_reason = "captured_by_model_readiness"
    else:
        arm_mult = ARM_BURDEN_MULT.get(arm_count, ARM_BURDEN_MULT[4])
        arm_reason = f"multi_arm_{arm_count}"

    score = round(base * arm_mult, 3)
    prec = precision_diagnostic(card, experiment_text=exp_txt)
    return {
        "score": score,
        "system_score": round(sys_score, 3) if sys_score is not None else None,
        "duration_score": round(dur_score, 3) if dur_score is not None else None,
        "modality_score": round(mod_score, 3) if mod_score is not None else None,
        "modality_class": mod_class,
        "readiness_score": round(r_score, 3) if r_score is not None else None,
        "readiness_reason": r_reason,
        "readiness_multiplier": r_mult,
        "arm_count": arm_count,
        "arm_burden_mult": arm_mult,
        "arm_burden_reason": arm_reason,
        "n_score_excluded": True,
        "precision": prec,
    }


# ---------------------------------------------------------------------------
# Method v5: Uniform 0.25-step, strictly monotone operational feasibility
# ---------------------------------------------------------------------------
TIER_COST_V5 = {
    "1_in_vitro": 1.00,
    "2_animal": 0.75,
    "3_human_ex_vivo_or_pilot": 0.50,
    "4_clinical_in_vivo": 0.25,
}
DUR_COST_V5 = {
    "weeks": 1.00,
    "months": 0.75,
    "years": 0.50,
    "decades": 0.25,
}


def arms_cost_v5(arm_count: int) -> float:
    """Uniform 0.25-step arm burden component (always kept in denominator for strict monotonicity)."""
    if arm_count <= 2:
        return 1.00
    if arm_count == 3:
        return 0.75
    if arm_count == 4:
        return 0.50
    return 0.25


def feasibility_v5(
    card: HypothesisCard,
    as_of: str = "",
    implementation: Optional[dict] = None,
    *,
    experiment_text: str = "",
    offline_readiness: Optional[tuple[Optional[float], str]] = None,
) -> dict:
    """Method v5 operational feasibility:
      - Four uniform 0.25-step resource scales: `system` (via `resource_tier`), `duration`, `modality`, `arms`.
      - Weak-link `readiness` (`1.0 / 0.5 / 0.0`, including `safety_readiness_cap` and pilot-placeholder guard).
      - All 5 components are ALWAYS kept in the arithmetic mean (never conditionally omitted on
        `population_or_model == insufficient`, guaranteeing strict monotonicity across all 768 grid states).
      - Translational mismatch is handled by the separate `adequacy` axis (`indirect_animal < indirect_human_proxy`),
        avoiding the `tested_scope: prerequisite -> unclear` non-monotonicity and `adequacy <-> feasibility` collinearity.
      - Single extreme-case guard strictly at `readiness == 0.0`: `mean * 0.5` (`[0.10, 0.40]`), leaving `r > 0`
        untouched (`r = 0.5 -> [0.30, 0.90]`, `r = 1.0 -> [0.40, 1.00]`).
    """
    e = card.decisive_experiment
    exp_txt = experiment_text or e.span or ""
    tier = resource_tier(card, implementation)
    sys_score = TIER_COST_V5.get(tier)
    dur_score = DUR_COST_V5.get(e.duration_class)
    mod_score, mod_class = intervention_modality(card)
    arm_count = _parse_experiment_arms(e, exp_txt)
    arms_score = arms_cost_v5(arm_count)

    if offline_readiness is not None:
        r_score, r_reason = offline_readiness
    else:
        r_score, r_reason = readiness_assessment(card, as_of, implementation)
    r_score, r_reason = safety_readiness_cap(card, r_score, r_reason, implementation, exp_txt)
    r_val = 0.0 if r_score is None else float(r_score)

    known = [p for p in (sys_score, dur_score, mod_score, arms_score) if p is not None]
    mean_v = (sum(known) + r_val) / (len(known) + 1)
    r0_guard = r_val <= 0.0
    score = round(mean_v * 0.5 if r0_guard else mean_v, 4)

    prec = precision_diagnostic(card, experiment_text=exp_txt)
    return {
        "score": score,
        "resource_tier": tier,
        "system_score": sys_score,
        "duration_score": dur_score,
        "modality_score": mod_score,
        "modality_class": mod_class,
        "arm_count": arm_count,
        "arms_score": arms_score,
        "readiness_score": round(r_score, 3) if r_score is not None else None,
        "readiness_reason": r_reason,
        "r0_half_guard_applied": r0_guard,
        "n_score_excluded": True,
        "precision": prec,
    }
