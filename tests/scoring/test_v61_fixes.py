"""Regression tests for Method v6.1 fixes derived from the v5-vs-v9 Sol pilot:
1. Symmetric `related` counterevidence weighting (0.5x adjacent, never firing hard `gate='filtered'`).
2. D6 background premise-framing loophole (`c0 -> c2` routing of prior null/harmful clinical RCTs).
3. Non-interventional human cohort adequacy/threat branch (`human_observational`), preserving `flawed`
   for uncontrolled interventional studies.
"""
from __future__ import annotations

from hyparena.alternatives import threats
from hyparena.card.models import (
    Claim,
    ClaimVerification,
    DecisiveExperiment,
    Entity,
    EvidenceRecord,
    HypothesisCard,
    Intervention,
    Outcome,
    Pico,
    Population,
)
from hyparena.scoring import rules_v5


def _base_interventional_card(drug: str = "ivabradine", condition: str = "heart failure with preserved ejection fraction") -> HypothesisCard:
    return HypothesisCard(
        id="V61-INT",
        raw_id="V61-INT",
        hypothesis_type="interventional",
        claim_plain=f"In older adults with {condition}, {drug} improves exercise tolerance.",
        pico=Pico(
            population=Population(
                taxon="NCBITaxon:9606",
                label=f"older adults with {condition}",
                condition=condition,
                age_at_start="65 to 80 years",
                span=f"older adults with {condition}",
            ),
            intervention=[Intervention(type="compound", label=drug, route="oral", span=drug)],
            outcome=Outcome(endpoint="healthspan", metric="peak VO2", direction="increase", span="improves exercise tolerance"),
        ),
        claims=[
            Claim(
                id="c0",
                subject=Entity(label=f"{drug} in {condition}"),
                relation="other",
                object=Entity(label="prior trials"),
                qualifiers={"species": "human"},
                role="premise",
                part="premise",
                chain_role="background",
                chain_roles=["background"],
                required_for_balance=False,
                source_span="Prior trials failed",
            ),
            Claim(
                id="c1",
                subject=Entity(label=drug),
                relation="improves_healthspan_in",
                object=Entity(label="human"),
                qualifiers={"species": "human", "measure": "peak VO2"},
                role="outcome",
                link="outcome",
                primary=True,
                part="chain",
                chain_role="outcome",
                chain_roles=["outcome", "novel_contribution"],
                required_for_balance=True,
                source_span=f"{drug} improves exercise tolerance",
            ),
        ],
        decisive_experiment=DecisiveExperiment(
            system="human",
            endpoint="healthspan",
            design="rct",
            control="placebo",
            duration_class="months",
            duration="12 weeks",
            n_planned=120,
            primary_outcome="peak VO2",
            primary_outcomes=["peak VO2 at 12 weeks"],
            blinding="double_blind",
            randomization="randomized",
            tested_scope="direct",
            precision_status="stated_for_contrast",
            precision_basis="n=120 gives 80% power for 1.5 mL/kg/min difference (SD 2.9)",
            span="Randomized double-blind placebo-controlled crossover RCT (n=120) measuring peak VO2 at 12 weeks.",
        ),
    )


def _rct_rec(pmid: str, quote: str, *, contrast: str, effect_class: str = "none", n_total: int = 171, rel: str = "direct_support") -> EvidenceRecord:
    return EvidenceRecord(
        record_id=f"PMID:{pmid}",
        source="PubMed",
        species="human",
        design="rct",
        comparison="between_groups",
        n_total=n_total,
        quote=quote,
        quote_role="finding",
        effect_class=effect_class,
        relation_to_claim=rel,
        actual_contrast=contrast,
        actual_outcome="peak VO2 and filling pressure",
        outcome_match="same",
        qualifiers_match={"species": "yes", "population": "yes", "intervention_match": "exact"},
    )


