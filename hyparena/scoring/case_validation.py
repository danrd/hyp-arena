"""Schema and pool-consistency checks for structured `cases.json` and Method v5.0 outputs.

Catches silent indicator drift (e.g., missing `endpoint_clinical` on a subset of cases or
invalid ordinal labels such as `"mechanism"` that would otherwise degrade to `None` and be
sampled uniformly across the ASPID ordinal range).
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Optional

from hyparena.scoring.aspid_v3 import SPECS, endpoint_level

VALID_ENDPOINT_CLINICAL: tuple[str, ...] = SPECS["endpoint_clinical"].levels
ENDPOINT_CLINICAL_ALIASES: tuple[str, ...] = ("surrogate", "validated_surrogate", "exploratory_biomarker")
VALID_AI_ROLES: tuple[str, ...] = SPECS["ai_role"].levels
KNOWN_INDICATOR_KEYS: frozenset[str] = frozenset(
    {
        "endpoint_clinical",
        "ai_role",
        "trend_pubmed",
        "adequacy",
        "best_design_outcome",
        "independent_outcome",
        "against_share",
        "literature_density",
    }
)


def validate_cases(cases: list[dict[str, Any]], *, strict: bool = False) -> dict[str, Any]:
    """Validate a `cases.json` array before running `calculate.py` / Method v5.0 scoring.

    Returns a structured report `{"ok", "errors", "warnings", "summary"}`.
    When `strict=True`, raises `ValueError` if any schema error is found.
    """
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if not isinstance(cases, list) or not cases:
        errors.append({"case_id": None, "code": "empty_cases", "message": "cases must be a non-empty JSON array"})
        report = {"ok": False, "errors": errors, "warnings": warnings, "summary": {"n_cases": 0}}
        if strict:
            raise ValueError(errors[0]["message"])
        return report

    seen_ids: set[str] = set()
    ep_present = 0
    ep_missing = 0
    ep_invalid = 0
    unexpected_key_cases = 0

    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            errors.append({"case_id": f"#{idx}", "code": "invalid_case_object", "message": "case entry must be an object"})
            continue
        cid = str(case.get("id") or f"#{idx}")
        if not case.get("id"):
            errors.append({"case_id": cid, "code": "missing_id", "message": "case is missing 'id'"})
        elif cid in seen_ids:
            errors.append({"case_id": cid, "code": "duplicate_id", "message": f"duplicate case id '{cid}'"})
        seen_ids.add(cid)

        for req in ("card", "verifications"):
            if req not in case or case[req] is None:
                errors.append({"case_id": cid, "code": f"missing_{req}", "message": f"{cid}: missing required '{req}'"})

        ind = case.get("indicators")
        if ind is None:
            ind = {}
        elif not isinstance(ind, dict):
            errors.append({"case_id": cid, "code": "invalid_indicators", "message": f"{cid}: 'indicators' must be a dict"})
            ind = {}

        unexpected = sorted(k for k in ind if k not in KNOWN_INDICATOR_KEYS)
        if unexpected:
            unexpected_key_cases += 1
            errors.append(
                {
                    "case_id": cid,
                    "code": "unexpected_indicator_keys",
                    "keys": unexpected,
                    "message": (
                        f"{cid}: unexpected keys in indicators {unexpected}; expected subset of "
                        f"{sorted(KNOWN_INDICATOR_KEYS)}"
                    ),
                }
            )

        raw_ep = ind.get("endpoint_clinical")
        if raw_ep is None or (isinstance(raw_ep, str) and not raw_ep.strip()):
            ep_missing += 1
            warnings.append(
                {
                    "case_id": cid,
                    "code": "missing_endpoint_clinical",
                    "message": (
                        f"{cid}: indicators.endpoint_clinical is missing; ASPID will draw uniformly "
                        f"over {list(VALID_ENDPOINT_CLINICAL)} (~0.5) instead of scoring the actual endpoint"
                    ),
                }
            )
        else:
            norm_ep = endpoint_level(str(raw_ep).strip())
            if norm_ep not in VALID_ENDPOINT_CLINICAL:
                ep_invalid += 1
                errors.append(
                    {
                        "case_id": cid,
                        "code": "invalid_endpoint_clinical",
                        "value": raw_ep,
                        "message": (
                            f"{cid}: indicators.endpoint_clinical={raw_ep!r} is not in "
                            f"{list(VALID_ENDPOINT_CLINICAL)} (or aliases {list(ENDPOINT_CLINICAL_ALIASES)}) "
                            f"and would silently degrade to None in ASPID"
                        ),
                    }
                )
            else:
                ep_present += 1

        raw_ai = ind.get("ai_role")
        if raw_ai is not None and str(raw_ai).strip() not in VALID_AI_ROLES:
            errors.append(
                {
                    "case_id": cid,
                    "code": "invalid_ai_role",
                    "value": raw_ai,
                    "message": f"{cid}: indicators.ai_role={raw_ai!r} is not in {list(VALID_AI_ROLES)}",
                }
            )

    if ep_present > 0 and ep_missing > 0:
        errors.append(
            {
                "case_id": None,
                "code": "mixed_endpoint_clinical_coverage",
                "present": ep_present,
                "missing": ep_missing,
                "message": (
                    f"inconsistent indicators.endpoint_clinical across pool: {ep_present} present, "
                    f"{ep_missing} missing (missing cases receive a ~0.5 uniform ASPID draw and beat explicit 'biomarker')"
                ),
            }
        )

    summary = {
        "n_cases": len(cases),
        "n_errors": len(errors),
        "n_warnings": len(warnings),
        "endpoint_clinical_present": ep_present,
        "endpoint_clinical_missing": ep_missing,
        "endpoint_clinical_invalid": ep_invalid,
        "unexpected_indicator_key_cases": unexpected_key_cases,
    }
    report = {"ok": len(errors) == 0, "errors": errors, "warnings": warnings, "summary": summary}
    if strict and errors:
        bullet_list = "\n".join(f"  - [{e['code']}] {e['message']}" for e in errors)
        raise ValueError(f"cases.json validation failed with {len(errors)} error(s):\n{bullet_list}")
    return report


def validate_results_diagnostics(
    results: dict[str, Any],
    cases: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Summarize post-scoring diagnostic anomalies on Method v4/v5 `results.json`."""
    case_by_id = {str(c.get("id")): c for c in (cases or []) if isinstance(c, dict) and c.get("id")}
    warnings: list[dict[str, Any]] = []

    hyps = {k: v for k, v in results.items() if not k.startswith("_") and isinstance(v, dict)}
    n_hyps = len(hyps)
    i_unassessed_ids: list[str] = []
    ep_none_ids: list[str] = []
    nov_none_ids: list[str] = []
    nov_counts: Counter[str] = Counter()

    for hid, r in sorted(hyps.items()):
        if r.get("i_unassessed"):
            i_unassessed_ids.append(hid)
        if r.get("endpoint_clinical") is None and r.get("gate") == "pass":
            ep_none_ids.append(hid)
        nov = r.get("novelty")
        nov_counts[str(nov)] += 1
        if nov is None and r.get("gate") == "pass":
            nov_none_ids.append(hid)
            raw_c = case_by_id.get(hid)
            n_raw_ev = (
                sum(len(v.get("evidence") or []) for v in (raw_c.get("verifications") or []))
                if isinstance(raw_c, dict)
                else None
            )
            warnings.append(
                {
                    "case_id": hid,
                    "code": "novelty_none_floor",
                    "raw_evidence_records": n_raw_ev,
                    "message": (
                        f"{hid}: novelty is None (placed at bottom of novelty ladder in ASPID); "
                        f"raw_evidence_records={n_raw_ev}"
                    ),
                }
            )

    if ep_none_ids:
        warnings.append(
            {
                "case_id": None,
                "code": "results_missing_endpoint_clinical",
                "case_ids": ep_none_ids,
                "message": f"{len(ep_none_ids)}/{n_hyps} gate-passing cases have endpoint_clinical=None: {ep_none_ids}",
            }
        )
    if i_unassessed_ids:
        warnings.append(
            {
                "case_id": None,
                "code": "results_i_unassessed",
                "case_ids": i_unassessed_ids,
                "message": f"{len(i_unassessed_ids)}/{n_hyps} cases have trial_informativeness unassessed: {i_unassessed_ids}",
            }
        )

    return {
        "n_hypotheses": n_hyps,
        "i_unassessed_count": len(i_unassessed_ids),
        "i_unassessed_ids": i_unassessed_ids,
        "endpoint_clinical_none_count": len(ep_none_ids),
        "endpoint_clinical_none_ids": ep_none_ids,
        "novelty_none_ids": nov_none_ids,
        "novelty_distribution": dict(nov_counts),
        "warnings": warnings,
    }
