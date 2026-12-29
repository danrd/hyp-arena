"""Method v3: alternatives proposed by a model (archive/docs/spec/method-v3.md, section 4).

One call per hypothesis (prompt propose_alternatives/v1) over the abstracts already read for it, dated by T. Code keeps only
support PMIDs from that list (an alternative without them weighs nothing in the rules), drops an alternative eliminated by
both outcomes, and keeps at most 5. The support of each alternative is checked by the verifier like a claim (rules, step 3).
"""
from __future__ import annotations

import re
import typing
from typing import Optional

from hyparena.card.llm import ask
from hyparena.alternatives.informativeness import _norm
from hyparena.alternatives.threats import is_methodological
from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard, ProposedAlternative, Relation
from hyparena.scoring.rules_v32 import THREAT_CHECKLIST

MAX_ALTERNATIVES = 5
MAX_ABSTRACTS = 25
GROUNDED_VERSION = "v3"
I_TRIAL_A_REF = 0.50
I_TRIAL_TOP_K = 3
I_TRIAL_PROPOSED_FALLBACK_A = 0.025
I_TRIAL_PROPOSED_FALLBACK_MAX = 0.15

_ALT_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "under", "than",
    "rather", "effect", "effects", "via", "due", "not", "can", "may", "are", "was", "were",
    "has", "have", "been", "does", "only", "same", "other", "both", "all", "its", "their",
    "change", "changes", "result", "results", "study", "trial", "group", "groups",
})


def _experiment(card: HypothesisCard) -> str:
    e = card.decisive_experiment
    parts = [f"system {e.system}", f"design {e.design}", f"control {e.control}",
             f"n {e.n_planned}" if e.n_planned else "", f"primary outcome {e.primary_outcome}", f"endpoint {e.endpoint}",
             f"duration {e.duration_class}"]
    return ", ".join(p for p in parts if p and not p.endswith("unknown") and not p.endswith("None"))


def _span_grounded(span: str, norm_exp: str, *, min_part_len: int = 15) -> bool:
    """Return True if `span` appears verbatim in `norm_exp`, or if an ellipsis-joined span
    (`...` / `…`) has >= 2 substantive segments that each appear verbatim in `norm_exp`.
    """
    s = (span or "").strip()
    if not s or not norm_exp:
        return False
    if _norm(s) in norm_exp:
        return True
    if "..." in s or "…" in s:
        parts = [_norm(p) for p in re.split(r"\.\.\.|…", s) if p.strip()]
        if len(parts) >= 2 and all(len(p) >= min_part_len and p in norm_exp for p in parts):
            return True
    return False


def ground_discrimination(
    raw: dict,
    experiment_text: str,
    *,
    target_engagement_span: str = "",
    require_engagement_for_negative: bool = False,
) -> dict:
    """Constrain model verdicts using the recorded design; never ask the model to repair them.

    When `require_engagement_for_negative=True` (diagnostic calibration mode), credit on `on_negative`
    also requires a verbatim `target_engagement_span` grounded in `experiment_text`.
    """
    norm_exp = _norm(experiment_text or "")
    span = raw.get("control_span")
    span = span.strip() if isinstance(span, str) else ""
    grounded = _span_grounded(span, norm_exp)
    loophole = raw.get("loophole")
    if not isinstance(loophole, str):
        loophole = "The effect of the stated comparison on this explanation was not assessed."
    kind = raw.get("alt_kind")
    if kind not in ("positive_confounder", "negative_barrier"):
        kind = None
    required = raw.get("required_positive_result")
    required = required.strip() if isinstance(required, str) else ""
    positive, negative = raw.get("on_positive", "unchanged"), raw.get("on_negative", "unchanged")
    if not grounded:
        if positive == "eliminated":
            positive = "unchanged"
        if negative == "eliminated":
            negative = "unchanged"
    elif positive == "eliminated" and (loophole.strip() or kind is None):
        positive = "weakened"
    if kind != "negative_barrier" and not (kind == "positive_confounder" and grounded and required):
        negative = "unchanged"
    if require_engagement_for_negative and negative in ("eliminated", "weakened"):
        eng = (target_engagement_span or "").strip()
        if not _span_grounded(eng, norm_exp):
            negative = "unchanged"
    if positive == negative == "eliminated":
        negative = "unchanged"
    return {**raw, "control_span": span if grounded else "", "loophole": loophole.strip(), "alt_kind": kind,
            "required_positive_result": required, "discrimination_version": GROUNDED_VERSION,
            "on_positive": positive, "on_negative": negative}