def test_symmetric_related_counterevidence_lowers_chain_state_without_firing_hard_gate():
    card = _base_interventional_card()
    related_ce = _rct_rec(
        "99000001",
        "No significant improvement in walking or VO2 peak was observed versus placebo.",
        contrast="ivabradine vs placebo",
        effect_class="none",
        n_total=300,
        rel="related",
    )
    cv_none = [ClaimVerification(id="c0", evidence=[]), ClaimVerification(id="c1", evidence=[], counterevidence=[])]
    cv_rel_ce = [ClaimVerification(id="c0", evidence=[]), ClaimVerification(id="c1", evidence=[], counterevidence=[related_ce])]

    r0 = rules_v5.evaluate(card, cv_none)
    r1 = rules_v5.evaluate(card, cv_rel_ce)
    assert r1.gate == "pass", "related counterevidence must never fire hard refutation gate"
    assert r1.chain_state < r0.chain_state, "intact-organism related counterevidence must lower chain_state"


def test_d6_routes_background_null_and_harmful_rcts_to_outcome_counterevidence():
    card = _base_interventional_card()
    pos_small = _rct_rec(
        "23916925",
        "Ivabradine significantly improved exercise capacity compared with baseline.",
        contrast="ivabradine vs placebo x 7 days in HFpEF",
        effect_class="medium",
        n_total=61,
        rel="related",
    )
    edify_null = _rct_rec(
        "28462519",
        "No evidence of improvement was found in any of the three co-primary endpoints.",
        contrast="Ivabradine up to 7.5 mg BID vs placebo x 8 months in HFpEF (EDIFY)",
        effect_class="none",
        n_total=171,
        rel="direct_support",
    )
    pal_harm = _rct_rec(
        "26338956",
        "Ivabradine compared with placebo significantly worsened the change in peak VO2 in the HFpEF cohort.",
        contrast="Ivabradine 7.5 mg BID vs placebo x 2 weeks crossover in HFpEF",
        effect_class="large",
        n_total=22,
        rel="direct_support",
    )
    r_no_bg = rules_v5.evaluate(card, [ClaimVerification(id="c0", evidence=[]), ClaimVerification(id="c1", evidence=[pos_small])])
    r_with_bg = rules_v5.evaluate(
        card,
        [ClaimVerification(id="c0", evidence=[edify_null, pal_harm]), ClaimVerification(id="c1", evidence=[pos_small])],
    )
    assert r_with_bg.gate == "pass"
    assert sorted(r_with_bg.routed_contradicting_alt_pmids.get("background_null", [])) == ["26338956", "28462519"]
    assert r_with_bg.chain_state < r_no_bg.chain_state


def test_d6_does_not_falsely_route_active_comparator_healthy_baseline_or_other_drug():
    # 1. Active comparator equivalence (Amiloride vs HCTZ): not a placebo/sham failure
    card_htn = _base_interventional_card(drug="amiloride", condition="low-renin hypertension")
    active_eq = _rct_rec(
        "26489809",
        "The mean reduction in home systolic blood pressure during 24 weeks did not differ significantly between amiloride and hydrochlorothiazide.",
        contrast="Amiloride 10-20 mg vs HCTZ 25-50 mg in hypertension",
        effect_class="medium",
        n_total=399,
        rel="direct_support",
    )
    r_htn = rules_v5.evaluate(card_htn, [ClaimVerification(id="c0", evidence=[active_eq]), ClaimVerification(id="c1", evidence=[])])
    assert "background_null" not in r_htn.routed_contradicting_alt_pmids

    # 2. Uninjured healthy forearm baseline control for an ischemia-reperfusion claim
    card_ir = _base_interventional_card(drug="rotigaptide", condition="forearm ischemia-reperfusion injury")
    healthy_null = _rct_rec(
        "18789901",
        "Augmentation of connexin 43 communication has no effect on basal vascular tone in healthy human forearms.",
        contrast="Intra-brachial rotigaptide vs placebo in uninjured healthy forearms",
        effect_class="none",
        n_total=24,
        rel="direct_support",
    )
    r_ir = rules_v5.evaluate(card_ir, [ClaimVerification(id="c0", evidence=[healthy_null]), ClaimVerification(id="c1", evidence=[])])
    assert "background_null" not in r_ir.routed_contradicting_alt_pmids

    # 3. Unrelated drug name ("riluzole" vs "azetukalner")
    card_als = _base_interventional_card(drug="azetukalner", condition="amyotrophic lateral sclerosis")
    other_drug = _rct_rec(
        "29672831",
        "No effects of riluzole on excitability testing were observed versus placebo.",
        contrast="Single-dose riluzole vs placebo in ALS",
        effect_class="none",
        n_total=18,
        rel="direct_support",
    )
    r_als = rules_v5.evaluate(card_als, [ClaimVerification(id="c0", evidence=[other_drug]), ClaimVerification(id="c1", evidence=[])])
    assert "background_null" not in r_als.routed_contradicting_alt_pmids


