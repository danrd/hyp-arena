"""Automated pytest regression suite for Echelon 1 of the HypArena calibration bench.

Verifies deterministic properties without LLM or network calls:
  - Strict scalar + ASPID rank monotonicity across 24 single-step degradations
    (including the reviewer's `population_or_model: confirmed -> insufficient` at `arms=0.25, delivery=insufficient`).
  - All 18 adversarial hack & preference checks (unbuilt dish vs ready RCT, 40 donor hearts,
    mouse jump < ex vivo < direct RCT, bare N=24 zero bonus, pilot placeholder, single-arm,
    pseudoreplication, safety flags, modality & arms ladders, ASPID admission rule).
  - Exhaustive 768-state (3072-transition) feasibility grid monotonicity.
  - Negative control (`v5_draft_buggy`) fails known bugs so the bench cannot silently go stale.
"""
from __future__ import annotations

from scripts.calibration import calibration_bench as cb


def test_echelon1_grid_strict_monotonicity():
    """Exhaustive 768-state Cartesian grid must have 0 violations for clean v5 and catch the draft bug."""
    res_clean = cb.run_suite_1c_grid(cb.VARIANTS["v5_fixed_threats"])
    assert res_clean["states"] == 768
    assert res_clean["transitions_checked"] == 3072
    assert res_clean["violations"] == 0, f"Grid violations: {res_clean['sample_violations']}"
    assert res_clean["range_r0"] == (0.1, 0.4)
    assert res_clean["range_r05"] == (0.3, 0.9)
    assert res_clean["range_r1"] == (0.4, 1.0)

    res_buggy = cb.run_suite_1c_grid(cb.VARIANTS["v5_draft_buggy"])
    assert res_buggy["violations"] > 0, "Negative control v5_draft_buggy must fail grid monotonicity"


def test_echelon1_monotonicity_and_adversarial_v5_production():
    """Production Method v5 (`hyparena.scoring.rules_v5` + `aspid_v3.rank_v5` + `threats.checklist_v5`
    + `v3_extra.feasibility_v5`) must pass 100% of Suite 1A (24/24) and Suite 1B (18/18)."""
    cb._disable_network_lookups()
    pool = cb.build_echelon1_adversarial_pool()

    cfg = cb.VARIANTS["v5.0_prod"]
    s1a = cb.run_suite_1a_monotonicity(cfg, pool)
    assert s1a["violations"] == [], f"Suite 1A violations: {s1a['violations']}"
    assert s1a["passed"] == s1a["checked"] == 24

    s1b = cb.run_suite_1b_adversarial(cfg, pool)
    failed = [c for c in s1b["checks"] if not c["pass"]]
    assert failed == [], f"Suite 1B failed checks: {failed}"
    assert s1b["passed"] == s1b["total"] == 18


def test_production_threats_v5_and_mcid_guard():
    """Verify production `threats.checklist_v5` separates low/some_concerns/high and
    `v3_extra.precision_diagnostic` blocks bare underpowered 12 vs 12 on MCID-catalog endpoints."""
    from hyparena.alternatives import threats
    from hyparena.card.models import HypothesisCard
    from hyparena.scoring import v3_extra

    cb._disable_network_lookups()
    pool = {c["id"]: c for c in cb.build_echelon1_adversarial_pool()}

    # 1. Thorough double-blind RCT -> low
    c_rct = HypothesisCard.model_validate(pool["S01_READY_ORAL_RCT"]["card"])
    ck_rct = threats.checklist_v5(c_rct, experiment_text=pool["S01_READY_ORAL_RCT"]["experiment_text"], arm_count=2)
    assert ck_rct["worst_domain_risk"] == "low"

    # 2. Single-arm trial without control -> high (violated)
    c_1a = HypothesisCard.model_validate(pool["S15_SINGLE_ARM"]["card"])
    ck_1a = threats.checklist_v5(c_1a, experiment_text=pool["S15_SINGLE_ARM"]["experiment_text"], arm_count=1)
    assert ck_1a["worst_domain_risk"] == "high"
    assert "control_allocation" in ck_1a["violated"]

    # 3. Bare 12 vs 12 on gait speed (MCID catalog, underpowered_for_typical) -> null_inference_supported is False
    c_n24 = HypothesisCard.model_validate(pool["S13_BARE_N24"]["card"])
    pr_n24 = v3_extra.precision_diagnostic(c_n24, experiment_text=pool["S13_BARE_N24"]["experiment_text"])
    assert pr_n24["tier"] == "mcid_catalog"
    assert pr_n24["precision_class"] == "underpowered_for_typical"
    assert pr_n24["null_inference_supported"] is False


def test_echelon1_negative_control_catches_known_risks():
    """Ensure the bench actually detects the reviewer monotonicity bug and threats constant-'high' bug."""
    cb._disable_network_lookups()
    pool = cb.build_echelon1_adversarial_pool()

    buggy = cb.VARIANTS["v5_draft_buggy"]
    s1b_buggy = cb.run_suite_1b_adversarial(buggy, pool)
    failed_names = {c["name"] for c in s1b_buggy["checks"] if not c["pass"]}
    assert "01_UNBUILT_DISH_LOSES_TO_READY_RCT" in failed_names
    assert "12_REVIEWER_MONOTONICITY_PAIR" in failed_names
    assert "16_THREATS_WDR_NOT_CONSTANT" in failed_names
    assert "17_ADEQUACY_ASPID_ADMISSION" in failed_names