def publication_id(value: str, *, source: str = "PubMed") -> str:
    """A complete PMID only. Bare digits require a PubMed record or a declared support_pmids field."""
    match = re.fullmatch(r"(PMID:\s*)?([0-9]+)", value.strip(), re.IGNORECASE | re.ASCII)
    if not match or (not match[1] and source.strip().casefold() != "pubmed"):
        return ""
    return match[2]


def screen_contradicting_pmids(raw: dict, ver_claims: list, *, canonical_pmids: bool = False) -> dict:
    """Diagnostic check (evaluation-calibration-2026-11-25.md section 3):
    Identify whether any support_pmid of a proposed alternative already acts as direct counterevidence
    on a core claim of the card, so skeptical evidence is routed to claim counterarguments rather
    than inflating informativeness I.
    """
    if canonical_pmids:
        raw_pmids = {pid for p in raw.get("support_pmids") or [] if (pid := publication_id(str(p)))}
    else:
        raw_pmids = {str(p).replace("PMID:", "").strip() for p in (raw.get("support_pmids") or []) if str(p).strip()}
    direct_contra: dict[str, list[str]] = {}
    any_contra: dict[str, list[str]] = {}
    for cv in ver_claims or []:
        for rec in getattr(cv, "counterevidence", None) or []:
            raw_id = str(getattr(rec, "record_id", "") or "")
            pid = (publication_id(raw_id, source=rec.source) if canonical_pmids
                   else raw_id.replace("PMID:", "").strip())
            if pid and pid in raw_pmids:
                any_contra.setdefault(pid, []).append(cv.id)
                if getattr(rec, "relation_to_claim", None) in ("direct_contradiction", None):
                    direct_contra.setdefault(pid, []).append(cv.id)
    return {
        "support_pmids": sorted(raw_pmids),
        "contradicting_pmids": sorted(direct_contra),
        "contradicting_claims": direct_contra,
        "any_counterevidence_pmids": sorted(any_contra),
        "should_route_to_counterevidence": bool(direct_contra),
    }


PILOT_PLACEHOLDER_RE = re.compile(
    r"\b(?:pilot[- ](?:verified|selected|validated|screened|qualified|established|optimized)"
    r"|(?:selected|screened|verified|validated|qualified|established|optimized|identified|developed)"
    r"\s+in\s+(?:a\s+|the\s+)?(?:preliminary\s+)?pilot"
    r"|pre[- ]?qualified\s+(?:in|by|for)\b"
    r"|to\s+be\s+(?:selected|screened|verified|validated|pre[- ]?qualified|identified|developed)\s+in\s+(?:a\s+)?pilot)\b",
    re.I,
)


_PRED_DIRECTIONS = frozenset({"increase", "decrease", "no_effect", "unknown"})
_PRED_DIR_ALIASES = {
    "up": "increase", "positive": "increase", "higher": "increase", "improve": "increase", "improves": "increase", "increases": "increase",
    "down": "decrease", "negative": "decrease", "lower": "decrease", "reduce": "decrease", "reduces": "decrease", "decreases": "decrease",
    "none": "no_effect", "null": "no_effect", "unchanged": "no_effect", "zero": "no_effect", "no_change": "no_effect", "no difference": "no_effect",
    "unclear": "unknown", "ambiguous": "unknown", "indeterminate": "unknown",
}


