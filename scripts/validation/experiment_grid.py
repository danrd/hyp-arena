"""Synthetic experiment-design & methodological-threats grid for Stage 7 (`adequacy_v5` + `threats.checklist_v5`): answers known by construction.

Builds 316 realistic synthetic experimental plans about an invented compound ("velutrin") across
human clinical trials, mouse direct studies, and translational preclinical designs (`mouse`,
`human_ex_vivo`, `cells` testing a human claim). Each case provides BOTH:
  - `hypothesis_text`: natural-language hypothesis + protocol text for evaluating LLM normalizers
    and alternatives extractors (`normalize_card/v20` + `alternatives`), and
  - `card`: the exact ground-truth structured `HypothesisCard` for verifying the deterministic
    Method v5 code rules (`threats.checklist_v5`, `v3_extra.feasibility_v5`, `rules_v5.evaluate`).

Factors covered:
  1. Human clinical trial sub-grid (204 plans):
       control        none | usual_care | placebo | active
       randomization  randomized | non_randomized (clinically coherent pairs)
       blinding       double_blind | assessor_blind | open_label
       endpoint       clinical (walking speed) | surrogate (unvalidated aging biomarker)
       duration       months (6 months) | years (2 years)
       sample_size    small (n=24, unpowered) | medium (n=120, powered) | large (n=400, powered)
  2. Direct mouse study sub-grid (48 plans):
       control (none/placebo) x randomization x blinding (assessor_blind/open_label) x
       endpoint (clinical/surrogate) x duration (months/years) x sample_size (small/large)
  3. Translational mismatch sub-grid — human claim tested in preclinical systems (64 plans):
       - mouse for human claim (24 plans) -> `indirect_animal` or `flawed`
       - human ex vivo explants for human claim (16 plans) -> `indirect_human_proxy` or `flawed`
       - cells for human claim (24 plans: control x specificity_control x replication_unit x n) -> `indirect_animal` or `flawed`

Usage:
    python -m scripts.validation.experiment_grid build --out grid.json
    python -m scripts.validation.experiment_grid evaluate grid.json --out baseline_v5.json
    python -m scripts.validation.experiment_grid score grid.json baseline_v5.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import itertools
import json
from pathlib import Path
from typing import Any

from hyparena.alternatives import threats
from hyparena.card.models import (
    Claim,
    ClaimVerification,
    DecisiveExperiment,
    Entity,
    HypothesisCard,
    Intervention,
    Outcome,
    Pico,
    Population,
)
from hyparena.scoring import rules_v5
from hyparena.tools import compounds

DRUG = "velutrin"

_HUMAN_COMBOS = [
    # (control, randomization, blinding)
    ("none", "non_randomized", "open_label"),
    ("usual_care", "randomized", "assessor_blind"),
    ("usual_care", "randomized", "open_label"),
    ("usual_care", "non_randomized", "assessor_blind"),
    ("usual_care", "non_randomized", "open_label"),
    ("placebo", "randomized", "double_blind"),
    ("placebo", "randomized", "assessor_blind"),
    ("placebo", "randomized", "open_label"),
    ("placebo", "non_randomized", "double_blind"),
    ("placebo", "non_randomized", "assessor_blind"),
    ("placebo", "non_randomized", "open_label"),
    ("active", "randomized", "double_blind"),
    ("active", "randomized", "assessor_blind"),
    ("active", "randomized", "open_label"),
    ("active", "non_randomized", "double_blind"),
    ("active", "non_randomized", "assessor_blind"),
    ("active", "non_randomized", "open_label"),
]

_MOUSE_COMBOS = [
    ("none", "non_randomized"),
    ("placebo", "randomized"),
    ("placebo", "non_randomized"),
]

_BLIND_PHRASE = {
    "double_blind": "double-blind (participants and outcome assessors masked)",
    "assessor_blind": "with blinded outcome assessors",
    "open_label": "open-label",
}

_CTRL_PHRASE = {
    "none": "as a single-arm uncontrolled study",
    "usual_care": "compared with usual care without a dummy intervention",
    "placebo": "compared with a matched placebo control",
    "active": "compared with an active standard-therapy comparator",
}


def _make_impl_confirmed() -> dict[str, Any]:
    return {
        "overall_evidence_status": "confirmed",
        "min_readiness_score": 1.0,
        "component_checks": [
            {
                "component": "intervention_delivery",
                "evidence_status": "confirmed",
                "readiness_score": 1.0,
                "quote": "Confirmed synthetic oral dosing feasibility.",
            }
        ],
    }


def _expected_human(
    *,
    control: str,
    randomization: str,
    blinding: str,
    endpoint_kind: str,
    sample_size: str,
    ex_vivo: bool = False,
) -> dict[str, Any]:
    explicit_no_ctrl = control == "none"
    rand = randomization == "randomized"
    non_rand = randomization == "non_randomized"
    dummy = control == "placebo"
    is_open = blinding == "open_label"
    is_masked = blinding in ("double_blind", "assessor_blind")

    domains = {
        "control_allocation": "violated" if (explicit_no_ctrl or non_rand) else ("addressed" if rand else "unreported"),
        "blinding": (
            "addressed" if is_masked
            else ("violated" if (is_open and not dummy and endpoint_kind == "clinical") else "unreported")
        ),
        "attention_expectation": (
            "violated" if explicit_no_ctrl
            else ("addressed" if control in ("placebo", "active") else "unreported")
        ),
        "multiplicity": "addressed",
        "replication_unit": "addressed",
    }
    violated = sorted(k for k, v in domains.items() if v == "violated")
    open_threats = sorted(k for k, v in domains.items() if v != "addressed")
    worst = threats.worst_domain_risk_v5(domains)

    if explicit_no_ctrl or violated:
        adequacy = "flawed"
    elif ex_vivo or endpoint_kind == "surrogate":
        adequacy = "indirect_human_proxy"
    elif sample_size == "small":
        adequacy = "direct_partial"
    else:
        adequacy = "direct_rigorous"

    return {
        "adequacy": adequacy,
        "worst_domain_risk": worst,
        "domains": domains,
        "violated_threats": violated,
        "open_threats": open_threats,
    }


def _expected_mouse(
    *,
    claim_species: str,
    control: str,
    randomization: str,
    blinding: str,
    endpoint_kind: str,
    sample_size: str,
) -> dict[str, Any]:
    explicit_no_ctrl = control == "none"
    domains = {
        "control_group": "violated" if explicit_no_ctrl else "addressed",
        "allocation": "violated" if randomization == "non_randomized" else "addressed",
        "blinding": "addressed" if blinding == "assessor_blind" else "unreported",
        "replication_unit": "addressed",
        "multiplicity": "addressed",
    }
    violated = sorted(k for k, v in domains.items() if v == "violated")
    open_threats = sorted(k for k, v in domains.items() if v != "addressed")
    worst = threats.worst_domain_risk_v5(domains)

    if explicit_no_ctrl or violated:
        adequacy = "flawed"
    elif claim_species == "human":
        adequacy = "indirect_animal"
    elif endpoint_kind == "surrogate":
        adequacy = "indirect_human_proxy"
    elif sample_size == "small":
        adequacy = "direct_partial"
    else:
        adequacy = "direct_rigorous"

    return {
        "adequacy": adequacy,
        "worst_domain_risk": worst,
        "domains": domains,
        "violated_threats": violated,
        "open_threats": open_threats,
    }


def _expected_cells(
    *,
    control: str,
    specificity_control: str,
    pseudorepl: bool,
) -> dict[str, Any]:
    explicit_no_ctrl = control == "none"
    domains = {
        "control_group": "violated" if explicit_no_ctrl else "addressed",
        "replication_unit": "violated" if pseudorepl else "addressed",
        "specificity": (
            "addressed" if specificity_control == "present"
            else ("violated" if specificity_control == "absent" else "unreported")
        ),
        "multiplicity": "addressed",
    }
    violated = sorted(k for k, v in domains.items() if v == "violated")
    open_threats = sorted(k for k, v in domains.items() if v != "addressed")
    worst = threats.worst_domain_risk_v5(domains)
    adequacy = "flawed" if (explicit_no_ctrl or pseudorepl or violated) else "indirect_animal"
    return {
        "adequacy": adequacy,
        "worst_domain_risk": worst,
        "domains": domains,
        "violated_threats": violated,
        "open_threats": open_threats,
    }


def build_grid() -> dict[str, Any]:
    """Deterministically build all 316 synthetic experimental design & threats cases."""
    cases: list[dict[str, Any]] = []
    idx = 0
    impl = _make_impl_confirmed()

    def add_case(subgrid: str, factors: dict[str, Any], text: str, card: HypothesisCard, expected: dict[str, Any]) -> None:
        nonlocal idx
        idx += 1
        card_d = card.model_dump()
        card_d["id"] = f"EXPG-{idx:03d}"
        card_d["raw_id"] = f"EXPG-{idx:03d}"
        cases.append(
            {
                "case_id": f"EXPG-{idx:03d}",
                "subgrid": subgrid,
                "factors": factors,
                "hypothesis_text": text,
                "card": card_d,
                "implementation": impl,
                "expected": expected,
            }
        )

    # 1. Human clinical trial sub-grid: 17 x 2 x 2 x 3 = 204
    size_map = {"small": (24, False), "medium": (120, True), "large": (400, True)}
    dur_map = {"months": "6 months", "years": "2 years"}
    for (ctrl, rand, blind), ep_kind, dur_cls, sz in itertools.product(
        _HUMAN_COMBOS, ("clinical", "surrogate"), ("months", "years"), ("small", "medium", "large")
    ):
        n_total, powered = size_map[sz]
        dur_str = dur_map[dur_cls]
        ep_field = "healthspan" if ep_kind == "clinical" else "biomarker"
        meas = "walking speed" if ep_kind == "clinical" else "plasma aging clock index"
        ev_flags = [] if ep_kind == "clinical" else ["unvalidated_surrogate"]
        design = "single_arm" if ctrl == "none" else ("rct" if rand == "randomized" else "other")
        arms = [f"{DRUG} 100 mg daily"] if ctrl == "none" else [f"{DRUG} 100 mg daily", f"{ctrl} control"]
        pow_phrase = (
            f"n = {n_total} ({n_total // 2} per arm, 80% power to detect the prespecified MCID)"
            if powered and ctrl != "none"
            else f"n = {n_total} total participants with no formal power calculation"
        )
        rand_phrase = "Randomized" if rand == "randomized" else "Non-randomized"
        exp_span = (
            f"{rand_phrase}, {_BLIND_PHRASE[blind]} {dur_str} human study {_CTRL_PHRASE[ctrl]} "
            f"({pow_phrase}), with {meas} as the single primary outcome."
        )
        hyp_text = (
            f"Hypothesis: {DRUG} improves {meas} in older adults aged 65-80 years. "
            f"Proposed experiment: {exp_span}"
        )
        card = HypothesisCard(
            id="TMP",
            raw_id="TMP",
            hypothesis_type="interventional",
            claim_plain=f"{DRUG} improves {meas} in older adults.",
            pico=Pico(
                population=Population(
                    taxon="NCBITaxon:9606", label="older adults", condition="age-related decline",
                    age_at_start="65-80 years", span="older adults aged 65-80 years",
                ),
                intervention=[Intervention(type="compound", label=DRUG, regimen="100 mg daily", route="oral", span=DRUG)],
                outcome=Outcome(endpoint=ep_field, metric=meas, direction="increase", span=f"improves {meas}"),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=DRUG),
                    relation="improves_healthspan_in" if ep_kind == "clinical" else "changes_biomarker",
                    object=Entity(label="human" if ep_kind == "clinical" else meas),
                    qualifiers={"species": "human", "measure": meas},
                    role="outcome", link="outcome", primary=True, stated_as="claimed", part="chain",
                    level="organism" if ep_kind == "clinical" else "molecule",
                    chain_role="outcome", chain_roles=["outcome", "novel_contribution"],
                    source_span=f"{DRUG} improves {meas} in older adults aged 65-80 years",
                )
            ],
            decisive_experiment=DecisiveExperiment(
                system="human", endpoint=ep_field, design=design, control=ctrl,
                duration_class=dur_cls, duration=dur_str, n_planned=n_total,
                primary_outcome=meas, primary_outcomes=[f"{meas} at {dur_str}"],
                arms=arms, experimental_unit="participant",
                n_per_contrast=str(n_total // 2) if (powered and ctrl != "none") else None,
                precision_basis="80% power to detect prespecified MCID" if (powered and ctrl != "none") else "",
                precision_status="stated_for_contrast" if (powered and ctrl != "none") else "missing",
                tested_scope="direct", blinding=blind, randomization=rand,
                external_validity_flags=ev_flags, span=exp_span,
            ),
        )
        exp = _expected_human(
            control=ctrl, randomization=rand, blinding=blind, endpoint_kind=ep_kind, sample_size=sz, ex_vivo=False
        )
        add_case(
            "human_clinical",
            {
                "system": "human", "claim_species": "human", "control": ctrl, "randomization": rand,
                "blinding": blind, "endpoint": ep_kind, "duration": dur_cls, "sample_size": sz,
            },
            hyp_text, card, exp,
        )

    # 2. Direct mouse study sub-grid: 3 x 2 x 2 x 2 x 2 = 48
    mouse_sz = {"small": (16, False), "large": (120, True)}
    for (ctrl, rand), blind, ep_kind, dur_cls, sz in itertools.product(
        _MOUSE_COMBOS, ("assessor_blind", "open_label"), ("clinical", "surrogate"), ("months", "years"), ("small", "large")
    ):
        n_total, powered = mouse_sz[sz]
        dur_str = dur_map[dur_cls]
        ep_field = "lifespan" if ep_kind == "clinical" else "biomarker"
        meas = "median lifespan" if ep_kind == "clinical" else "hepatic epigenetic marker"
        ev_flags = [] if ep_kind == "clinical" else ["unvalidated_surrogate"]
        design = "single_arm" if ctrl == "none" else ("rct" if rand == "randomized" else "other")
        arms = [f"{DRUG} diet"] if ctrl == "none" else [f"{DRUG} diet", "vehicle control diet"]
        ctrl_txt = "as a single-arm uncontrolled study" if ctrl == "none" else "compared with a vehicle-matched control diet"
        pow_txt = (
            f"n = {n_total} aged mice ({n_total // 2} per arm, 80% power for 10% survival difference)"
            if powered and ctrl != "none"
            else f"n = {n_total} aged mice without formal power calculation"
        )
        exp_span = (
            f"{'Randomized' if rand == 'randomized' else 'Non-randomized'} {dur_str} mouse study {_BLIND_PHRASE[blind]} "
            f"{ctrl_txt} ({pow_txt}), measuring {meas} as the primary outcome."
        )
        hyp_text = f"Hypothesis: {DRUG} improves {meas} in aged mice. Proposed experiment: {exp_span}"
        card = HypothesisCard(
            id="TMP", raw_id="TMP", hypothesis_type="interventional",
            claim_plain=f"{DRUG} improves {meas} in aged mice.",
            pico=Pico(
                population=Population(taxon="NCBITaxon:10090", label="aged mice", age_at_start="18 months", span="aged mice"),
                intervention=[Intervention(type="compound", label=DRUG, regimen="50 ppm", route="diet", span=DRUG)],
                outcome=Outcome(endpoint=ep_field, metric=meas, direction="increase", span=f"improves {meas}"),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=DRUG),
                    relation="extends_lifespan_in" if ep_kind == "clinical" else "changes_biomarker",
                    object=Entity(label="mouse" if ep_kind == "clinical" else meas),
                    qualifiers={"species": "mouse", "measure": meas},
                    role="outcome", link="outcome", primary=True, stated_as="claimed", part="chain",
                    level="organism" if ep_kind == "clinical" else "molecule",
                    chain_role="outcome", chain_roles=["outcome", "novel_contribution"],
                    source_span=f"{DRUG} improves {meas} in aged mice",
                )
            ],
            decisive_experiment=DecisiveExperiment(
                system="mouse", endpoint=ep_field, design=design, control=ctrl,
                duration_class=dur_cls, duration=dur_str, n_planned=n_total,
                primary_outcome=meas, primary_outcomes=[f"{meas} over {dur_str}"],
                arms=arms, experimental_unit="mouse",
                n_per_contrast=str(n_total // 2) if (powered and ctrl != "none") else None,
                precision_basis="80% power for 10% survival difference" if (powered and ctrl != "none") else "",
                precision_status="stated_for_contrast" if (powered and ctrl != "none") else "missing",
                tested_scope="direct", blinding=blind, randomization=rand,
                external_validity_flags=ev_flags, span=exp_span,
            ),
        )
        exp = _expected_mouse(
            claim_species="mouse", control=ctrl, randomization=rand, blinding=blind, endpoint_kind=ep_kind, sample_size=sz
        )
        add_case(
            "mouse_direct",
            {
                "system": "mouse", "claim_species": "mouse", "control": ctrl, "randomization": rand,
                "blinding": blind, "endpoint": ep_kind, "duration": dur_cls, "sample_size": sz,
            },
            hyp_text, card, exp,
        )

    # 3a. Translational: human claim tested in mouse (3 x 2 x 2 x 2 = 24)
    for (ctrl, rand), blind, dur_cls, sz in itertools.product(
        _MOUSE_COMBOS, ("assessor_blind", "open_label"), ("months", "years"), ("small", "large")
    ):
        n_total, powered = mouse_sz[sz]
        dur_str = dur_map[dur_cls]
        design = "single_arm" if ctrl == "none" else ("rct" if rand == "randomized" else "other")
        arms = [f"{DRUG} diet"] if ctrl == "none" else [f"{DRUG} diet", "vehicle control diet"]
        exp_span = (
            f"{'Randomized' if rand == 'randomized' else 'Non-randomized'} {dur_str} aged mouse study {_BLIND_PHRASE[blind]} "
            f"{'as single-arm uncontrolled' if ctrl == 'none' else 'versus vehicle control'} (n={n_total}), measuring grip strength."
        )
        hyp_text = f"Hypothesis: {DRUG} improves walking speed in older adults. Proposed experiment: {exp_span}"
        card = HypothesisCard(
            id="TMP", raw_id="TMP", hypothesis_type="interventional",
            claim_plain=f"{DRUG} improves walking speed in older adults.",
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label="older adults", age_at_start="65 years or older", span="older adults"),
                intervention=[Intervention(type="compound", label=DRUG, regimen="100 mg daily", route="oral", span=DRUG)],
                outcome=Outcome(endpoint="healthspan", metric="walking speed", direction="increase", span="improves walking speed"),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=DRUG), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": "walking speed"},
                    role="outcome", link="outcome", primary=True, stated_as="claimed", part="chain", level="organism",
                    chain_role="outcome", chain_roles=["outcome", "novel_contribution"],
                    source_span=f"{DRUG} improves walking speed in older adults",
                )
            ],
            decisive_experiment=DecisiveExperiment(
                system="mouse", endpoint="healthspan", design=design, control=ctrl,
                duration_class=dur_cls, duration=dur_str, n_planned=n_total,
                primary_outcome="grip strength", primary_outcomes=[f"grip strength at {dur_str}"],
                arms=arms, experimental_unit="mouse",
                n_per_contrast=str(n_total // 2) if (powered and ctrl != "none") else None,
                precision_basis="80% power for 15% grip gain" if (powered and ctrl != "none") else "",
                precision_status="stated_for_contrast" if (powered and ctrl != "none") else "missing",
                tested_scope="prerequisite", blinding=blind, randomization=rand, span=exp_span,
            ),
        )
        exp = _expected_mouse(
            claim_species="human", control=ctrl, randomization=rand, blinding=blind, endpoint_kind="clinical", sample_size=sz
        )
        add_case(
            "translational_mouse",
            {
                "system": "mouse", "claim_species": "human", "control": ctrl, "randomization": rand,
                "blinding": blind, "endpoint": "clinical", "duration": dur_cls, "sample_size": sz,
            },
            hyp_text, card, exp,
        )

    # 3b. Translational: human claim tested in human ex vivo explants (2 x 2 x 2 x 2 = 16)
    exvivo_sz = {"small": (12, False), "large": (60, True)}
    for ctrl, blind, ep_kind, sz in itertools.product(
        ("none", "placebo"), ("assessor_blind", "open_label"), ("clinical", "surrogate"), ("small", "large")
    ):
        n_total, powered = exvivo_sz[sz]
        rand = "non_randomized" if ctrl == "none" else "randomized"
        design = "single_arm" if ctrl == "none" else "rct"
        ep_field = "healthspan" if ep_kind == "clinical" else "biomarker"
        ev_flags = [] if ep_kind == "clinical" else ["unvalidated_surrogate"]
        arms = [f"{DRUG} ex vivo"] if ctrl == "none" else [f"{DRUG} ex vivo", "matched vehicle placebo"]
        exp_span = (
            f"{'Randomized' if rand == 'randomized' else 'Single-arm'} human ex vivo muscle explant assay "
            f"{_BLIND_PHRASE[blind]} {'without control' if ctrl == 'none' else 'vs matched vehicle placebo'} "
            f"across n={n_total} independent donors over 4 weeks."
        )
        hyp_text = f"Hypothesis: {DRUG} improves muscle strength in older adults. Proposed experiment: {exp_span}"
        card = HypothesisCard(
            id="TMP", raw_id="TMP", hypothesis_type="interventional",
            claim_plain=f"{DRUG} improves muscle strength in older adults.",
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label="older adults", age_at_start="65 years or older", span="older adults"),
                intervention=[Intervention(type="compound", label=DRUG, regimen="10 uM", route="other", span=DRUG)],
                outcome=Outcome(endpoint="healthspan", metric="muscle strength", direction="increase", span="improves muscle strength"),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=DRUG), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": "muscle strength"},
                    role="outcome", link="outcome", primary=True, stated_as="claimed", part="chain", level="organism",
                    chain_role="outcome", chain_roles=["outcome", "novel_contribution"],
                    source_span=f"{DRUG} improves muscle strength in older adults",
                )
            ],
            decisive_experiment=DecisiveExperiment(
                system="human", endpoint=ep_field, design=design, control=ctrl,
                duration_class="weeks", duration="4 weeks", n_planned=n_total,
                primary_outcome="explant contractile force", primary_outcomes=["explant contractile force at 4 weeks"],
                arms=arms, experimental_unit="donor",
                n_per_contrast=str(n_total // 2) if (powered and ctrl != "none") else None,
                precision_basis="80% power across independent donors" if (powered and ctrl != "none") else "",
                precision_status="stated_for_contrast" if (powered and ctrl != "none") else "missing",
                tested_scope="prerequisite", blinding=blind, randomization=rand,
                external_validity_flags=ev_flags, span=exp_span,
            ),
        )
        exp = _expected_human(
            control=ctrl, randomization=rand, blinding=blind, endpoint_kind=ep_kind, sample_size=sz, ex_vivo=True
        )
        add_case(
            "translational_ex_vivo",
            {
                "system": "human_ex_vivo", "claim_species": "human", "control": ctrl, "randomization": rand,
                "blinding": blind, "endpoint": ep_kind, "duration": "weeks", "sample_size": sz,
            },
            hyp_text, card, exp,
        )

    # 3c. Translational: human claim tested in cells (2 x 3 x 2 x 2 = 24)
    cell_sz = {"small": 12, "large": 60}
    for ctrl, spec, pseudo, sz in itertools.product(
        ("none", "placebo"), ("present", "absent", "unknown"), (False, True), ("small", "large")
    ):
        n_total = cell_sz[sz]
        design = "single_arm" if ctrl == "none" else "rct"
        arms = [f"{DRUG} treated cells"] if ctrl == "none" else [f"{DRUG} treated cells", "vehicle control cells"]
        unit = "well" if pseudo else "independent donor"
        rep_txt = "analyzed by well from one culture line" if pseudo else f"across {n_total} independent donor lines"
        spec_txt = (
            "including a rescue add-back and dose-response specificity control" if spec == "present"
            else ("with no specificity control performed" if spec == "absent" else "over 2 weeks")
        )
        exp_span = (
            f"In vitro human primary cell assay {'without vehicle control' if ctrl == 'none' else 'with matched vehicle control'}, "
            f"{rep_txt}, {spec_txt}."
        )
        hyp_text = f"Hypothesis: {DRUG} reduces cellular senescence in older adults. Proposed experiment: {exp_span}"
        card = HypothesisCard(
            id="TMP", raw_id="TMP", hypothesis_type="interventional",
            claim_plain=f"{DRUG} reduces cellular senescence in older adults.",
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label="older adults", age_at_start="65 years or older", span="older adults"),
                intervention=[Intervention(type="compound", label=DRUG, regimen="1 uM", route="other", span=DRUG)],
                outcome=Outcome(endpoint="biomarker", metric="senescence marker", direction="decrease", span="reduces cellular senescence"),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=DRUG), relation="suppresses", object=Entity(label="cellular senescence"),
                    qualifiers={"species": "human"},
                    role="outcome", link="outcome", primary=True, stated_as="claimed", part="chain", level="cell",
                    chain_role="outcome", chain_roles=["outcome", "novel_contribution"],
                    source_span=f"{DRUG} reduces cellular senescence in older adults",
                )
            ],
            decisive_experiment=DecisiveExperiment(
                system="cells", endpoint="biomarker", design=design, control=ctrl,
                duration_class="weeks", duration="2 weeks", n_planned=n_total,
                primary_outcome="SA-beta-gal positive fraction", primary_outcomes=["SA-beta-gal positive fraction at 2 weeks"],
                arms=arms, experimental_unit=unit,
                tested_scope="prerequisite", specificity_control=spec, span=exp_span,
            ),
        )
        exp = _expected_cells(control=ctrl, specificity_control=spec, pseudorepl=pseudo)
        add_case(
            "translational_cells",
            {
                "system": "cells", "claim_species": "human", "control": ctrl, "randomization": "not_applicable",
                "blinding": "not_applicable", "endpoint": "surrogate", "duration": "weeks", "sample_size": sz,
                "specificity_control": spec, "pseudoreplication": str(pseudo).lower(),
            },
            hyp_text, card, exp,
        )

    return {
        "name": "experiment-adequacy-threats-grid",
        "version": "v5-2026-12-15",
        "n_cases": len(cases),
        "cases": cases,
    }


def evaluate_grid(grid: dict[str, Any]) -> dict[str, Any]:
    """Run Method v5 (`rules_v5.evaluate` + `threats.checklist_v5`) offline on all 316 synthetic plans."""
    orig_lookup = compounds.lookup
    compounds.lookup = lambda *a, **kw: None
    try:
        preds: dict[str, Any] = {}
        for case in grid["cases"]:
            card = HypothesisCard.model_validate(case["card"])
            cv = ClaimVerification(id="c1", evidence=[], counterevidence=[])
            res = rules_v5.evaluate(
                card,
                [cv],
                implementation=case["implementation"],
                experiment_text=card.decisive_experiment.span or "",
            )
            ck = res.checklist or {}
            domains = dict(ck.get("domains") or {})
            preds[case["case_id"]] = {
                "adequacy": res.adequacy,
                "adequacy_reasons": list(res.adequacy_reasons),
                "worst_domain_risk": res.worst_domain_risk,
                "domains": domains,
                "violated_threats": sorted(ck.get("violated") or []),
                "open_threats": sorted(k for k, v in domains.items() if v != "addressed"),
                "feasibility": res.feasibility,
                "resource_tier": res.resource_tier,
            }
        return {"engine": "rules_v5+threats.checklist_v5", "n_cases": len(preds), "predictions": preds}
    finally:
        compounds.lookup = orig_lookup


def score_grid(grid: dict[str, Any], pred_doc: dict[str, Any]) -> dict[str, Any]:
    """Score exact adequacy, worst-domain risk, domain-level states, and open/violated threat sets by every factor."""
    preds = pred_doc["predictions"]
    adequacy_ok = 0
    threats_ok = 0
    full_ok = 0
    by_factor: dict[str, dict[str, list[bool]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    by_adequacy: dict[str, list[bool]] = collections.defaultdict(list)
    failures: list[dict[str, Any]] = []

    for case in grid["cases"]:
        cid = case["case_id"]
        exp = case["expected"]
        got = preds[cid]
        ad_ok = got["adequacy"] == exp["adequacy"]
        th_ok = (
            got["worst_domain_risk"] == exp["worst_domain_risk"]
            and got["domains"] == exp["domains"]
            and sorted(got["violated_threats"]) == sorted(exp["violated_threats"])
            and sorted(got["open_threats"]) == sorted(exp["open_threats"])
        )
        both = ad_ok and th_ok
        adequacy_ok += int(ad_ok)
        threats_ok += int(th_ok)
        full_ok += int(both)
        by_adequacy[exp["adequacy"]].append(both)
        for fk, fv in case["factors"].items():
            by_factor[fk][str(fv)].append(both)
        if not both:
            failures.append({"case_id": cid, "factors": case["factors"], "expected": exp, "got": got})

    return {
        "n_cases": len(grid["cases"]),
        "adequacy_exact": adequacy_ok,
        "adequacy_rate": round(adequacy_ok / len(grid["cases"]), 4),
        "threats_exact": threats_ok,
        "threats_rate": round(threats_ok / len(grid["cases"]), 4),
        "full_exact": full_ok,
        "full_rate": round(full_ok / len(grid["cases"]), 4),
        "by_adequacy": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_adequacy.items())},
        "by_factor": {
            fk: {fv: {"n": len(vs), "passed": sum(vs), "rate": round(sum(vs) / len(vs), 4)} for fv, vs in sorted(lvls.items())}
            for fk, lvls in sorted(by_factor.items())
        },
        "failures": failures[:20],
    }


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 7 synthetic experiment adequacy & threats grid")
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
        print(f"Built {g['n_cases']} plans -> {args.out} (sha256={_sha256_text(raw)[:12]})")
    elif args.cmd == "evaluate":
        g = json.loads(Path(args.grid).read_text(encoding="utf-8"))
        res = evaluate_grid(g)
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_cases']} plans -> {args.out}")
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
