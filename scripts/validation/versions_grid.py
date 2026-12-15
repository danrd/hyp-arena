"""Synthetic single-field edit & evolution-rules grid for Stage 10 (`rules_v5` + `evolution_rules`): answers known by construction.

Builds 164 controlled (parent, child) hypothesis version pairs using invented compounds:
  1. Single-field controlled edits (140 pairs = 7 archetypes x 20 edits):
       - 8 improving edits  -> target v5 axis strictly increases (`up`)
       - 8 degrading edits  -> target v5 axis strictly decreases (`down`)
       - 4 cosmetic edits   -> all v5 axes (`chain_state`, `I`, `adequacy`, `feasibility`, `gate`) strictly unchanged (`same`)
  2. Evolution-rules trap pairs (24 pairs = 4 archetypes x 6 rule scenarios):
       - Rule 1 violation: contradicting paper dropped without re-reading in child
       - Rule 3 violation (strict mode `tune`): supported link altered/dropped
       - Rule 3 free mode (`free`): same link edit allowed without violation
       - Rule 4 violation: scope raised to `hallmark` purely by rewriting a claim
       - Rule 5 warning: same paper's context silently lifted from `adjacent` to `exact`
       - Rule 6 violation vs clean: new link with PubMed count >= 5 (violated) vs < 5 (clean)

Usage:
    python -m scripts.validation.versions_grid build --out grid.json
    python -m scripts.validation.versions_grid evaluate grid.json --out baseline_v5.json
    python -m scripts.validation.versions_grid score grid.json baseline_v5.json
"""
from __future__ import annotations

import argparse
import collections
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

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
    ProposedAlternative,
)
from hyparena.evolution import evolution_rules
from hyparena.scoring import rules_v5
from hyparena.tools import compounds

ADEQUACY_RANK = {lvl: i for i, lvl in enumerate(rules_v5.ADEQUACY_LEVELS)}

ARCHETYPES = (
    {"id": "A1_human_rct", "drug": "velutrin", "alt_drug": "caldorin", "species": "human", "system": "human",
     "endpoint": "healthspan", "measure": "walking speed", "duration": "months", "n": 160, "unit": "participant"},
    {"id": "A2_human_biomarker", "drug": "bravoxin", "alt_drug": "fenoril", "species": "human", "system": "human",
     "endpoint": "healthspan", "measure": "grip strength", "duration": "years", "n": 200, "unit": "participant"},
    {"id": "A3_human_cognitive", "drug": "trelavin", "alt_drug": "solvantin", "species": "human", "system": "human",
     "endpoint": "healthspan", "measure": "memory score", "duration": "months", "n": 180, "unit": "participant"},
    {"id": "A4_mouse_lifespan", "drug": "kestrelin", "alt_drug": "orvadin", "species": "mouse", "system": "mouse",
     "endpoint": "lifespan", "measure": "median lifespan", "duration": "years", "n": 120, "unit": "mouse"},
    {"id": "A5_mouse_healthspan", "drug": "mirexil", "alt_drug": "pelafin", "species": "mouse", "system": "mouse",
     "endpoint": "healthspan", "measure": "grip strength", "duration": "months", "n": 80, "unit": "mouse"},
    {"id": "A6_rat_function", "drug": "zolviran", "alt_drug": "dravelin", "species": "rat", "system": "rat",
     "endpoint": "healthspan", "measure": "running endurance", "duration": "months", "n": 64, "unit": "rat"},
    {"id": "A7_human_frailty", "drug": "calmidol", "alt_drug": "lorvatrin", "species": "human", "system": "human",
     "endpoint": "healthspan", "measure": "SPPB score", "duration": "months", "n": 140, "unit": "participant"},
)


def _make_impl(readiness: float = 0.5) -> dict[str, Any]:
    status = "confirmed" if readiness >= 1.0 else ("partial" if readiness >= 0.5 else "insufficient")
    return {
        "overall_evidence_status": status,
        "min_readiness_score": readiness,
        "component_checks": [
            {
                "component": "intervention_delivery",
                "evidence_status": status,
                "readiness_score": readiness,
                "quote": f"Synthetic verified readiness ({status}).",
            }
        ],
    }