def _norm_pred_struct(val) -> Optional[dict[str, str]]:
    """Normalize a structured prediction object `{contrast_id, outcome_id, timepoint_id, direction}`."""
    if not isinstance(val, dict) or not val:
        return None
    raw_dir = str(val.get("direction") or "").strip().lower().replace("-", "_").replace(" ", "_")
    direction = raw_dir if raw_dir in _PRED_DIRECTIONS else _PRED_DIR_ALIASES.get(raw_dir, "unknown" if raw_dir else "")
    if not direction:
        return None
    return {
        "contrast_id": str(val.get("contrast_id") or "").strip().upper(),
        "outcome_id": str(val.get("outcome_id") or "").strip().upper(),
        "timepoint_id": str(val.get("timepoint_id") or "").strip().upper(),
        "direction": direction,
    }


def structured_predictions_distinct(
    pred_h_struct: Optional[dict[str, str]],
    pred_a_struct: Optional[dict[str, str]],
) -> tuple[Optional[bool], str]:
    """Deterministic code-level discrimination check over structured predictions (v5).

    Returns `(True|False|None, reason)`:
      - `(None, "")` when neither structured prediction is present (caller falls back to legacy v4 text check).
      - `(False, ...)` if incomplete, different target `(contrast_id / outcome_id / timepoint_id)`,
        either direction is `"unknown"`, or both predict the exact same direction.
      - `(True, "distinct_structured_direction")` only when both refer to the same target and predict
        strictly different concrete directions among `{"increase", "decrease", "no_effect"}`.
    """
    if pred_h_struct is None and pred_a_struct is None:
        return None, ""
    if pred_h_struct is None or pred_a_struct is None:
        return False, "incomplete_structured_prediction"
    for key in ("contrast_id", "outcome_id", "timepoint_id"):
        vh, va = pred_h_struct.get(key) or "", pred_a_struct.get(key) or ""
        if vh and va and vh != va:
            return False, f"predictions_different_{key}"
    dh, da = pred_h_struct.get("direction") or "", pred_a_struct.get("direction") or ""
    if dh not in ("increase", "decrease", "no_effect") or da not in ("increase", "decrease", "no_effect"):
        return False, "prediction_direction_unknown"
    if dh == da:
        return False, "identical_structured_prediction_direction"
    return True, "distinct_structured_direction"


def _experiment_elements_hint(card: HypothesisCard) -> str:
    """Summarize pre-known experiment contrasts, outcomes, and timepoints from the card so v5 uses stable IDs."""
    e = card.decisive_experiment
    parts = []
    if e.arms:
        parts.append("Arms: " + "; ".join(f"{a}" for a in e.arms[:6]))
    outs = e.primary_outcomes or ([e.primary_outcome] if e.primary_outcome and e.primary_outcome != "unknown" else [])
    if outs:
        parts.append("Outcomes: " + "; ".join(f"O{i}={o}" for i, o in enumerate(outs[:4], start=1)))
    if e.duration and e.duration != "unknown":
        parts.append(f"Timepoint: T1={e.duration}")
    return " | ".join(parts) if parts else "extract C1.., O1.., T1.. directly from Author's original text"


