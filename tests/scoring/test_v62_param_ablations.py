"""Synthetic parameter ablation tests for the remaining open v6.2 parameters (`I.5`).

Verifies the exact behavioral curves of:
  1. `default_margin_smd` (delta ladder on zero-effect RCTs with literal 95% CIs);
  2. `premise_necessity` (`necessary` / `not_necessary` / `unknown` / absent) on background refutation;
  3. `presumed_disjoint` (`Statement("disjoint")`) vs strict `unknown` overlap on chain links and alternatives `I`;
  4. `weak_block_n_ratio` weak direct-plus blocking diagnostics;
  5. `SmoothConfig` accepted monotonicity defaults (`d_half=0.35`, `n_half=100`, `mde_half=0.65`, `indirect_side_cap=0.60`).
"""
from __future__ import annotations

import math

import pytest

from hyparena.card.models import Claim, ClaimVerification, Entity, EvidenceRecord, ProposedAlternative
from hyparena.normalization.group_topology import Statement
from hyparena.scoring import smooth_v62, v62_candidate
from scripts.validation.evidence_grid import make_base_card


def _ci_null_rct(pmid: str, n_total: int, hw: float, *, trial: str = "") -> EvidenceRecord:
    return EvidenceRecord(
        source="PubMed",
        record_id=pmid,
        title="Zero-effect RCT",
        year=2024,
        quote=f"SMD = 0.00 (95% CI -{hw} to {hw})",
        quote_role="finding",
        design="rct",
        comparison="between_groups",
        n_total=n_total,
        cohort_or_trial_id=trial,
        effect="no_effect",
        effect_class="none",
        effect_reported=f"SMD = 0.00 (95% CI -{hw} to {hw})",
        effect_numbers={
            "ci_low": str(-hw),
            "ci_high": str(hw),
            "ci_scale": "smd",
            "ci_orientation": "forward",
        },
        relation_to_claim="direct_contradiction",
        outcome_match="same",
        qualifiers_match={"intervention_match": "exact", "species": "yes", "population": "yes", "comparator": "yes"},
    )


def _all_given_readings(claim_id: str, *pmids: str) -> dict:
    return {
        claim_id: {
            pmid: {"fields": {k: {"state": "given"} for k in ("intervention", "outcome", "species", "population", "comparator")}}
            for pmid in pmids
        }
    }


def test_accepted_smooth_monotonicity_defaults_are_locked():
    """Owner decision (2027-01-01): monotonicity defaults are accepted; `default_margin_smd` stays open (`None`)."""
    cfg = smooth_v62.SmoothConfig()
    assert cfg.d_half == 0.35
    assert cfg.n_half == 100.0
    assert cfg.mde_half == 0.65
    assert cfg.indirect_side_cap == 0.60
    assert cfg.slot_prior == 0.0
    assert cfg.uncovered_half_width == 0.50
    assert cfg.alt_prior_a == 0.025
    assert cfg.alt_fallback_cap == 0.15
    assert cfg.default_margin_smd is None


@pytest.mark.parametrize("delta,n_pass,n_filter", [
    (0.50, 60, 70),
    (0.40, 90, 100),
    (0.30, 170, 180),
    (0.25, 240, 250),
])
def test_delta_ladder_exact_ci_exclusion_threshold(delta: float, n_pass: int, n_filter: int):
    """For SMD=0.00 two-arm RCT (95% CI +-1.96*sqrt(4/N)), gate flips strictly when upper < delta."""
    card = make_base_card()
    hw_pass = round(1.96 * math.sqrt(4.0 / n_pass), 4)
    hw_filt = round(1.96 * math.sqrt(4.0 / n_filter), 4)
    r_pass = _ci_null_rct(f"PMID:91{n_pass}", n_pass, hw_pass, trial=f"NCT00091{n_pass}")
    r_filt = _ci_null_rct(f"PMID:91{n_filter}", n_filter, hw_filt, trial=f"NCT00091{n_filter}")

    cfg = smooth_v62.SmoothConfig(default_margin_smd=delta)
    out_pass = v62_candidate.evaluate_candidate(
        card, [ClaimVerification(id="c1", counterevidence=[r_pass])],
        readings=_all_given_readings("c1", r_pass.record_id), cfg=cfg,
    )
    out_filt = v62_candidate.evaluate_candidate(
        card, [ClaimVerification(id="c1", counterevidence=[r_filt])],
        readings=_all_given_readings("c1", r_filt.record_id), cfg=cfg,
    )
    assert out_pass.gate == "pass"
    assert out_filt.gate == "filtered" and out_filt.gate_reason == "refuted_chain"
    assert "default_margin_used:c1" in out_filt.warnings


