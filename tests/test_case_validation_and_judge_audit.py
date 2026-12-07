"""Unit tests for `hyparena.scoring.case_validation` and Method v5.0 / integrity extensions in `judge_components.py`.

All test fixtures are strictly synthetic (no private hypothesis texts or publisher abstracts).
"""
from __future__ import annotations

from itertools import combinations
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.alternatives.alternatives_v3 import ground_discrimination_v4
from hyparena.scoring.case_validation import validate_cases, validate_results_diagnostics
from scripts.calibration import judge_components as jc


def _make_case(cid: str, indicators: dict | None) -> dict:
    case = {
        "id": cid,
        "card": {"id": cid},
        "verifications": [{"id": "c1", "evidence": [{"record_id": "PMID:10000001"}]}],
    }
    if indicators is not None:
        case["indicators"] = indicators
    return case


def test_validate_cases_accepts_uniform_valid_pool():
    cases = [
        _make_case("H01", {"endpoint_clinical": "biomarker", "ai_role": "none"}),
        _make_case("H02", {"endpoint_clinical": "function", "ai_role": "none"}),
        _make_case("H03", {"endpoint_clinical": "validated_surrogate", "ai_role": "analysis"}),
    ]
    report = validate_cases(cases, strict=True)
    assert report["ok"] is True
    assert report["errors"] == []
    assert report["warnings"] == []
    assert report["summary"]["endpoint_clinical_present"] == 3


def test_validate_cases_flags_mixed_coverage_invalid_label_and_unexpected_keys():
    cases = [
        _make_case("H01", {"endpoint_clinical": "mechanism", "ai_role": "none"}),
        _make_case("H02", {"endpoint_clinical": "biomarker", "ai_role": "none"}),
        _make_case("H03", {"system": "human", "modality": "oral_or_device", "duration_class": "weeks"}),
    ]
    report = validate_cases(cases, strict=False)
    assert report["ok"] is False
    codes = {e["code"] for e in report["errors"]}
    assert "invalid_endpoint_clinical" in codes
    assert "unexpected_indicator_keys" in codes
    assert "mixed_endpoint_clinical_coverage" in codes
    assert any(w["code"] == "missing_endpoint_clinical" and w["case_id"] == "H03" for w in report["warnings"])

    with pytest.raises(ValueError, match="cases.json validation failed"):
        validate_cases(cases, strict=True)


def test_validate_results_diagnostics_surfaces_none_novelty_and_unassessed_i():
    cases = [
        _make_case("H01", {"endpoint_clinical": "biomarker", "ai_role": "none"}),
        _make_case("H02", {"endpoint_clinical": "function", "ai_role": "none"}),
    ]
    results = {
        "H01": {"gate": "pass", "novelty": None, "endpoint_clinical": None, "i_unassessed": True},
        "H02": {"gate": "pass", "novelty": "new_combination", "endpoint_clinical": "function", "i_unassessed": False},
        "_pool_summary": {"n_cases": 2},
    }
    diag = validate_results_diagnostics(results, cases)
    assert diag["i_unassessed_ids"] == ["H01"]
    assert diag["endpoint_clinical_none_ids"] == ["H01"]
    assert diag["novelty_none_ids"] == ["H01"]
    wcodes = {w["code"] for w in diag["warnings"]}
    assert {"novelty_none_floor", "results_missing_endpoint_clinical", "results_i_unassessed"} <= wcodes