def ground_discrimination_v4(
    raw: dict,
    experiment_text: str,
    *,
    precision_status: str = "missing",
    null_inference_supported: Optional[bool] = None,
    pseudoreplication_risk: bool = False,
) -> dict:
    """Method v4.4 / v5 / v6 deterministic grounding for competing alternatives and multi-contrast nulls:
    1. Requires verbatim `control_span` in `experiment_text` for any credit (`weakened`/`eliminated`).
    2. `on_positive == 'eliminated'` requires empty `loophole`, non-empty `loophole_ruled_out_why`,
       no unperformed pilot-placeholder deferral (`PILOT_PLACEHOLDER_RE`) in `control_span` or
       `loophole_ruled_out_why`, AND distinct hypothesis vs alternative predictions:
       - When `discrimination_version == 'v5'` OR structured prediction dicts (`prediction_hypothesis_struct` /
         `prediction_alternative_struct`) are present: decided purely by code via `structured_predictions_distinct`
         (same `(contrast_id, outcome_id, timepoint_id)`, strictly different concrete directions among
         `increase / decrease / no_effect`).
       - Otherwise (`v4` text-only): distinct normalized `prediction_hypothesis` vs `prediction_alternative`.
    3. Unconditional `on_negative` credit (`weakened`/`eliminated`) requires a verbatim
       `target_engagement_span` grounded in `experiment_text` AND either:
       - Method v5 (`null_inference_supported is not None`): `null_inference_supported == True` and
         `pseudoreplication_risk == False` (from `v3_extra.precision_diagnostic`), or
       - Method v4.4 (`null_inference_supported is None`): `precision_status == 'stated_for_contrast'`.
       When engagement is grounded while precision/replication is insufficient, preserves the conditional
       verdict in `conditional_on_negative` and sets unconditional `on_negative = 'unchanged'`.
    """
    norm_exp = _norm(experiment_text or "")
    cspan = (raw.get("control_span") or "").strip() if isinstance(raw.get("control_span"), str) else ""
    ctrl_grounded = _span_grounded(cspan, norm_exp)

    espan = (raw.get("target_engagement_span") or "").strip() if isinstance(raw.get("target_engagement_span"), str) else ""
    eng_grounded = _span_grounded(espan, norm_exp)

    loophole = (raw.get("loophole") or "").strip() if isinstance(raw.get("loophole"), str) else ""
    ruled_out_why = (raw.get("loophole_ruled_out_why") or "").strip() if isinstance(raw.get("loophole_ruled_out_why"), str) else ""
    raw_ph, raw_pa = raw.get("prediction_hypothesis"), raw.get("prediction_alternative")
    pred_h_struct = _norm_pred_struct(raw.get("prediction_hypothesis_struct") or (raw_ph if isinstance(raw_ph, dict) else None))
    pred_a_struct = _norm_pred_struct(raw.get("prediction_alternative_struct") or (raw_pa if isinstance(raw_pa, dict) else None))
    pred_h = raw_ph.strip() if isinstance(raw_ph, str) else (
        f"{pred_h_struct['contrast_id']}/{pred_h_struct['outcome_id']}/{pred_h_struct['timepoint_id']}:{pred_h_struct['direction']}"
        if pred_h_struct else ""
    )
    pred_a = raw_pa.strip() if isinstance(raw_pa, str) else (
        f"{pred_a_struct['contrast_id']}/{pred_a_struct['outcome_id']}/{pred_a_struct['timepoint_id']}:{pred_a_struct['direction']}"
        if pred_a_struct else ""
    )
    disc_ver = str(raw.get("discrimination_version") or "").strip().lower()
    struct_distinct, struct_reason = structured_predictions_distinct(pred_h_struct, pred_a_struct)
    if struct_distinct is not None:
        distinct_preds = struct_distinct
        require_distinct_preds = True
        pred_fail_reason = struct_reason or "missing_or_identical_predictions"
    elif disc_ver == "v5":
        distinct_preds = False
        require_distinct_preds = True
        pred_fail_reason = "missing_structured_predictions"
    else:
        distinct_preds = bool(pred_h and pred_a and _norm(pred_h) != _norm(pred_a))
        require_distinct_preds = (disc_ver == "v4") or bool(pred_h or pred_a)
        pred_fail_reason = "missing_or_identical_predictions"
    pilot_placeholder = bool(
        PILOT_PLACEHOLDER_RE.search(ruled_out_why) or PILOT_PLACEHOLDER_RE.search(cspan)
    )

    pos = str(raw.get("on_positive") or "unchanged").strip()
    neg = str(raw.get("on_negative") or "unchanged").strip()
    cond_neg = str(raw.get("conditional_on_negative") or neg or "unchanged").strip()
    if pos not in ("eliminated", "weakened", "unchanged"):
        pos = "unchanged"
    if neg not in ("eliminated", "weakened", "unchanged"):
        neg = "unchanged"
    if cond_neg not in ("eliminated", "weakened", "unchanged"):
        cond_neg = "unchanged"

    downgrade_reason = ""
    predictions_omitted_legacy = False

    if not ctrl_grounded:
        if pos in ("eliminated", "weakened"):
            downgrade_reason = "ungrounded_control_span"
        pos = "unchanged"
        neg = "unchanged"
    else:
        if pos == "eliminated":
            if loophole:
                pos = "weakened"
                downgrade_reason = "open_loophole"
            elif not ruled_out_why:
                pos = "weakened"
                downgrade_reason = "missing_ruled_out_why"
            elif pilot_placeholder:
                pos = "weakened"
                downgrade_reason = "pilot_placeholder"
            elif require_distinct_preds and not distinct_preds:
                pos = "weakened"
                downgrade_reason = pred_fail_reason
            elif not require_distinct_preds:
                predictions_omitted_legacy = True
        if neg in ("eliminated", "weakened"):
            null_prec_ok = (
                (bool(null_inference_supported) and not pseudoreplication_risk)
                if null_inference_supported is not None
                else (precision_status == "stated_for_contrast")
            )
            if not eng_grounded or not null_prec_ok:
                neg = "unchanged"

    if cond_neg in ("eliminated", "weakened") and not eng_grounded:
        cond_neg = "unchanged"

    if pos == neg == "eliminated":
        neg = "unchanged"

    return {
        **raw,
        "control_span": cspan if ctrl_grounded else "",
        "target_engagement_span": espan if eng_grounded else "",
        "prediction_hypothesis": pred_h,
        "prediction_alternative": pred_a,
        "prediction_hypothesis_struct": pred_h_struct,
        "prediction_alternative_struct": pred_a_struct,
        "loophole": loophole,
        "loophole_ruled_out_why": ruled_out_why,
        "on_positive": pos,
        "on_negative": neg,
        "conditional_on_negative": cond_neg,
        "precision_status_used": precision_status,
        "pilot_placeholder": pilot_placeholder,
        "discrimination_downgrade_reason": downgrade_reason,
        "predictions_omitted_legacy": predictions_omitted_legacy,
    }