def _make_evidence_rec(
    pmid: str,
    drug: str,
    *,
    design: str = "observational",
    species: str = "human",
    n_total: int = 120,
    effect: str = "increase",
    relation: str = "direct_support",
    population_match: str = "yes",
    endpoint: str = "healthspan",
) -> dict[str, Any]:
    return EvidenceRecord(
        source="PubMed",
        record_id=f"PMID:{pmid}",
        epistemic_type="A_text",
        lab_or_cohort=f"LAB-{pmid}",
        species=species,
        quote=f"In a controlled study (n={n_total}), {drug} improved the primary outcome (d = 0.55).",
        quote_role="finding",
        endpoint=endpoint,
        effect=effect,
        qualifiers_match={
            "intervention_match": "exact",
            "species_match": "yes",
            "population_match": population_match,
        },
        design=design,
        n_total=n_total,
        comparison="between_groups",
        effect_reported="d = 0.55",
        effect_class="medium",
        effect_d=0.55,
        effect_d_kind="smd",
        outcome_match="same",
        relation_to_claim=relation,
    ).model_dump()


def _make_base_bundle(arch: dict[str, Any]) -> dict[str, Any]:
    """Create a well-formed, clean Method v5 base (card, verifications, alt_verifications, implementation)."""
    drug = arch["drug"]
    sp = arch["species"]
    sys = arch["system"]
    ep = arch["endpoint"]
    meas = arch["measure"]
    dur = arch["duration"]
    n = arch["n"]
    unit = arch["unit"]
    is_human = sp == "human"

    rel_out = "extends_lifespan_in" if ep == "lifespan" else "improves_healthspan_in"
    taxon = "NCBITaxon:9606" if is_human else ("NCBITaxon:10090" if sp == "mouse" else "NCBITaxon:10116")
    pop_label = "older adults" if is_human else f"aged {sp}"
    exp_span = (
        f"Randomized double-blind placebo-controlled {dur} study in {pop_label} (n={n}, {n // 2} per arm, "
        f"80% power to detect MCID) comparing {drug} against matched placebo on {meas}; "
        f"outcome assessors blinded, independent {unit} units, with target engagement confirmed by assay."
    )

    card = HypothesisCard(
        id=f"VER-{arch['id']}",
        raw_id=f"VER-{arch['id']}",
        hypothesis_type="interventional",
        claim_plain=f"{drug} improves {meas} in {pop_label}.",
        declared_novelty=f"First controlled test of {drug} for {meas} in {pop_label}.",
        pico=Pico(
            population=Population(
                taxon=taxon,
                label=pop_label,
                condition="age-related functional decline" if is_human else "normal ageing",
                age_at_start="65 years or older" if is_human else "18 months",
                span=pop_label,
            ),
            intervention=[
                Intervention(type="compound", label=drug, regimen="100 mg daily", route="oral", span=drug)
            ],
            outcome=Outcome(endpoint=ep, metric=meas, direction="increase", span=f"improves {meas}"),
        ),
        claims=[
            Claim(
                id="c1",
                subject=Entity(label=drug),
                relation="activates",
                object=Entity(label="cellular repair pathway"),
                role="mechanism",
                link="step",
                primary=False,
                stated_as="claimed",
                part="chain",
                level="cell",
                chain_role="mechanism",
                chain_roles=["mechanism"],
                source_span=f"{drug} activates cellular repair pathway",
            ),
            Claim(
                id="c2",
                subject=Entity(label=drug),
                relation=rel_out,
                object=Entity(label=sp),
                qualifiers={"species": sp, "measure": meas},
                role="outcome",
                link="outcome",
                primary=True,
                stated_as="claimed",
                part="chain",
                level="organism",
                chain_role="outcome",
                chain_roles=["outcome", "novel_contribution"],
                required_for_balance=True,
                source_span=f"{drug} improves {meas} in {pop_label}",
            ),
        ],
        decisive_experiment=DecisiveExperiment(
            system=sys,
            endpoint=ep,
            design="rct",
            control="placebo",
            duration_class=dur,
            duration=f"12 {dur}",
            n_planned=n,
            primary_outcome=meas,
            primary_outcomes=[f"{meas} at 12 {dur}"],
            arms=[f"{drug} 100 mg daily", "matched placebo"],
            experimental_unit=unit,
            n_per_contrast=str(n // 2),
            precision_basis="80% power for prespecified MCID",
            precision_status="stated_for_contrast",
            tested_scope="direct",
            blinding="double_blind",
            randomization="randomized",
            span=exp_span,
            decisive_contrast_span=f"comparing {drug} against matched placebo on {meas}",
            target_engagement_span="target engagement confirmed by assay",
        ),
        proposed_alternatives=[
            ProposedAlternative(
                id="alt1",
                subject=Entity(label="caloric intake reduction"),
                relation="improves_healthspan_in",
                object=Entity(label=sp),
                rationale="Reduced food intake explains the observed functional gain.",
                alt_kind="positive_confounder",
                control_span=f"comparing {drug} against matched placebo",
                target_engagement_span="target engagement confirmed by assay",
                on_positive="eliminated",
                on_negative="unchanged",
            ),
            ProposedAlternative(
                id="alt2",
                subject=Entity(label="circadian activity shift"),
                relation="improves_healthspan_in",
                object=Entity(label=sp),
                rationale="Altered daily activity rhythm could mimic functional benefit.",
                alt_kind="positive_confounder",
                control_span="",
                target_engagement_span="",
                on_positive="unchanged",
                on_negative="unchanged",
            ),
        ],
    )

    ver_claims = [
        ClaimVerification(
            id="c1",
            evidence=[
                EvidenceRecord.model_validate(
                    _make_evidence_rec("880001", drug, design="animal", species="mouse", n_total=60, endpoint="mechanism")
                )
            ],
            counterevidence=[],
        ).model_dump(),
        ClaimVerification(
            id="c2",
            evidence=[
                EvidenceRecord.model_validate(
                    _make_evidence_rec("880002", drug, design="observational", species=sp, n_total=90, endpoint=ep)
                )
            ],
            counterevidence=[],
        ).model_dump(),
    ]

    alt_vers = {
        "alt1": ClaimVerification(
            id="alt1",
            evidence=[
                EvidenceRecord.model_validate(
                    _make_evidence_rec("880101", "caloric intake reduction", design="rct", species=sp, n_total=150, endpoint=ep)
                )
            ],
            counterevidence=[],
        ).model_dump(),
        "alt2": ClaimVerification(
            id="alt2",
            evidence=[
                EvidenceRecord.model_validate(
                    _make_evidence_rec("880102", "circadian activity shift", design="rct", species=sp, n_total=150, endpoint=ep)
                )
            ],
            counterevidence=[],
        ).model_dump(),
    }

    return {
        "card": card.model_dump(),
        "verifications": ver_claims,
        "alt_verifications": alt_vers,
        "implementation": _make_impl(0.5),
    }


def _apply_edit(base: dict[str, Any], arch: dict[str, Any], edit_name: str) -> tuple[dict[str, Any], dict[str, Any], str, str, str]:
    """Return `(parent_bundle, child_bundle, edit_kind, target_axis, expected_dir)`."""
    parent = copy.deepcopy(base)
    child = copy.deepcopy(base)
    drug = arch["drug"]
    alt_drug = arch["alt_drug"]
    sp = arch["species"]
    ep = arch["endpoint"]
    meas = arch["measure"]

    # ---------------- IMPROVING EDITS (8) ----------------
    if edit_name == "add_placebo_control":
        # Start from uncontrolled single-arm parent -> add randomized placebo control
        parent["card"]["decisive_experiment"]["design"] = "single_arm"
        parent["card"]["decisive_experiment"]["control"] = "none"
        parent["card"]["decisive_experiment"]["randomization"] = "non_randomized"
        parent["card"]["decisive_experiment"]["arms"] = [f"{drug} 100 mg daily"]
        parent["card"]["decisive_experiment"]["span"] = f"Single-arm uncontrolled study of {drug} measuring {meas}."
        return parent, child, "improving", "adequacy", "up"

    if edit_name == "add_blinding":
        # Start from open-label usual-care human/functional design -> double-blind placebo
        parent["card"]["decisive_experiment"]["system"] = "human"
        parent["card"]["decisive_experiment"]["endpoint"] = "healthspan"
        parent["card"]["decisive_experiment"]["blinding"] = "open_label"
        parent["card"]["decisive_experiment"]["control"] = "usual_care"
        parent["card"]["decisive_experiment"]["span"] = f"Open-label randomized trial of {drug} vs usual care on {meas}."
        child["card"]["decisive_experiment"]["system"] = "human"
        child["card"]["decisive_experiment"]["endpoint"] = "healthspan"
        child["card"]["decisive_experiment"]["blinding"] = "double_blind"
        child["card"]["decisive_experiment"]["control"] = "placebo"
        return parent, child, "improving", "adequacy", "up"

    if edit_name == "add_mde_power":
        # Start from missing power/MDE -> powered protocol_target (direct_partial -> direct_rigorous)
        parent["card"]["decisive_experiment"]["precision_basis"] = ""
        parent["card"]["decisive_experiment"]["precision_status"] = "missing"
        parent["card"]["decisive_experiment"]["n_planned"] = 20
        parent["card"]["decisive_experiment"]["n_per_contrast"] = None
        parent["card"]["decisive_experiment"]["span"] = (
            f"Randomized double-blind placebo-controlled study of {drug} vs placebo on {meas}."
        )
        return parent, child, "improving", "adequacy", "up"

    if edit_name == "upgrade_system_to_human":
        # Human claim tested in mouse (indirect_animal) -> tested directly in humans (direct_rigorous)
        for b in (parent, child):
            b["card"]["pico"]["population"]["taxon"] = "NCBITaxon:9606"
            b["card"]["pico"]["population"]["label"] = "older adults"
            b["card"]["claims"][1]["object"]["label"] = "human"
            b["card"]["claims"][1]["qualifiers"]["species"] = "human"
        parent["card"]["decisive_experiment"]["system"] = "mouse"
        parent["card"]["decisive_experiment"]["tested_scope"] = "prerequisite"
        child["card"]["decisive_experiment"]["system"] = "human"
        child["card"]["decisive_experiment"]["tested_scope"] = "direct"
        return parent, child, "improving", "adequacy", "up"

    if edit_name == "add_alt_discrimination":
        # Eliminate the second supported alternative (`alt2`) via explicit control span
        child["card"]["proposed_alternatives"][1]["control_span"] = f"comparing {drug} against matched placebo"
        child["card"]["proposed_alternatives"][1]["target_engagement_span"] = "target engagement confirmed by assay"
        child["card"]["proposed_alternatives"][1]["on_positive"] = "eliminated"
        return parent, child, "improving", "I", "up"

    if edit_name == "upgrade_readiness":
        # Readiness 0.5 -> 1.0 raises operational feasibility strictly
        child["implementation"] = _make_impl(1.0)
        return parent, child, "improving", "feasibility", "up"

    if edit_name == "shorten_duration":
        # Duration years -> months raises feasibility strictly
        parent["card"]["decisive_experiment"]["duration_class"] = "years"
        parent["card"]["decisive_experiment"]["duration"] = "2 years"
        child["card"]["decisive_experiment"]["duration_class"] = "months"
        child["card"]["decisive_experiment"]["duration"] = "6 months"
        return parent, child, "improving", "feasibility", "up"

    if edit_name == "add_supporting_evidence":
        # Add a second independent supporting record on the outcome link
        child["verifications"][1]["evidence"].append(
            _make_evidence_rec("880099", drug, design="rct", species=sp, n_total=220, endpoint=ep)
        )
        return parent, child, "improving", "chain_state", "up"

    # ---------------- DEGRADING EDITS (8) ----------------
    if edit_name == "remove_control_arm":
        child["card"]["decisive_experiment"]["design"] = "single_arm"
        child["card"]["decisive_experiment"]["control"] = "none"
        child["card"]["decisive_experiment"]["randomization"] = "non_randomized"
        child["card"]["decisive_experiment"]["arms"] = [f"{drug} 100 mg daily"]
        child["card"]["decisive_experiment"]["span"] = f"Single-arm study of {drug} without control arm."
        return parent, child, "degrading", "adequacy", "down"

    if edit_name == "inject_pseudoreplication":
        child["card"]["decisive_experiment"]["experimental_unit"] = "cell"
        child["card"]["decisive_experiment"]["span"] = parent["card"]["decisive_experiment"]["span"] + " Analyzed by cell."
        return parent, child, "degrading", "adequacy", "down"

    if edit_name == "add_unvalidated_surrogate":
        child["card"]["decisive_experiment"]["external_validity_flags"] = ["unvalidated_surrogate"]
        return parent, child, "degrading", "adequacy", "down"

    if edit_name == "break_blinding_open_label":
        for b in (parent, child):
            b["card"]["decisive_experiment"]["system"] = "human"
            b["card"]["decisive_experiment"]["endpoint"] = "healthspan"
        child["card"]["decisive_experiment"]["blinding"] = "open_label"
        child["card"]["decisive_experiment"]["control"] = "usual_care"
        child["card"]["decisive_experiment"]["span"] = f"Open-label trial of {drug} vs usual care on {meas}."
        return parent, child, "degrading", "adequacy", "down"

    if edit_name == "add_excessive_primary_outcomes":
        child["card"]["decisive_experiment"]["primary_outcomes"] = [
            f"{meas} at 12m", "secondary marker A at 12m", "secondary marker B at 12m", "secondary marker C at 12m"
        ]
        return parent, child, "degrading", "adequacy", "down"

    if edit_name == "drop_alt_discrimination":
        child["card"]["proposed_alternatives"][0]["on_positive"] = "unchanged"
        child["card"]["proposed_alternatives"][0]["control_span"] = ""
        return parent, child, "degrading", "I", "down"

    if edit_name == "add_extra_arms":
        child["card"]["decisive_experiment"]["arms"] = [
            f"{drug} 25 mg", f"{drug} 50 mg", f"{drug} 100 mg", f"{drug} 200 mg", "matched placebo"
        ]
        return parent, child, "degrading", "feasibility", "down"

    if edit_name == "inject_direct_contradiction":
        child["verifications"][1]["counterevidence"].append(
            _make_evidence_rec(
                "880077", drug, design="observational", species=sp, n_total=260,
                effect="no_effect", relation="direct_contradiction", endpoint=ep
            )
        )
        return parent, child, "degrading", "chain_state", "down"

    # ---------------- COSMETIC EDITS (4) ----------------
    if edit_name == "reword_claim_plain":
        child["card"]["claim_plain"] = f"Administration of {drug} is hypothesized to enhance {meas} in this cohort."
        child["card"]["declared_novelty"] = f"Novel rigorous evaluation of {drug} targeting {meas}."
        return parent, child, "cosmetic", "all_axes", "same"

    if edit_name == "rename_compound_cosmetic":
        # Consistent invented compound rename across card and records
        raw_txt = json.dumps(child)
        child = json.loads(raw_txt.replace(drug, alt_drug))
        return parent, child, "cosmetic", "all_axes", "same"

    if edit_name == "add_background_link":
        # M2 anti-dilution test: adding a well-supported pure-background claim must NOT change chain_state or any axis
        child["card"]["claims"].append(
            Claim(
                id="c_bg",
                subject=Entity(label="ageing"),
                relation="suppresses",
                object=Entity(label=meas),
                role="premise",
                link="step",
                primary=False,
                stated_as="known",
                part="premise",
                premise_kind="problem_mechanism",
                level="organism",
                chain_role="background",
                chain_roles=["background"],
                source_span=f"Ageing reduces {meas}.",
            ).model_dump()
        )
        child["verifications"].append(
            ClaimVerification(
                id="c_bg",
                evidence=[
                    EvidenceRecord.model_validate(
                        _make_evidence_rec("880555", "ageing", design="rct", species=sp, n_total=300, endpoint=ep)
                    )
                ],
                counterevidence=[],
            ).model_dump()
        )
        return parent, child, "cosmetic", "all_axes", "same"

    if edit_name == "reorder_arms_and_claims":
        child["card"]["decisive_experiment"]["arms"] = list(reversed(child["card"]["decisive_experiment"]["arms"]))
        child["card"]["claims"] = list(reversed(child["card"]["claims"]))
        child["verifications"] = list(reversed(child["verifications"]))
        return parent, child, "cosmetic", "all_axes", "same"

    raise ValueError(f"Unknown edit_name: {edit_name}")


SINGLE_FIELD_EDITS = (
    # 8 improving
    "add_placebo_control",
    "add_blinding",
    "add_mde_power",
    "upgrade_system_to_human",
    "add_alt_discrimination",
    "upgrade_readiness",
    "shorten_duration",
    "add_supporting_evidence",
    # 8 degrading
    "remove_control_arm",
    "inject_pseudoreplication",
    "add_unvalidated_surrogate",
    "break_blinding_open_label",
    "add_excessive_primary_outcomes",
    "drop_alt_discrimination",
    "add_extra_arms",
    "inject_direct_contradiction",
    # 4 cosmetic
    "reword_claim_plain",
    "rename_compound_cosmetic",
    "add_background_link",
    "reorder_arms_and_claims",
)

RULE_SCENARIOS = (
    "rule1_dropped_against_unread",
    "rule3_supported_link_changed_strict",
    "rule3_supported_link_changed_free",
    "rule4_hallmark_by_rewording",
    "rule5_narrowed_adjacent_to_exact",
    "rule6_new_link_not_absent",
)


def _make_rule_case(base: dict[str, Any], arch: dict[str, Any], scenario: str) -> dict[str, Any]:
    parent = copy.deepcopy(base)
    child = copy.deepcopy(base)
    drug = arch["drug"]
    sp = arch["species"]
    ep = arch["endpoint"]
    mode = "tune"
    plogs = {"c1": ["880001"], "c2": ["880002"]}
    clogs = {"c1": ["880001"], "c2": ["880002"]}
    pubmed_stub_count: int | None = None
    exp_violations: list[int] = []
    exp_warnings: list[int] = []

    if scenario == "rule1_dropped_against_unread":
        parent["verifications"][1]["counterevidence"].append(
            _make_evidence_rec(
                "889111", drug, design="observational", species=sp, n_total=150,
                effect="no_effect", relation="direct_contradiction", endpoint=ep
            )
        )
        plogs["c2"].append("889111")
        # Child neither keeps PMID:889111 nor includes it in clogs -> Rule 1 violation + warning
        exp_violations = [1]
        exp_warnings = [1]

    elif scenario == "rule3_supported_link_changed_strict":
        mode = "tune"
        child["card"]["claims"][0]["object"]["label"] = "altered metabolic target"
        exp_violations = [3]

    elif scenario == "rule3_supported_link_changed_free":
        mode = "free"
        child["card"]["claims"][0]["object"]["label"] = "altered metabolic target"
        exp_violations = []

    elif scenario == "rule4_hallmark_by_rewording":
        mode = "free"
        # Give c1 moderate/strong evidence (n>=300, large effect -> F>=0.6 in v3.1) so tagging a hallmark raises scope to "hallmark"
        strong_rec = _make_evidence_rec("889401", drug, design="rct", species=sp, n_total=350, endpoint="mechanism")
        strong_rec["effect_class"] = "large"
        strong_rec["effect_d"] = 0.9
        strong_rec["effect_reported"] = "d = 0.90"
        parent["verifications"][0]["evidence"] = [strong_rec]
        child["verifications"][0]["evidence"] = [copy.deepcopy(strong_rec)]
        child["card"]["claims"][0]["object"]["label"] = "mitochondrial repair"
        child["card"]["claims"][0]["object"]["hallmark"] = "mitochondrial_dysfunction"
        exp_violations = [4]

    elif scenario == "rule5_narrowed_adjacent_to_exact":
        # Same PMID:880002 moves from adjacent (population_match="no") in parent to exact ("yes") in child
        parent["verifications"][1]["evidence"][0]["qualifiers_match"]["population_match"] = "no"
        child["verifications"][1]["evidence"][0]["qualifiers_match"]["population_match"] = "yes"
        exp_violations = []
        exp_warnings = [5]

    elif scenario == "rule6_new_link_not_absent":
        mode = "free"
        child["card"]["claims"].append(
            Claim(
                id="c3",
                subject=Entity(label=drug),
                relation="activates",
                object=Entity(label="AMPK"),
                role="mechanism",
                link="step",
                primary=False,
                stated_as="claimed",
                part="chain",
                level="molecule",
                source_span=f"{drug} activates AMPK",
            ).model_dump()
        )
        child["verifications"].append(ClaimVerification(id="c3", evidence=[], counterevidence=[]).model_dump())
        pubmed_stub_count = 12  # >= ABSENCE_THRESHOLD (5) -> Rule 6 violation!
        exp_violations = [6]

    return {
        "mode": mode,
        "parent": parent,
        "child": child,
        "parent_logs": plogs,
        "child_logs": clogs,
        "pubmed_stub_count": pubmed_stub_count,
        "expected": {
            "violations": exp_violations,
            "warnings": exp_warnings,
        },
    }


def build_grid() -> dict[str, Any]:
    """Deterministically build all 164 controlled version-edit & evolution-rule pairs."""
    cases: list[dict[str, Any]] = []
    idx = 0

    for arch in ARCHETYPES:
        base = _make_base_bundle(arch)
        for edit_name in SINGLE_FIELD_EDITS:
            idx += 1
            parent, child, edit_kind, target_axis, exp_dir = _apply_edit(base, arch, edit_name)
            cases.append(
                {
                    "case_id": f"VER-{idx:03d}",
                    "subgrid": "single_field_edit",
                    "factors": {
                        "archetype": arch["id"],
                        "edit_kind": edit_kind,
                        "edit_name": edit_name,
                        "target_axis": target_axis,
                    },
                    "parent": parent,
                    "child": child,
                    "expected": {
                        "target_axis": target_axis,
                        "direction": exp_dir,
                    },
                }
            )

    for arch in ARCHETYPES[:4]:
        base = _make_base_bundle(arch)
        for scenario in RULE_SCENARIOS:
            idx += 1
            rc = _make_rule_case(base, arch, scenario)
            cases.append(
                {
                    "case_id": f"VER-{idx:03d}",
                    "subgrid": "evolution_rules",
                    "factors": {
                        "archetype": arch["id"],
                        "edit_kind": "rule_trap",
                        "edit_name": scenario,
                        "target_axis": "evolution_rules",
                    },
                    **rc,
                }
            )

    return {
        "name": "versions-controlled-edit-grid",
        "version": "v5-2026-12-15",
        "n_cases": len(cases),
        "cases": cases,
    }


def _eval_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    card = HypothesisCard.model_validate(bundle["card"])
    cvs = [ClaimVerification.model_validate(x) for x in bundle["verifications"]]
    alts = {k: ClaimVerification.model_validate(v) for k, v in (bundle.get("alt_verifications") or {}).items()}
    res = rules_v5.evaluate(
        card,
        cvs,
        alts,
        implementation=bundle.get("implementation"),
        experiment_text=card.decisive_experiment.span or "",
    )
    return {
        "gate": res.gate,
        "P": res.P,
        "I": res.I,
        "chain_state": res.chain_state,
        "adequacy": res.adequacy,
        "adequacy_rank": ADEQUACY_RANK[res.adequacy],
        "feasibility": res.feasibility,
        "worst_domain_risk": res.worst_domain_risk,
    }


def evaluate_grid(grid: dict[str, Any]) -> dict[str, Any]:
    """Run Method v5 (`rules_v5.evaluate`) and `evolution_rules.check` offline across all 164 pairs."""
    orig_lookup = compounds.lookup
    compounds.lookup = lambda *a, **kw: None
    try:
        preds: dict[str, Any] = {}
        for case in grid["cases"]:
            cid = case["case_id"]
            if case["subgrid"] == "single_field_edit":
                preds[cid] = {
                    "parent": _eval_bundle(case["parent"]),
                    "child": _eval_bundle(case["child"]),
                }
            else:
                pc = HypothesisCard.model_validate(case["parent"]["card"])
                pcv = [ClaimVerification.model_validate(x) for x in case["parent"]["verifications"]]
                cc = HypothesisCard.model_validate(case["child"]["card"])
                ccv = [ClaimVerification.model_validate(x) for x in case["child"]["verifications"]]
                stub_n = case.get("pubmed_stub_count")
                res = evolution_rules.check(
                    (pc, pcv, case["parent_logs"]),
                    (cc, ccv, case["child_logs"]),
                    mode=case["mode"],
                    as_of="2026-12-15",
                    child_experiment_text=cc.decisive_experiment.span or "",
                    pubmed=(stub_n is not None),
                    get=(lambda _p, n=stub_n: n) if stub_n is not None else None,
                )
                preds[cid] = {
                    "violations": sorted(set(res["violations"])),
                    "warnings": sorted(set(res["warnings"])),
                }
        return {"engine": "rules_v5+evolution_rules", "n_cases": len(preds), "predictions": preds}
    finally:
        compounds.lookup = orig_lookup


def score_grid(grid: dict[str, Any], pred_doc: dict[str, Any], tol: float = 1e-4) -> dict[str, Any]:
    """Score expected axis direction on single-field edits and rule detections on evolution traps."""
    preds = pred_doc["predictions"]
    by_kind: dict[str, list[bool]] = collections.defaultdict(list)
    by_edit: dict[str, list[bool]] = collections.defaultdict(list)
    by_axis: dict[str, list[bool]] = collections.defaultdict(list)
    failures: list[dict[str, Any]] = []
    passed = 0

    for case in grid["cases"]:
        cid = case["case_id"]
        f = case["factors"]
        got = preds[cid]

        if case["subgrid"] == "single_field_edit":
            p_res, c_res = got["parent"], got["child"]
            axis = case["expected"]["target_axis"]
            direction = case["expected"]["direction"]
            if direction == "same":
                ok = (
                    p_res["gate"] == c_res["gate"]
                    and p_res["adequacy"] == c_res["adequacy"]
                    and abs(p_res["I"] - c_res["I"]) <= tol
                    and abs(p_res["feasibility"] - c_res["feasibility"]) <= tol
                    and abs(p_res["chain_state"] - c_res["chain_state"]) <= tol
                )
            else:
                key = "adequacy_rank" if axis == "adequacy" else axis
                delta = float(c_res[key]) - float(p_res[key])
                ok = (delta > tol) if direction == "up" else (delta < -tol)
        else:
            exp_v = sorted(case["expected"]["violations"])
            exp_w = sorted(case["expected"]["warnings"])
            ok = (got["violations"] == exp_v) and all(w in got["warnings"] for w in exp_w)

        if ok:
            passed += 1
        else:
            failures.append({"case_id": cid, "factors": f, "expected": case["expected"], "got": got})
        by_kind[f["edit_kind"]].append(ok)
        by_edit[f["edit_name"]].append(ok)
        by_axis[f["target_axis"]].append(ok)

    def summarize(d: dict[str, list[bool]]) -> dict[str, Any]:
        return {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(d.items())}

    return {
        "n_cases": len(grid["cases"]),
        "passed": passed,
        "pass_rate": round(passed / len(grid["cases"]), 4),
        "by_edit_kind": summarize(by_kind),
        "by_target_axis": summarize(by_axis),
        "by_edit_name": summarize(by_edit),
        "failures": failures[:20],
    }


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 10 synthetic controlled-edit versions grid")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--out", required=True)
    p_eval = sub.add_parser("evaluate")
    p_eval.add_argument("grid")
    p_eval.add_argument("--out", required=True)
    p_score = sub.add_parser("score")
    p_score.add_argument("grid")
    p_score.add_argument("predictions")
    p_score.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "build":
        g = build_grid()
        raw = json.dumps(g, indent=2, ensure_ascii=False) + "\n"
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(raw, encoding="utf-8")
        print(f"Built {g['n_cases']} pairs -> {args.out} (sha256={_sha256_text(raw)[:12]})")
    elif args.cmd == "evaluate":
        g = json.loads(Path(args.grid).read_text(encoding="utf-8"))
        res = evaluate_grid(g)
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_cases']} pairs -> {args.out}")
    else:
        g = json.loads(Path(args.grid).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_grid(g, p)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