@pytest.mark.parametrize("pn,expected_gate,expected_reason,expect_undecided", [
    ("necessary", "filtered", "refuted_background", False),
    ("not_necessary", "pass", "", False),
    ("unknown", "pass", "", True),
    (None, "pass", "", True),
])
def test_background_premise_necessity_modes(pn, expected_gate, expected_reason, expect_undecided):
    """Background exclusion fires only when `premise_necessity == 'necessary'` with verbatim span."""
    card = make_base_card()
    bg_claim = Claim(
        id="c0",
        subject=Entity(label="velutrin", type="intervention"),
        relation="activates",
        object=Entity(label="TargetT", type="pathway"),
        role="premise",
        part="premise",
        source_span="velutrin activates TargetT",
    )
    if pn is not None:
        bg_claim.qualifiers = {"premise_necessity": pn, "premise_necessity_span": "velutrin activates TargetT"}
    card.claims = [bg_claim, *card.claims]

    rec = _ci_null_rct("PMID:92001", 700, 0.15, trial="NCT00092001")
    res = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c0", counterevidence=[rec]), ClaimVerification(id="c1")],
        readings=_all_given_readings("c0", rec.record_id),
        cfg=smooth_v62.SmoothConfig(default_margin_smd=0.30),
    )
    assert res.gate == expected_gate
    assert res.gate_reason == expected_reason
    assert ("exclusion_undecided:c0" in res.warnings) is expect_undecided


def test_presumed_disjoint_vs_strict_unknown_overlap_on_chain_and_alternatives():
    """Confirming pairwise `disjoint` collapses overlap dispersion and widens weight sums monotonically."""
    card = make_base_card()
    card.proposed_alternatives = [
        ProposedAlternative(
            id="alt1",
            subject=Entity(label="AltPath", type="pathway"),
            relation="improves_healthspan_in",
            object=Entity(label="walking speed", type="outcome"),
            on_positive="eliminated",
            on_negative="unchanged",
        )
    ]

    def _pos(pmid: str, trial: str) -> EvidenceRecord:
        return EvidenceRecord(
            source="PubMed",
            record_id=pmid,
            title="Positive RCT",
            year=2024,
            quote="SMD = 0.45",
            quote_role="finding",
            design="rct",
            comparison="between_groups",
            n_total=120,
            cohort_or_trial_id=trial,
            effect="increase",
            effect_class="medium",
            effect_reported="SMD = 0.45",
            relation_to_claim="direct_support",
            outcome_match="same",
            qualifiers_match={"intervention_match": "exact", "species": "yes", "population": "yes", "comparator": "yes"},
        )

    c_recs = [_pos("PMID:93001", "NCT00093001"), _pos("PMID:93002", "NCT00093002")]
    a_recs = [_pos("PMID:93003", "NCT00093003"), _pos("PMID:93004", "NCT00093004")]

    strict = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", evidence=c_recs)],
        alt_verifications={"alt1": ClaimVerification(id="alt1", evidence=a_recs)},
    )
    disjoint = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", evidence=c_recs)],
        alt_verifications={"alt1": ClaimVerification(id="alt1", evidence=a_recs)},
        statements=(
            Statement(a="PMID:93001", b="PMID:93002", state="disjoint", source_ref="ablation"),
            Statement(a="PMID:93003", b="PMID:93004", state="disjoint", source_ref="ablation"),
        ),
    )

    assert strict.links["c1"]["u_overlap"] > 0.0
    assert disjoint.links["c1"]["u_overlap"] == 0.0
    assert disjoint.links["c1"]["F_lo"] > strict.links["c1"]["F_lo"]
    assert disjoint.axes["I"].hi - disjoint.axes["I"].lo < strict.axes["I"].hi - strict.axes["I"].lo
    assert disjoint.uncertainty_summary["u_dispersion"] < strict.uncertainty_summary["u_dispersion"]


def test_weak_direct_plus_blocks_exclusion_but_emits_weak_block_warning():
    """A tiny direct plus (N=15 vs null N=400) blocks exclusion per I.1, flags `weak_direct_plus_block`,
    and raises dispersion uncertainty."""
    card = make_base_card()
    null_big = _ci_null_rct("PMID:94001", 400, 0.15, trial="NCT00094001")
    plus_small = EvidenceRecord(
        source="PubMed",
        record_id="PMID:94002",
        title="Small positive RCT",
        year=2024,
        quote="SMD = 0.50",
        quote_role="finding",
        design="rct",
        comparison="between_groups",
        n_total=15,
        cohort_or_trial_id="NCT00094002",
        effect="increase",
        effect_class="medium",
        effect_reported="SMD = 0.50",
        relation_to_claim="direct_support",
        outcome_match="same",
        qualifiers_match={"intervention_match": "exact", "species": "yes", "population": "yes", "comparator": "yes"},
    )
    res = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", evidence=[plus_small], counterevidence=[null_big])],
        readings=_all_given_readings("c1", "PMID:94001", "PMID:94002"),
        statements=(Statement(a="PMID:94001", b="PMID:94002", state="disjoint", source_ref="ablation"),),
        cfg=smooth_v62.SmoothConfig(default_margin_smd=0.30, weak_block_n_ratio=0.10),
    )
    assert res.gate == "pass"
    assert "blocked_by_direct_plus:c1" in res.warnings
    assert "weak_direct_plus_block:c1" in res.warnings
    assert res.axes["chain_state"].u_dispersion >= 0.80