def test_non_interventional_human_cohort_branch_vs_uncontrolled_interventional():
    # Prospective observational biomarker cohort -> direct_partial (NOT flawed), capped below RCT direct_rigorous
    obs_card = HypothesisCard(
        id="V61-OBS",
        raw_id="V61-OBS",
        hypothesis_type="biomarker",
        claim_plain="In older adults with diabetes, blunted baseline cutaneous electrical response predicts incident neuropathy over 24 months.",
        pico=Pico(
            population=Population(taxon="NCBITaxon:9606", label="older adults with diabetes", span="older adults with diabetes"),
            intervention=[Intervention(type="other", label="baseline cutaneous bioelectric response", span="cutaneous electrical response")],
            outcome=Outcome(endpoint="disease", metric="incident neuropathy", direction="increase", span="incident neuropathy"),
        ),
        claims=[
            Claim(
                id="c1",
                subject=Entity(label="blunted cutaneous response"),
                relation="other",
                object=Entity(label="incident neuropathy"),
                qualifiers={"species": "human"},
                role="outcome",
                link="outcome",
                part="chain",
                chain_role="outcome",
                chain_roles=["outcome", "novel_contribution"],
                source_span="blunted baseline cutaneous electrical response predicts incident neuropathy",
            )
        ],
        decisive_experiment=DecisiveExperiment(
            system="human",
            endpoint="biomarker",
            design="observational",
            control="none",
            duration_class="months",
            duration="24 months",
            n_planned=240,
            primary_outcome="incident neuropathy at 24 months",
            primary_outcomes=["incident neuropathy at 24 months"],
            blinding="assessor_blind",
            tested_scope="direct",
            precision_status="stated_for_contrast",
            precision_basis="n=240 gives 80% power for HR=2.0 in multivariable Cox model adjusted for HbA1c and age",
            span="Prospective longitudinal cohort of 240 older adults followed 24 months with blinded neuropathy adjudication and multivariable adjustment for confounders.",
        ),
    )
    assert threats.is_non_interventional_human_cohort(obs_card)
    r_obs = rules_v5.evaluate(obs_card, [ClaimVerification(id="c1", evidence=[])])
    assert r_obs.adequacy == "direct_partial"
    assert "observational_non_randomized_design" in r_obs.adequacy_reasons
    assert r_obs.checklist["system"] == "human_observational"

    # Cross-sectional observational cohort with zero confounding control -> STILL flawed
    cs_card = obs_card.model_copy(deep=True)
    cs_card.decisive_experiment.span = "Cross-sectional survey of 240 older adults measuring electrical response and neuropathy at a single visit."
    cs_card.decisive_experiment.precision_basis = "n=240 gives 80% power"
    r_cs = rules_v5.evaluate(cs_card, [ClaimVerification(id="c1", evidence=[])])
    assert r_cs.adequacy == "flawed"
    assert any("confounding_design" in x for x in r_cs.adequacy_reasons)

    # Uncontrolled INTERVENTIONAL study (hypothesis_type="interventional", design="observational") -> MUST stay flawed
    int_uncontrolled = _base_interventional_card()
    int_uncontrolled.decisive_experiment.design = "observational"
    int_uncontrolled.decisive_experiment.control = "none"
    int_uncontrolled.decisive_experiment.randomization = "non_randomized"
    assert not threats.is_non_interventional_human_cohort(int_uncontrolled)
    r_int = rules_v5.evaluate(int_uncontrolled, [ClaimVerification(id="c0", evidence=[]), ClaimVerification(id="c1", evidence=[])])
    assert r_int.adequacy == "flawed"
    assert "no_control_arm" in r_int.adequacy_reasons