def _make_tier_judge_passes(n_hyps: int = 8) -> tuple[dict, dict]:
    """Build synthetic forward/reversed bound passes generated from fixed scalar tiers + mechanical templates."""
    hids = [f"H{i:02d}" for i in range(1, n_hyps + 1)]
    tiers = {
        "grounding": {h: i % 4 for i, h in enumerate(hids)},
        "novelty": {h: (i // 2) % 3 for i, h in enumerate(hids)},
        "benefit": {h: i % 3 for i, h in enumerate(hids)},
        "testability": {h: (n_hyps - i) % 4 for i, h in enumerate(hids)},
    }
    fwd_pairs = []
    rev_pairs = []
    for idx, (a, b) in enumerate(combinations(hids, 2), 1):
        pid = f"P{idx:03d}"
        fc = {}
        rc = {}
        for c in jc.CRITERIA:
            ta, tb = tiers[c][a], tiers[c][b]
            if ta > tb:
                pref = a
                rf = f"Преимущество {a}: сильная опора {a}. У {b} слабее: слабая опора {b}."
                rr = rf
            elif tb > ta:
                pref = b
                rf = f"Преимущество {b}: сильная опора {b}. У {a} слабее: слабая опора {a}."
                rr = rf
            else:
                pref = "tie"
                rf = f"Сопоставимый уровень: {a} ровно; при этом {b} ровно."
                rr = f"Сопоставимый уровень: {b} ровно; при этом {a} ровно."
            fc[c] = {"preferred": pref, "reason": rf}
            rc[c] = {"preferred": pref, "reason": rr}
        fwd_pairs.append({"pair_id": pid, "hypothesis_ids_forward": [a, b], "criteria": fc})
        rev_pairs.append({"pair_id": pid, "hypothesis_ids_forward": [b, a], "criteria": rc})
    return {"pairs": fwd_pairs}, {"pairs": rev_pairs}


def test_audit_judge_integrity_catches_scalar_tier_shortcut():
    fwd, rev = _make_tier_judge_passes(8)  # 28 pairs >= 20
    rec = jc.reconcile_judgements(fwd, rev)
    agg = jc.aggregate_judge(rec)
    audit = jc.audit_judge_integrity(fwd, rev, judge_agg=agg)
    assert audit["overall_flip_rate"] == 0.0
    assert audit["template_reason_rate"] == 1.0
    assert "zero_order_flips_across_all_criteria" in audit["flags"]
    assert "exact_weak_order_all_criteria" in audit["flags"]
    assert "mechanical_template_reasons" in audit["flags"]


def test_audit_judge_integrity_clean_for_genuine_pairwise_passes():
    fwd, rev = _make_tier_judge_passes(8)
    # Introduce natural non-templated reasons, realistic order flips, and a Condorcet 3-cycle
    for row in fwd["pairs"]:
        a, b = row["hypothesis_ids_forward"]
        for c in jc.CRITERIA:
            row["criteria"][c]["reason"] = f"Compared {a} directly against {b} on {c} using protocol controls."
    # Flip 2 pairs in reversed pass
    rev["pairs"][0]["criteria"]["grounding"]["preferred"] = "tie"
    rev["pairs"][1]["criteria"]["novelty"]["preferred"] = "tie"
    # Create a 3-cycle on H01 > H02 > H03 > H01 in grounding
    for row in fwd["pairs"]:
        ab = tuple(row["hypothesis_ids_forward"])
        if ab == ("H01", "H02"):
            row["criteria"]["grounding"]["preferred"] = "H01"
        elif ab == ("H02", "H03"):
            row["criteria"]["grounding"]["preferred"] = "H02"
        elif ab == ("H01", "H03"):
            row["criteria"]["grounding"]["preferred"] = "H03"

    agg_f = jc.aggregate_judge(fwd)
    audit = jc.audit_judge_integrity(fwd, rev, judge_agg=agg_f)
    assert audit["overall_flip_rate"] > 0.0
    assert audit["template_reason_rate"] == 0.0
    assert audit["per_criterion"]["grounding"]["n_3cycles"] >= 1
    assert "zero_order_flips_across_all_criteria" not in audit["flags"]
    assert "exact_weak_order_all_criteria" not in audit["flags"]
    assert "mechanical_template_reasons" not in audit["flags"]


def test_compare_with_results_includes_v5_adequacy_and_unwraps_judge_summary():
    fwd, rev = _make_tier_judge_passes(5)
    agg = jc.aggregate_judge(jc.reconcile_judgements(fwd, rev))
    # Verify aggregate_judge cleanly unwraps {"judge_summary": agg}
    unwrapped = jc.aggregate_judge({"judge_summary": agg})
    assert unwrapped["n_pairs"] == agg["n_pairs"]

    adequacy_levels = ["flawed", "indirect_animal", "indirect_human_proxy", "direct_partial", "direct_rigorous"]
    results = {}
    for idx, h in enumerate(sorted(agg["standings"])):
        results[h] = {
            "chain_state": 0.1 * idx,
            "I": 0.05 * idx,
            "feasibility": 0.5 + 0.1 * idx,
            "adequacy": adequacy_levels[idx],
            "novelty": "new_combination",
            "scope": "organ",
            "endpoint_clinical": "function" if idx >= 2 else "biomarker",
            "aspid": {
                "evidence": {"score": 0.3 + 0.1 * idx},
                "funding": {"score": 0.4 + 0.08 * idx},
                "frontier": {"score": 0.5 + 0.05 * idx},
            },
        }
    align = jc.compare_with_results(unwrapped, results)
    assert "adequacy_vs_testability" in align["component_alignment"]
    assert "testability_v5_composite_vs_testability" in align["component_alignment"]
    assert align["component_alignment"]["adequacy_vs_testability"]["spearman_rho"] is not None


def test_ground_discrimination_v4_accepts_verbatim_ellipsis_segments_and_rejects_ungrounded():
    exp = (
        "Randomize 60 participants to active treatment or matched sham control across 12 weeks. "
        "Include a reversed-polarity specificity arm to separate directional effects from nonspecific heating. "
        "Verify target engagement by measuring evoked conductance shift at week 2."
    )
    base_alt = {
        "control_span": (
            "Randomize 60 participants to active treatment or matched sham control... "
            "Include a reversed-polarity specificity arm to separate directional effects"
        ),
        "target_engagement_span": "Verify target engagement by measuring evoked conductance shift at week 2",
        "loophole": "",
        "loophole_ruled_out_why": "Reversed-polarity arm controls nonspecific heating under matched exposure.",
        "prediction_hypothesis": "Active directional arm beats both reversed-polarity and sham arms.",
        "prediction_alternative": "Active and reversed-polarity arms produce identical shifts.",
        "on_positive": "eliminated",
        "on_negative": "weakened",
        "discrimination_version": "v4",
    }
    ok = ground_discrimination_v4(base_alt, exp, null_inference_supported=True)
    assert ok["on_positive"] == "eliminated"
    assert ok["on_negative"] == "weakened"
    assert ok["control_span"] != ""

    # If either segment is fabricated (not verbatim in experiment_text), grounding must still fail
    bad_alt = {
        **base_alt,
        "control_span": (
            "Randomize 60 participants to active treatment or matched sham control... "
            "Include an unstated pharmacological blocker arm"
        ),
    }
    bad = ground_discrimination_v4(bad_alt, exp, null_inference_supported=True)
    assert bad["on_positive"] == "unchanged"
    assert bad["control_span"] == ""
    assert bad["discrimination_downgrade_reason"] == "ungrounded_control_span"