def test_lof_knockdown_inversion_admits_support_without_false_flip_on_rescue_or_control():
    """Loss-of-function perturbation of claim subject flips expected literal direction of object,
    while rescue/exogenous focal arms and 'vs absence/inhibition' controls are never inverted."""
    from hyparena.scoring import applicability

    c_prom = Claim(
        id="c1",
        subject=Entity(label="PNPLA2", type="pathway"),
        relation="promotes",
        object=Entity(label="beta-hydroxybutyrate", type="biomarker"),
        role="mechanism",
        link="pathway",
        part="chain",
    )
    c_supp = Claim(
        id="c2",
        subject=Entity(label="HMGB1", type="pathway"),
        relation="suppresses",
        object=Entity(label="Rac1 activation", type="biomarker"),
        role="mechanism",
        link="pathway",
        part="chain",
    )
    c_already_lof = Claim(
        id="c3",
        subject=Entity(label="PAI-1 inhibition", type="intervention"),
        relation="promotes",
        object=Entity(label="fibroblast apoptosis", type="outcome"),
        role="outcome",
        link="outcome",
        part="chain",
    )

    def _rec(pmid: str, eff: str, contrast: str, quote: str, rel: str = "direct_support") -> EvidenceRecord:
        return EvidenceRecord(
            source="PubMed",
            record_id=pmid,
            title="Study",
            year=2024,
            quote=quote,
            quote_role="finding",
            actual_contrast=contrast,
            design="cells",
            comparison="between_groups",
            n_total=24,
            effect=eff,
            effect_class="medium",
            relation_to_claim=rel,
            outcome_match="same",
            qualifiers_match={"intervention_match": "exact", "species": "yes", "population": "yes", "comparator": "yes"},
        )

    # 1. PNPLA2 knockdown decreases BHB -> valid direct_support for "PNPLA2 promotes BHB"
    r_kd = _rec("PMID:95001", "decrease", "PNPLA2 knockdown vs control", "PNPLA2 knockdown caused a decline in BHB.")
    assert applicability.effective_expected_direction(r_kd, c_prom, "increase") == "decrease"
    out_kd = applicability.Checks().apply(ClaimVerification(id="c1", evidence=[r_kd]), c_prom, "increase")
    assert len(out_kd.evidence) == 1

    # 2. HMGB1 knockdown increases Rac1 -> valid direct_support for "HMGB1 suppresses Rac1"
    r_hkd = _rec("PMID:95002", "increase", "HMGB1 knockdown vs control", "Knockdown of HMGB1 enhanced Rac1 activation.")
    assert applicability.effective_expected_direction(r_hkd, c_supp, "decrease") == "increase"
    out_hkd = applicability.Checks().apply(ClaimVerification(id="c2", evidence=[r_hkd]), c_supp, "decrease")
    assert len(out_hkd.evidence) == 1

    # 3. Exogenous rescue in KO background -> NOT inverted ("increase" stays expected)
    r_res = _rec("PMID:95003", "increase", "exogenous BHB vs untreated in BDH1 KO mice", "Exogenous BHB restored signaling in BDH1 KO mice.")
    assert applicability.effective_expected_direction(r_res, c_prom, "increase") == "increase"
    out_res = applicability.Checks().apply(ClaimVerification(id="c1", evidence=[r_res]), c_prom, "increase")
    assert len(out_res.evidence) == 1

    # 4. Control arm naming "vs absence/inhibition" -> NOT inverted
    r_ctrl = _rec("PMID:95004", "increase", "uPAR presence vs absence/inhibition", "uPAR mediates efferocytosis.")
    assert applicability.effective_expected_direction(r_ctrl, c_prom, "increase") == "increase"

    # 5. Claim subject ALREADY LOF ("PAI-1 inhibition") -> NOT double-inverted, genuine sign_conflict still caught
    r_bad = _rec("PMID:95005", "increase", "PAI-1 siRNA vs control", "Knocking down PAI-1 increased apoptosis.", rel="direct_contradiction")
    assert applicability.effective_expected_direction(r_bad, c_already_lof, "increase") == "increase"
    ck_bad = applicability.Checks()
    out_bad = ck_bad.apply(ClaimVerification(id="c3", counterevidence=[r_bad]), c_already_lof, "increase")
    assert len(out_bad.counterevidence) == 0
    assert any(e["reason"] == "sign_conflict" for e in ck_bad.trace)

    # 6. Smooth path agrees with applicability.Checks on both LOF support and genuine sign_conflict
    w_kd = smooth_v62.record_weight_smooth(r_kd, c_prom, against=False, cfg=smooth_v62.SmoothConfig())
    assert w_kd["mu"] > 0 and "sign_conflict" not in w_kd["reasons"]
    w_bad = smooth_v62.record_weight_smooth(r_bad, c_already_lof, against=True, cfg=smooth_v62.SmoothConfig())
    assert w_bad["mu"] == 0.0 and "sign_conflict" in w_bad["reasons"]