def propose(client, family: str, card: HypothesisCard, abstracts: dict[str, dict], as_of: Optional[str],
            avoid=frozenset(), log: Optional[list] = None, version: str = "v1",
            registry_text: str = "") -> list[ProposedAlternative]:
    """`abstracts`: PMID -> {title, abstract, year} of the papers read for this hypothesis (already dated by T)."""
    items = [{"pmid": p, "year": a.get("year", ""), "title": a.get("title", ""), "abstract": a.get("abstract", "")[:1500]}
             for p, a in list(abstracts.items())[:MAX_ABSTRACTS]]
    allowed = {str(item["pmid"]) for item in items}
    chain = [c for c in card.claims if c.link or c.role in ("outcome", "mechanism", "premise")]
    experiment_text = registry_text or card.decisive_experiment.span
    precision_status = getattr(card.decisive_experiment, "precision_status", None) or "missing"
    variables = {"as_of": as_of or "today", "claim_plain": card.claim_plain, "chain": chain, "experiment": _experiment(card) or "not stated",
                 "abstracts": items, "relations": ", ".join(typing.get_args(Relation)),
                 "registry_text": experiment_text if version in (GROUNDED_VERSION, "v4", "v5") else registry_text,
                 "precision_status": precision_status,
                 "experiment_elements_hint": _experiment_elements_hint(card)}

    def validate(v):
        alts = v.get("alternatives")
        return [] if isinstance(alts, list) else ['the reply must be an object with an "alternatives" list']
    value, _ = ask(client, role="propose_alternatives", family=family, template="propose_alternatives", version=version,
                   variables=variables, validate=validate, rounds=2, avoid=avoid, log=log)
    out: list[ProposedAlternative] = []
    for i, raw in enumerate((value or {}).get("alternatives") or [], start=1):
        if not isinstance(raw, dict) or len(out) >= MAX_ALTERNATIVES:
            continue
        raw = {**raw, "id": f"p{i}", "support_pmids": [str(p).replace("PMID:", "").strip() for p in raw.get("support_pmids") or []
                                                     if str(p).replace("PMID:", "").strip() in allowed]}
        if raw.get("relation") not in typing.get_args(Relation):
            raw["relation"] = "other"
        if version in ("v4", "v5"):
            raw["discrimination_version"] = version
            raw = ground_discrimination_v4(raw, experiment_text, precision_status=precision_status)
        elif version == GROUNDED_VERSION:
            raw = ground_discrimination(raw, experiment_text)
        try:
            alt = ProposedAlternative.model_validate(raw)
        except Exception:                                   # eliminated by both outcomes, or malformed: dropped
            continue
        if THREAT_CHECKLIST and is_methodological(alt):    # v3.11: judged by the threat checklist from the design
            continue
        out.append(alt)
    return out


def _stem_token(tok: str) -> str:
    if len(tok) > 5 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("es") and tok[-3] in ("s", "x", "z", "h"):
        return tok[:-2]
    if len(tok) > 4 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _content_tokens(*texts: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", " ".join(texts).lower())
    return {_stem_token(w) for w in words if w not in _ALT_STOPWORDS and _stem_token(w) not in _ALT_STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _alt_signature(alt: ProposedAlternative) -> tuple[str, str, str]:
    return (_norm(alt.subject.label), str(alt.relation), _norm(alt.object.label))


def _same_explanation(a: ProposedAlternative, b: ProposedAlternative) -> bool:
    """True when two proposed alternatives are duplicates or paraphrases of the same competing mechanism."""
    if _alt_signature(a) == _alt_signature(b):
        return True
    core_a = _content_tokens(a.subject.label, a.object.label)
    core_b = _content_tokens(b.subject.label, b.object.label)
    if _jaccard(core_a, core_b) >= 0.55:
        return True
    full_a = _content_tokens(a.subject.label, a.object.label, a.prediction_alternative)
    full_b = _content_tokens(b.subject.label, b.object.label, b.prediction_alternative)
    if _jaccard(full_a, full_b) >= 0.55:
        return True
    pmids_a = {str(p).replace("PMID:", "").strip() for p in (a.support_pmids or []) if str(p).strip()}
    pmids_b = {str(p).replace("PMID:", "").strip() for p in (b.support_pmids or []) if str(p).strip()}
    if pmids_a and pmids_a == pmids_b and (a.on_positive, a.on_negative) == (b.on_positive, b.on_negative):
        wide_a = _content_tokens(a.subject.label, a.object.label, a.rationale, a.prediction_alternative)
        wide_b = _content_tokens(b.subject.label, b.object.label, b.rationale, b.prediction_alternative)
        if _jaccard(wide_a, wide_b) >= 0.25:
            return True
    return False


def _merge_unique_records(recs: list[EvidenceRecord]) -> list[EvidenceRecord]:
    """Keep one record per paper, or per resolved component in P1b."""
    seen: dict[str, EvidenceRecord] = {}
    out: list[EvidenceRecord] = []
    for r in recs:
        key = r.record_id or f"anon:{_norm(r.quote)}"
        if r._pool_key is not None and r._study_key:
            key = r._study_key
        if key not in seen:
            seen[key] = r
            out.append(r)
    return out


def deduplicate_alternatives(
    alts: list[ProposedAlternative],
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    *,
    dedup: bool = True,
    exclude_methodological: bool = True,
    mechanistic_context: bool = False,
) -> list[dict]:
    """Cluster duplicate/paraphrased competing explanations and compute deduplicated support `a` and
    conservative discrimination `d` for each unique group.

    When `mechanistic_context=True` (preclinical, cellular, or `human ex vivo` experiments rather than
    living-human clinical trials), competing alternatives are weighted on the consistent mechanistic/preclinical
    design scale (`link='pathway'`) so human primary-cell and ex vivo alternatives are not penalized 3-6x
    relative to mouse alternatives (`Method v4.4`).
    """
    from hyparena.scoring import rules_v32 as r32, v3_levels as lv

    filtered = [
        alt for alt in (alts or [])
        if not (exclude_methodological and THREAT_CHECKLIST and is_methodological(alt))
    ]
    clusters: list[list[ProposedAlternative]] = []
    for alt in filtered:
        if dedup:
            placed = False
            for cl in clusters:
                if any(_same_explanation(alt, member) for member in cl):
                    cl.append(alt)
                    placed = True
                    break
            if not placed:
                clusters.append([alt])
        else:
            clusters.append([alt])

    alt_ver = alt_verifications or {}
    groups: list[dict] = []
    with r32.method(v36=True):
        for cl in clusters:
            rep = cl[0]
            a_claim = Claim(
                id=rep.id,
                subject=rep.subject,
                relation=rep.relation,
                object=rep.object,
                qualifiers=rep.qualifiers,
                role="premise",
                link="pathway" if mechanistic_context else None,
                source_span="",
            )
            ev_recs = _merge_unique_records([r for m in cl for r in (alt_ver[m.id].evidence if m.id in alt_ver else [])])
            ct_recs = _merge_unique_records([r for m in cl for r in (alt_ver[m.id].counterevidence if m.id in alt_ver else [])])
            F = r32.side_weight(ev_recs, a_claim, False, True, True)
            A = r32.side_weight(ct_recs, a_claim, True, True, True)
            a_val = max(0.0, 2.0 * (r32.link_point(F, A) - 0.5))
            d_vals = [
                max(lv.weight("discrimination", m.on_positive), lv.weight("discrimination", m.on_negative))
                for m in cl
            ]
            d_val = min(d_vals) if d_vals else 0.0
            pmids = sorted({
                str(p).replace("PMID:", "").strip()
                for m in cl
                for p in (m.support_pmids or [])
                if str(p).strip()
            })
            loophole = next((m.loophole for m in cl if (m.loophole or "").strip()), "")
            groups.append({
                "id": rep.id,
                "ids": [m.id for m in cl],
                "label": f"{rep.subject.label} — {rep.relation} — {rep.object.label}",
                "a": round(a_val, 4),
                "d": round(d_val, 4),
                "F": round(F, 4),
                "A": round(A, 4),
                "on_positive": rep.on_positive,
                "on_negative": rep.on_negative,
                "support_pmids": pmids,
                "loophole": loophole,
                "is_open": d_val < 1.0,
            })
    return groups


def trial_informativeness(
    card: HypothesisCard,
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    *,
    a_ref: float = I_TRIAL_A_REF,
    top_k: Optional[int] = I_TRIAL_TOP_K,
    dedup: bool = True,
    exclude_methodological: bool = True,
    mechanistic_context: Optional[bool] = None,
    implementation: Optional[dict] = None,
    fallback_a: float = I_TRIAL_PROPOSED_FALLBACK_A,
) -> dict:
    """Smoothed trial informativeness `I_trial = Σ(a_g · d_g) / (Σ a_g + A_ref)` after deduplication.

    Selection rule when `top_k` is set: keeps the Top-`top_k` highest-support discriminated groups (`d > 0`)
    PLUS all open competing groups (`d == 0`), preventing both weak-row spamming and hiding a strong open
    competitor behind closed alternatives.

    When substantive competing alternatives were proposed (`len(groups) > 0`) yet none received direct
    supporting literature records (`sum(a) == 0`), each unique group receives a weak fallback prior weight
    `fallback_a` (default `0.25`, `i_basis = 'proposed_prior_fallback'`) so the experiment's discrimination
    is still assessed instead of collapsing to `i_unassessed`. Returns `status = 'unassessed'` and
    `I_trial = None` only when literally zero non-methodological alternatives exist (or `fallback_a <= 0`).
    """
    from hyparena.scoring import v3_extra

    if mechanistic_context is None:
        sys_name = str(card.decisive_experiment.system or "unknown").lower()
        mechanistic_context = (
            sys_name not in ("human", "unknown")
            or v3_extra.is_human_ex_vivo(card, implementation)
        )
    raw_alts = [
        alt for alt in (card.proposed_alternatives or [])
        if not (exclude_methodological and THREAT_CHECKLIST and is_methodological(alt))
    ]
    groups = deduplicate_alternatives(
        raw_alts,
        alt_verifications,
        dedup=dedup,
        exclude_methodological=False,
        mechanistic_context=mechanistic_context,
    )
    supported = [g for g in groups if g["a"] > 0.0]
    i_basis = "literature_supported"
    n_fallback = 0

    active_groups = supported
    if not active_groups and groups and fallback_a > 0.0:
        active_groups = [{**g, "a": round(float(fallback_a), 4), "prior_fallback": True} for g in groups]
        i_basis = "proposed_prior_fallback"
        n_fallback = len(active_groups)

    open_groups = [g for g in active_groups if g["d"] < 1.0]
    strongest_open = None
    if open_groups:
        top_open = max(open_groups, key=lambda g: (1 if g["d"] == 0.0 else 0, g["a"] * (1.0 - g["d"]), g["a"]))
        strongest_open = {
            "id": top_open["id"],
            "ids": top_open["ids"],
            "label": top_open["label"],
            "a": top_open["a"],
            "d": top_open["d"],
            "open_mass": round(top_open["a"] * (1.0 - top_open["d"]), 4),
            "support_pmids": top_open["support_pmids"],
            "loophole": top_open["loophole"],
        }

    if not active_groups:
        return {
            "status": "unassessed",
            "i_basis": "no_alternatives_proposed" if not groups else "no_supported_alternatives",
            "I_trial": None,
            "I_alt": None,
            "A_ref": a_ref,
            "top_k": top_k,
            "total_support": 0.0,
            "discriminated_support": 0.0,
            "n_raw": len(raw_alts),
            "n_dedup": len(groups),
            "n_supported": 0,
            "n_fallback": 0,
            "n_used": 0,
            "strongest_open_competitor": None,
            "groups": groups,
        }

    if top_k is None:
        used = sorted(active_groups, key=lambda g: (-g["a"], g["d"], g["id"]))
    else:
        closed_or_weak = sorted([g for g in active_groups if g["d"] > 0.0], key=lambda g: (-g["a"], g["d"], g["id"]))[:top_k]
        fully_open = sorted([g for g in active_groups if g["d"] == 0.0], key=lambda g: (-g["a"], g["id"]))
        used = sorted([*closed_or_weak, *fully_open], key=lambda g: (-g["a"], g["d"], g["id"]))

    total_a = sum(g["a"] for g in used)
    disc_a = sum(g["a"] * g["d"] for g in used)
    i_alt = round(disc_a / total_a, 4) if total_a > 0 else None
    i_trial = round(disc_a / (total_a + a_ref), 4) if (total_a + a_ref) > 0 else None
    if i_basis == "proposed_prior_fallback" and i_trial is not None:
        i_trial = min(i_trial, I_TRIAL_PROPOSED_FALLBACK_MAX)

    return {
        "status": "assessed",
        "i_basis": i_basis,
        "I_trial": i_trial,
        "I_alt": i_alt,
        "A_ref": a_ref,
        "top_k": top_k,
        "total_support": round(total_a, 4),
        "discriminated_support": round(disc_a, 4),
        "n_raw": len(raw_alts),
        "n_dedup": len(groups),
        "n_supported": len(supported),
        "n_fallback": n_fallback,
        "n_used": len(used),
        "strongest_open_competitor": strongest_open,
        "groups": used,
    }
