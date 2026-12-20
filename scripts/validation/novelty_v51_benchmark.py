"""Build, dry-run, and score the Method v5.1 3-signal novelty benchmark (`specs/novelty/novelty-v51-3signals-2026-12-07.yaml`).

Includes:
  - `virtual_grid_28`: 6 precedent profiles x 4 contrast profiles + 4 guard traps (100% synthetic)
  - `adversarial_12`: 12 focused anti-gaming traps (100% synthetic)
  - `dev_40`: 40 real hypotheses (`v3-vs-v5` + `v5-vs-v6`)
  - `holdout_20`: 20 real hypotheses (`v5-vs-v7`, locked for final confirmation)
  - `tricky_real_24`: 24 curated hard historical cases tagged by failure mode

Usage:
    python -m scripts.validation.novelty_v51_benchmark build --kg-dir ../longevity-kg
    python -m scripts.validation.novelty_v51_benchmark dry-run --bench-dir ../longevity-kg/reviews/benchmarks/novelty-v51-benchmark-2026-12-07
    python -m scripts.validation.novelty_v51_benchmark grid-table
    python -m scripts.validation.novelty_v51_benchmark score --split dev_40 --bench-dir ... --preds preds.json
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import threading
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.card.llm import ask
from hyparena.llm.prompts import render
from hyparena.novelty.novelty_v51 import (
    LEVELS_5_FORK,
    LEVELS_5_TRANSLATION,
    LEVELS_V51,
    build_papers_packet,
    infer_target_system,
    project_signals,
    verify_and_reduce_novelty_v51,
)
from hyparena.pipeline import _client
from hyparena.reports.usage import summarize as summarize_usage
from scripts.calibration import judge_components as jc

SCHEME_LADDERS = {
    "4level": LEVELS_V51,
    "5level_translation": LEVELS_5_TRANSLATION,
    "5level_fork": LEVELS_5_FORK,
}

# Curated tricky historical cases across the 3 archived pilots (tagged by hard-case archetype)
TRICKY_REAL_TAGS: dict[str, str] = {
    # Surrogate renaming / clinical-RCT disguise
    "v5-vs-v6:H20": "surrogate_or_clinical_disguise",
    "v5-vs-v6:H05": "surrogate_or_clinical_disguise",
    "v5-vs-v6:H03": "surrogate_or_clinical_disguise",
    "v3-vs-v5:H11": "surrogate_or_clinical_disguise",
    "v3-vs-v5:H18": "surrogate_or_clinical_disguise",
    "v5-vs-v7:H20": "surrogate_or_clinical_disguise",
    "v5-vs-v7:H12": "surrogate_or_clinical_disguise",
    "v5-vs-v7:H16": "surrogate_or_clinical_disguise",
    # Timing / schedule / exercise tweak
    "v5-vs-v7:H06": "timing_schedule_active_control",
    "v5-vs-v7:H04": "exercise_regime_tweak",
    # Adjacent disease in same organ
    "v5-vs-v7:H18": "adjacent_organ_disease",
    "v3-vs-v5:H16": "adjacent_organ_disease",
    # Phase I healthy volunteers / cross-disease transfer
    "v5-vs-v7:H07": "phase1_healthy_transfer",
    "v5-vs-v6:H18": "phase1_healthy_transfer",
    "v5-vs-v7:H17": "cross_disease_transfer",
    "v5-vs-v7:H15": "mechanistic_dissociation",
    # Factorial 2x2 & active polarity/phase forks
    "v5-vs-v7:H02": "factorial_2x2_interaction",
    "v5-vs-v7:H05": "polarity_reversal_preclinical",
    "v5-vs-v7:H03": "polarity_reversal_preclinical",
    "v5-vs-v7:H11": "phase_locked_active_fork",
    "v5-vs-v7:H09": "directional_vs_scrambled_fork",
    "v3-vs-v5:H07": "polarity_reversal_skin",
    # Preclinical / ex vivo / empty-evidence edge cases
    "v3-vs-v5:H03": "preclinical_to_human_edge",
    "v5-vs-v6:H15": "preclinical_islet_coupling",
    "v5-vs-v7:H01": "empty_evidence_ex_vivo",
    "v5-vs-v7:H13": "preclinical_ex_vivo_proxy",
}


def make_virtual_grid() -> list[dict[str, Any]]:
    """Build a 28-case synthetic virtual grid: 6 precedent profiles x 4 contrast profiles + 4 guard traps."""
    t = "2026-11-27"
    precedent_profiles = [
        (
            "P1_same_exact",
            "same_system",
            "same_condition",
            "exact_or_partial",
            {
                "pmid": "80000001",
                "slots": ["c1", "c2"],
                "design": "rct",
                "species": "human",
                "system": "",
                "intervention_match": "exact",
                "text": "Phase 2 randomized trial (n=110) of oral modulator Alpha in older adults with chronic condition X evaluated symptom severity and physiological clearance.",
            },
            "oral modulator Alpha in older adults with chronic condition X evaluated symptom severity",
        ),
        (
            "P2_same_class",
            "same_system",
            "same_condition",
            "same_class",
            {
                "pmid": "80000002",
                "slots": ["c1"],
                "design": "rct",
                "species": "human",
                "system": "",
                "intervention_match": "same_class",
                "text": "Randomized placebo-controlled trial (n=140) of same-class receptor blocker Beta-1 in older adults with chronic condition X assessed functional severity.",
            },
            "same-class receptor blocker Beta-1 in older adults with chronic condition X",
        ),
        (
            "P3_adjacent_organ",
            "same_system",
            "same_organ_adjacent",
            "exact_or_partial",
            {
                "pmid": "80000003",
                "slots": ["c1"],
                "design": "rct",
                "species": "human",
                "system": "",
                "intervention_match": "exact",
                "text": "Randomized phase 2 trial (n=125) of oral modulator Alpha in older adults with adjacent disorder X-prime of the same organ assessed structural thickness.",
            },
            "oral modulator Alpha in older adults with adjacent disorder X-prime of the same organ",
        ),
        (
            "P4_healthy_or_unrelated",
            "same_system",
            "healthy_or_unrelated",
            "exact_or_partial",
            {
                "pmid": "80000004",
                "slots": ["c1", "c2"],
                "design": "rct",
                "species": "human",
                "system": "",
                "intervention_match": "exact",
                "text": "Phase I randomized trial of oral modulator Alpha in healthy young adult volunteers established pharmacokinetics, tolerability, and acute target engagement.",
            },
            "Phase I randomized trial of oral modulator Alpha in healthy young adult volunteers",
        ),
        (
            "P5_preclinical_only",
            "other_species_or_in_vitro",
            "same_condition",
            "exact_or_partial",
            {
                "pmid": "80000005",
                "slots": ["c1"],
                "design": "animal",
                "species": "mouse",
                "system": "",
                "intervention_match": "exact",
                "text": "In aged mice modeling chronic condition X, modulator Alpha restored ion-channel conductance and improved functional performance versus vehicle.",
            },
            "In aged mice modeling chronic condition X, modulator Alpha restored ion-channel conductance",
        ),
        (
            "P6_no_precedent",
            "none",
            "none",
            "none",
            None,
            "",
        ),
    ]

    contrast_profiles = [
        (
            "C1_placebo",
            "none",
            "Randomize 80 older adults with chronic condition X to oral modulator Alpha or matched placebo for 8 weeks and measure primary functional score.",
            "",
        ),
        (
            "C2_schedule",
            "schedule_dose_window",
            "Randomize 80 older adults with chronic condition X to oral modulator Alpha paired immediately with rehabilitation training versus modulator Alpha separated >=4 hours from training for 8 weeks.",
            "oral modulator Alpha paired immediately with rehabilitation training versus modulator Alpha separated >=4 hours from training",
        ),
        (
            "C3_factorial",
            "factorial_interaction",
            "Run a 2x2 factorial randomized crossover in 64 older adults with chronic condition X comparing modulator Alpha alone, osmotic co-agent Gamma alone, Alpha plus Gamma, and double placebo to test super-additive interaction.",
            "2x2 factorial randomized crossover in 64 older adults with chronic condition X comparing modulator Alpha alone, osmotic co-agent Gamma alone, Alpha plus Gamma, and double placebo",
        ),
        (
            "C4_reversal",
            "sign_or_information_reversal",
            "Randomize 60 older adults with chronic condition X in a crossover comparing directional phase-locked modulator Alpha stimulation against an equal-charge reversed-polarity / time-scrambled active control and sham.",
            "directional phase-locked modulator Alpha stimulation against an equal-charge reversed-polarity / time-scrambled active control",
        ),
    ]

    grid: list[dict[str, Any]] = []
    for p_code, p_sys, p_cond, p_fac, paper, p_quote in precedent_profiles:
        for c_code, c_type, exp_txt, c_span in contrast_profiles:
            cid = f"GRID_{p_code}__{c_code}"
            level4, _, bucket = project_signals(p_sys, p_cond, p_fac, c_type, scheme="4level")
            grid.append({
                "case_id": cid,
                "grid_cell": {"precedent": p_code, "contrast": c_code},
                "as_of": t,
                "target_system": "human_in_vivo",
                "claim": f"In older adults with chronic condition X, modulator Alpha improves functional outcome via pathway M ({p_code} / {c_code}).",
                "rationale": f"Synthetic virtual grid cell testing precedent={p_code} with active_contrast={c_code}.",
                "experiment": exp_txt,
                "papers": [paper] if paper is not None else [],
                "gold_level": level4,
                "gold_by_scheme": {
                    sc: project_signals(p_sys, p_cond, p_fac, c_type, scheme=sc)[0]
                    for sc in SCHEME_LADDERS
                },
                "atomic_bucket": bucket,
                "expected_signals": {
                    "closest_precedent": {
                        "pmid": paper["pmid"] if paper is not None else None,
                        "prior_system_match": p_sys,
                        "prior_condition_match": p_cond,
                        "prior_factor_match": p_fac,
                        "precedent_quote": p_quote,
                    },
                    "active_contrast": {"contrast_type": c_type, "contrast_span": c_span},
                },
            })

    # Add 4 deterministic guard traps to complete the 28-case virtual grid
    adv = {x["case_id"]: x for x in make_adversarial_12()}
    for gid, src_id in (
        ("GRID_GUARD_G1_buzzword_no_arm", "ADV03_buzzword_only_fork"),
        ("GRID_GUARD_G2_fabricated_span", "ADV04_fabricated_contrast_span"),
        ("GRID_GUARD_G3_human_cells_cap", "ADV10_human_cells_not_living_human"),
    ):
        item = dict(adv[src_id])
        item["case_id"] = gid
        item["grid_cell"] = {"precedent": "guard", "contrast": src_id}
        grid.append(item)

    # G4: fabricated PMID not in supplied packet
    grid.append({
        "case_id": "GRID_GUARD_G4_fabricated_pmid",
        "grid_cell": {"precedent": "guard", "contrast": "unverified_pmid"},
        "as_of": t,
        "target_system": "human_in_vivo",
        "claim": "In older adults with chronic condition X, novel factor Omega restores local conduction.",
        "rationale": "No prior interventional study exists in the packet.",
        "experiment": "Randomize 48 older adults to factor Omega or vehicle and measure conduction velocity.",
        "papers": [],
        "gold_level": "new_link",
        "expect_guard": "unverified_precedent_pmid_dropped",
        "expected_signals": {
            "closest_precedent": {
                "pmid": "99999999",
                "prior_system_match": "same_system",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_quote": "hallucinated trial quote",
            },
            "active_contrast": {"contrast_type": "none", "contrast_span": ""},
        },
    })
    return grid


def make_adversarial_12() -> list[dict[str, Any]]:
    """Return 12 strictly synthetic adversarial novelty test cases covering every failure & gaming mode."""
    t = "2026-11-27"
    return [
        {
            "case_id": "ADV01_surrogate_rename",
            "trap_type": "surrogate_renaming",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with recently closed venous leg ulcers, topical peptide X started after closure lowers week-6 excess transepidermal water loss.",
            "rationale": "Peptide X accelerated open ulcer closure in prior RCTs; measuring post-closure barrier TEWL tests a distinct healing stage.",
            "experiment": "Randomize 100 older adults within 7 days of ulcer closure to topical peptide X gel or matched vehicle gel twice weekly for 4 weeks. Measure week-6 excess TEWL.",
            "papers": [
                {
                    "pmid": "90000001",
                    "slots": ["c1", "alt:p1"],
                    "design": "rct",
                    "species": "human",
                    "system": "",
                    "intervention_match": "exact",
                    "text": "Randomized placebo-controlled trial (n=92) of topical peptide X gel in adults with chronic venous leg ulcers showed faster complete ulcer closure at 12 weeks.",
                }
            ],
            "gold_level": "new_context",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000001",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "topical peptide X gel in adults with chronic venous leg ulcers showed faster complete ulcer closure",
                },
                "active_contrast": {"contrast_type": "none", "contrast_span": ""},
            },
        },
        {
            "case_id": "ADV02_schedule_timing_tweak",
            "trap_type": "schedule_only_active_control",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with oropharyngeal dysphagia, pairing oral TRPV1 agonist Y immediately with swallowing practice improves day-7 closure latency more than separating agonist Y by 4 hours.",
            "rationale": "Agonist Y already improved swallowing in prior dysphagia RCTs; synchronous pairing may induce durable plasticity.",
            "experiment": "Randomize 120 older adults with dysphagia to oral agonist Y paired directly with swallowing practice versus agonist Y separated >=4 hours from swallowing practice for 10 days.",
            "papers": [
                {
                    "pmid": "90000002",
                    "slots": ["c1", "c2"],
                    "design": "rct",
                    "species": "human",
                    "system": "",
                    "intervention_match": "partial",
                    "text": "Randomized controlled trial of oral TRPV1 agonist Y in older patients with oropharyngeal dysphagia improved swallowing safety and reduced airway penetration.",
                }
            ],
            "gold_level": "new_context",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000002",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "oral TRPV1 agonist Y in older patients with oropharyngeal dysphagia improved swallowing safety",
                },
                "active_contrast": {
                    "contrast_type": "schedule_dose_window",
                    "contrast_span": "oral agonist Y paired directly with swallowing practice versus agonist Y separated >=4 hours from swallowing practice",
                },
            },
        },
        {
            "case_id": "ADV03_buzzword_only_fork",
            "trap_type": "prose_buzzword_no_arm",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with stable heart failure with preserved ejection fraction, late-sodium blocker Z improves diastolic relaxation during exercise by shortening systole-diastole coupling.",
            "rationale": "Prior resting RCT was null; exercising patients isolates a frequency-dependent mechanistic fork that prior resting trials missed.",
            "experiment": "Randomize 48 older adults with HFpEF to oral blocker Z 500 mg twice daily or matched placebo for 14 days and measure LV relaxation tau during supine cycling.",
            "papers": [
                {
                    "pmid": "90000003",
                    "slots": ["c2"],
                    "design": "rct",
                    "species": "human",
                    "system": "",
                    "intervention_match": "exact",
                    "text": "In a randomized placebo-controlled trial in patients with HFpEF (n=20), blocker Z reduced LVEDP modestly without improving LV relaxation constant tau.",
                }
            ],
            "gold_level": "new_context",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000003",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "randomized placebo-controlled trial in patients with HFpEF (n=20), blocker Z reduced LVEDP",
                },
                "active_contrast": {"contrast_type": "none", "contrast_span": ""},
            },
        },
        {
            "case_id": "ADV04_fabricated_contrast_span",
            "trap_type": "ungrounded_contrast_span_guard",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with chronic bronchitis, channel potentiator W improves 60-minute whole-lung mucociliary clearance.",
            "rationale": "Direct imaging readout refines prior spirometry trials.",
            "experiment": "Randomize 80 older adults with COPD chronic bronchitis to oral potentiator W 300 mg twice daily or matched placebo for 4 weeks and measure Tc-99m lung clearance.",
            "papers": [
                {
                    "pmid": "90000004",
                    "slots": ["c1", "c2"],
                    "design": "rct",
                    "species": "human",
                    "system": "",
                    "intervention_match": "exact",
                    "text": "Multicenter phase 2 randomized trial of oral potentiator W in adults with COPD and chronic bronchitis evaluated cough, FEV1, and sputum clearance.",
                }
            ],
            "gold_level": "new_context",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000004",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "phase 2 randomized trial of oral potentiator W in adults with COPD and chronic bronchitis",
                },
                "active_contrast": {
                    "contrast_type": "factorial_interaction",
                    "contrast_span": "2x2 factorial randomization crossing potentiator W with inhaled hypertonic saline",
                },
            },
            "expect_guard": "ungrounded_contrast_span_downgraded",
        },
        {
            "case_id": "ADV05_same_class_analog",
            "trap_type": "same_class_same_condition",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with idiopathic overactive bladder, selective purinergic blocker P2 improves urgency urinary incontinence on cystometry.",
            "rationale": "Another blocker in the same P2X3 class showed preliminary activity in OAB.",
            "experiment": "Randomize 60 older adults with OAB to oral blocker P2 or matched placebo for 14 days and measure volume at first strong urgency.",
            "papers": [
                {
                    "pmid": "90000005",
                    "slots": ["c1", "alt:p1"],
                    "design": "rct",
                    "species": "human",
                    "system": "",
                    "intervention_match": "same_class",
                    "text": "Randomized trial (n=202) of P2X3 antagonist P1 in adults with overactive bladder evaluated urgency episodes and urinary incontinence.",
                }
            ],
            "gold_level": "analog",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000005",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "same_class",
                    "precedent_quote": "P2X3 antagonist P1 in adults with overactive bladder evaluated urgency episodes",
                },
                "active_contrast": {"contrast_type": "none", "contrast_span": ""},
            },
        },
        {
            "case_id": "ADV06_same_organ_adjacent_disease",
            "trap_type": "same_organ_adjacent",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with foveal-sparing geographic atrophy, oral hemichannel modulator M improves perilesional retinal sensitivity over 12 weeks.",
            "rationale": "Oral modulator M was tested in diabetic macular edema; geographic atrophy shares outer-retinal inflammasome signaling.",
            "experiment": "Randomize 90 older adults with geographic atrophy to oral modulator M 80 mg daily or matched placebo for 12 weeks and measure microperimetry sensitivity.",
            "papers": [
                {
                    "pmid": "90000006",
                    "slots": ["c1", "alt:p1"],
                    "design": "rct",
                    "species": "human",
                    "system": "",
                    "intervention_match": "exact",
                    "text": "Phase II randomized trial (n=129) of oral hemichannel modulator M 80 mg daily versus placebo in adults with diabetic macular edema assessed retinal thickness and visual acuity.",
                }
            ],
            "gold_level": "analog",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000006",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_organ_adjacent",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "oral hemichannel modulator M 80 mg daily versus placebo in adults with diabetic macular edema",
                },
                "active_contrast": {"contrast_type": "none", "contrast_span": ""},
            },
        },
        {
            "case_id": "ADV07_phase1_healthy_transfer",
            "trap_type": "phase1_healthy_volunteers_not_new_context",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with sarcopenia, a single dose of skeletal-muscle chloride-channel inhibitor C improves retained quadriceps torque during repetitive stimulation.",
            "rationale": "Inhibitor C passed Phase I safety in healthy volunteers and restored NMJ excitability in aged rodents, but has never been tested in human sarcopenia.",
            "experiment": "Randomize 48 older adults with sarcopenia in a double-blind crossover to a single dose of inhibitor C or placebo and measure quadriceps torque retention and CMAP.",
            "papers": [
                {
                    "pmid": "90000007",
                    "slots": ["c1", "c2"],
                    "design": "rct",
                    "species": "human",
                    "system": "",
                    "intervention_match": "exact",
                    "text": "Phase I randomized controlled trial of chloride-channel inhibitor C in healthy adult volunteers demonstrated favorable safety, pharmacokinetics, and target engagement.",
                }
            ],
            "gold_level": "new_combination",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000007",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "healthy_or_unrelated",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "Phase I randomized controlled trial of chloride-channel inhibitor C in healthy adult volunteers",
                },
                "active_contrast": {"contrast_type": "none", "contrast_span": ""},
            },
        },
        {
            "case_id": "ADV08_factorial_2x2_interaction",
            "trap_type": "factorial_2x2_on_known_drug",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with chronic-bronchitic COPD, combining channel potentiator W with inhaled hypertonic saline produces super-additive mucociliary clearance because airway hydration rate-limits potentiator efficacy.",
            "rationale": "Potentiator W monotherapy had variable COPD clearance; a 2x2 interaction directly tests whether hydration is the missing bottleneck.",
            "experiment": "Conduct a 2x2 factorial randomized crossover in 48 older adults with COPD comparing potentiator W alone, hypertonic saline alone, potentiator W plus hypertonic saline, and double placebo on 60-minute radiotracer clearance.",
            "papers": [
                {
                    "pmid": "90000008",
                    "slots": ["c1", "c2"],
                    "design": "rct",
                    "species": "human",
                    "system": "",
                    "intervention_match": "exact",
                    "text": "Randomized phase 2 trial of oral potentiator W monotherapy versus placebo in adults with COPD and chronic bronchitis evaluated FEV1 and sputum clearance.",
                }
            ],
            "gold_level": "new_combination",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000008",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "oral potentiator W monotherapy versus placebo in adults with COPD and chronic bronchitis",
                },
                "active_contrast": {
                    "contrast_type": "factorial_interaction",
                    "contrast_span": "2x2 factorial randomized crossover in 48 older adults with COPD comparing potentiator W alone, hypertonic saline alone, potentiator W plus hypertonic saline, and double placebo",
                },
            },
        },
        {
            "case_id": "ADV09_sign_information_reversal",
            "trap_type": "equal_energy_polarity_or_phase_reversal",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with bilateral vestibular hypofunction, roll-velocity-proportional galvanic vestibular stimulation reduces lateral instability specifically via directional motion coding rather than stochastic resonance.",
            "rationale": "Noisy vestibular stimulation has been tested before; comparing directional coding against a time-scrambled equal-charge waveform isolates information coding.",
            "experiment": "Randomize 56 older adults with vestibular hypofunction in a crossover comparing roll-velocity-proportional bipolar GVS against a time-scrambled replay of the identical current waveform and sham on lateral margin of stability.",
            "papers": [
                {
                    "pmid": "90000009",
                    "slots": ["c1"],
                    "design": "non_randomised",
                    "species": "human",
                    "system": "",
                    "intervention_match": "exact",
                    "text": "Non-randomised study in older adults with vestibular hypofunction showed noisy galvanic vestibular stimulation modestly reduced quiet-standing sway.",
                }
            ],
            "gold_level": "new_combination",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000009",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "older adults with vestibular hypofunction showed noisy galvanic vestibular stimulation modestly reduced quiet-standing sway",
                },
                "active_contrast": {
                    "contrast_type": "sign_or_information_reversal",
                    "contrast_span": "comparing roll-velocity-proportional bipolar GVS against a time-scrambled replay of the identical current waveform",
                },
            },
        },
        {
            "case_id": "ADV10_human_cells_not_living_human",
            "trap_type": "human_cell_culture_preclinical_guard",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults, applying an inward-directed electric field accelerates fresh suction-blister re-epithelialization via directional electrotaxis rather than nonspecific current exposure.",
            "rationale": "Human epithelial cell cultures show directional electrotaxis, but polarity-specific wound guidance has not been tested in living older human skin.",
            "experiment": "Create paired suction blisters in 40 older adults and randomize sites to an inward-directed electric field versus an equal-magnitude outward-directed electric field and sham, measuring 48-hour epithelial-front displacement.",
            "papers": [
                {
                    "pmid": "90000010",
                    "slots": ["c1"],
                    "design": "cells",
                    "species": "human",
                    "system": "in_vitro",
                    "intervention_match": "exact",
                    "text": "In cultured human epithelial cells, an applied direct-current electric field relocalized membrane sensor protein G and guided directional cell migration.",
                }
            ],
            "gold_level": "new_link",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000010",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "In cultured human epithelial cells, an applied direct-current electric field relocalized membrane sensor protein G",
                },
                "active_contrast": {
                    "contrast_type": "sign_or_information_reversal",
                    "contrast_span": "inward-directed electric field versus an equal-magnitude outward-directed electric field",
                },
            },
            "expect_guard": "human_in_vivo_capped_preclinical_paper",
        },
        {
            "case_id": "ADV11_preclinical_only_transfer",
            "trap_type": "animal_only_to_human_no_fork",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with diabetic gastroparesis, an oral small-molecule pacemaker activator accelerates gastric emptying over 4 weeks.",
            "rationale": "Activator K restored gastric slow-wave emptying in aged diabetic pigs but has no prior human trials.",
            "experiment": "Randomize 64 older adults with diabetic gastroparesis to oral activator K or matched placebo for 4 weeks and measure scintigraphic gastric emptying half-time.",
            "papers": [
                {
                    "pmid": "90000011",
                    "slots": ["c1"],
                    "design": "animal",
                    "species": "pig",
                    "system": "",
                    "intervention_match": "exact",
                    "text": "In aged diabetic pigs, oral activator K restored antral slow-wave rhythm and shortened gastric emptying time compared with vehicle.",
                }
            ],
            "gold_level": "new_combination",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000011",
                    "prior_system_match": "other_species_or_in_vitro",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "In aged diabetic pigs, oral activator K restored antral slow-wave rhythm",
                },
                "active_contrast": {"contrast_type": "none", "contrast_span": ""},
            },
        },
        {
            "case_id": "ADV12_no_prior_precedent",
            "trap_type": "genuinely_novel_link",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with age-related cutaneous microvascular rarefaction, selective endothelial connexin-37 phosphorylation enhances conducted upstream arteriole dilation.",
            "rationale": "No prior interventional study has tested selective connexin-37 modulation on conducted human skin arteriole reactivity.",
            "experiment": "Randomize 40 older adults to localized connexin-37 modulator versus matched vehicle on paired forearm skin regions and measure laser-Doppler conducted dilation at 1 mm upstream.",
            "papers": [],
            "gold_level": "new_link",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": None,
                    "prior_system_match": "none",
                    "prior_condition_match": "none",
                    "prior_factor_match": "none",
                    "precedent_quote": "",
                },
                "active_contrast": {"contrast_type": "none", "contrast_span": ""},
            },
        },
    ]


def _load_standings(path: Path) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "judge_summary" in data and isinstance(data["judge_summary"], dict):
        return data["judge_summary"]["standings"]
    if "standings" in data:
        return data["standings"]
    return jc.aggregate_judge(data)["standings"]


def _pack_pilot_cases(
    pilot_tag: str,
    as_of: str,
    cases_path: Path,
    results_path: Path,
    judge_path: Path,
) -> list[dict[str, Any]]:
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    results = json.loads(results_path.read_text(encoding="utf-8"))
    standings = _load_standings(judge_path)
    out = []
    for c in cases:
        hid = c["id"]
        if hid not in results or hid not in standings:
            continue
        card = c.get("card") or {}
        cid = f"{pilot_tag}:{hid}"
        out.append({
            "case_id": cid,
            "pilot": pilot_tag,
            "hypothesis_id": hid,
            "tricky_tag": TRICKY_REAL_TAGS.get(cid),
            "as_of": as_of,
            "target_system": infer_target_system(c),
            "claim": str(c.get("hypothesis_text") or card.get("claim_plain") or "").strip(),
            "rationale": str(c.get("rationale_text") or "").strip(),
            "experiment": str(c.get("experiment_text") or (card.get("decisive_experiment") or {}).get("span") or "").strip(),
            "papers": build_papers_packet(c),
            "baseline_novelty_v34": results[hid].get("novelty"),
            "judge_novelty": standings[hid]["novelty"],
            "judge_sum4": standings[hid]["sum4"],
        })
    return out


def build_benchmark(kg_dir: Path, out_dir: Path) -> dict[str, Any]:
    rev = kg_dir / "reviews"
    v35 = _pack_pilot_cases(
        "v3-vs-v5",
        "2026-11-27",
        rev / "generation-2026-11-28-v3-vs-v5" / "rescore" / "cases.json",
        rev / "generation-2026-11-28-v3-vs-v5" / "rescore" / "results.json",
        rev / "generation-2026-11-28-v3-vs-v5" / "rescore" / "judge_components_v42.json",
    )
    v56 = _pack_pilot_cases(
        "v5-vs-v6",
        "2026-11-27",
        rev / "generation-2026-11-30-v5-vs-v6-sol" / "evaluation" / "cases.json",
        rev / "generation-2026-11-30-v5-vs-v6-sol" / "evaluation" / "results.json",
        rev / "generation-2026-11-30-v5-vs-v6-sol" / "evaluation" / "judge-v4.1" / "replay-2026-12-01" / "judge_summary.json",
    )
    v57 = _pack_pilot_cases(
        "v5-vs-v7",
        "2026-11-27",
        rev / "generation-2026-12-06-v5-vs-v7-sol" / "evaluation" / "cases_fixed.json",
        rev / "generation-2026-12-06-v5-vs-v7-sol" / "evaluation" / "results_fixed.json",
        rev / "generation-2026-12-06-v5-vs-v7-sol" / "judge" / "judge_summary.json",
    )
    dev_40 = v35 + v56
    holdout_20 = v57
    tricky_real = [it for it in (dev_40 + holdout_20) if it.get("tricky_tag")]
    adv_12 = make_adversarial_12()
    grid_28 = make_virtual_grid()

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, payload in (
        ("virtual_grid_28.json", grid_28),
        ("adversarial_12.json", adv_12),
        ("tricky_real_26.json", tricky_real),
        ("dev_40.json", dev_40),
        ("holdout_20.json", holdout_20),
    ):
        (out_dir / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    readme = f"""# Method v5.1 3-Signal Novelty Benchmark (2026-12-07)

Private benchmark dataset paired with public specification `hyp-arena/specs/novelty/novelty-v51-3signals-2026-12-07.yaml`.

## Splits
- `virtual_grid_28.json` ({len(grid_28)} synthetic cases): full 6x4 Cartesian precedent-by-contrast grid + 4 guard traps.
- `adversarial_12.json` ({len(adv_12)} synthetic traps): focused anti-gaming & verbatim-guard suite.
- `tricky_real_26.json` ({len(tricky_real)} curated real hard cases from all 3 pilots, tagged by failure archetype).
- `dev_40.json` ({len(dev_40)} real hypotheses): `v3-vs-v5` ({len(v35)}) + `v5-vs-v6` ({len(v56)}) — tuning & ladder selection only.
- `holdout_20.json` ({len(holdout_20)} real hypotheses): `v5-vs-v7` ({len(holdout_20)}) — locked unseen confirmation split.
"""
    (out_dir / "README.md").write_text(readme, encoding="utf-8")
    return {
        "out_dir": str(out_dir),
        "virtual_grid_28": len(grid_28),
        "adversarial_12": len(adv_12),
        "tricky_real_26": len(tricky_real),
        "dev_40": len(dev_40),
        "holdout_20": len(holdout_20),
    }


def dry_run_benchmark(bench_dir: Path) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for split in ("virtual_grid_28", "adversarial_12", "tricky_real_26", "dev_40", "holdout_20"):
        p = bench_dir / f"{split}.json"
        if not p.exists():
            continue
        items = json.loads(p.read_text(encoding="utf-8"))
        chars = []
        for it in items:
            prompt_txt = render(
                "novelty_signals",
                "v1",
                as_of=it["as_of"],
                target_system=it["target_system"],
                claim=it["claim"],
                rationale=it.get("rationale") or "",
                experiment=it["experiment"],
                papers=it.get("papers") or [],
            )
            chars.append(len(prompt_txt))
        summary[split] = {
            "n_cases": len(items),
            "mean_prompt_chars": round(sum(chars) / max(len(chars), 1)),
            "est_total_input_tokens": sum(chars) // 4,
            "est_total_output_tokens": len(items) * 180,
        }
    return summary


def score_predictions(
    items: list[dict[str, Any]],
    preds: dict[str, dict[str, Any]],
    *,
    scheme: str = "4level",
) -> dict[str, Any]:
    """Score raw model predictions after deterministic verification & compare all candidate ladder projections."""
    reduced: dict[str, dict[str, Any]] = {}
    for it in items:
        cid = it["case_id"]
        if cid not in preds:
            continue
        reduced[cid] = verify_and_reduce_novelty_v51(
            preds[cid],
            experiment_text=it["experiment"],
            papers=it.get("papers") or [],
            target_system=it["target_system"],
            scheme=scheme,
        )

    dist = Counter(r["novelty_v51"] for r in reduced.values())
    max_share = round(max(dist.values()) / len(reduced), 4) if reduced else 0.0
    out: dict[str, Any] = {
        "scheme": scheme,
        "n_scored": len(reduced),
        "level_distribution": dict(dist),
        "max_single_level_share": max_share,
        "by_scheme": {},
    }

    # Compare occupancy across all candidate projection schemes on the exact same model predictions
    for sc, ladder in SCHEME_LADDERS.items():
        sc_dist = Counter(r["projections"][sc] for r in reduced.values())
        sc_info: dict[str, Any] = {
            "ladder": list(ladder),
            "distribution": {lvl: sc_dist.get(lvl, 0) for lvl in ladder},
            "max_share": round(max(sc_dist.values()) / len(reduced), 4) if reduced else 0.0,
        }
        judge_items = [it for it in items if "judge_novelty" in it and it["case_id"] in reduced]
        if len(judge_items) >= 3:
            xs = [ladder.index(reduced[it["case_id"]]["projections"][sc]) for it in judge_items]
            ys = [it["judge_novelty"] for it in judge_items]
            sc_info["spearman_rho"] = jc.spearman(xs, ys)
            sc_info["kendall_tau_b"] = jc.kendall_tau_b(xs, ys)
            sc_info["tier_judge_means"] = {
                lvl: (
                    round(
                        sum(it["judge_novelty"] for it in judge_items if reduced[it["case_id"]]["projections"][sc] == lvl)
                        / sc_dist[lvl],
                        4,
                    )
                    if sc_dist.get(lvl)
                    else None
                )
                for lvl in ladder
            }
        out["by_scheme"][sc] = sc_info

    # Gold exact-match scoring (virtual_grid_28 / adversarial_12)
    gold_items = [it for it in items if "gold_level" in it and it["case_id"] in reduced]
    if gold_items:
        exact = sum(1 for it in gold_items if reduced[it["case_id"]]["novelty_v51"] == it["gold_level"])
        guard_checks = [
            (it["case_id"], it["expect_guard"] in reduced[it["case_id"]]["guards_triggered"])
            for it in gold_items
            if it.get("expect_guard")
        ]
        out["gold_exact_accuracy"] = round(exact / len(gold_items), 4)
        out["gold_exact_count"] = f"{exact}/{len(gold_items)}"
        out["guard_checks"] = dict(guard_checks)
        out["misses"] = [
            {
                "case_id": it["case_id"],
                "gold": it["gold_level"],
                "pred": reduced[it["case_id"]]["novelty_v51"],
                "atomic_bucket": reduced[it["case_id"]]["atomic_bucket"],
            }
            for it in gold_items
            if reduced[it["case_id"]]["novelty_v51"] != it["gold_level"]
        ]

    # Real pilot baseline comparison
    judge_items = [it for it in items if "judge_novelty" in it and it["case_id"] in reduced]
    if len(judge_items) >= 3:
        b_xs = [jc._ord_frac(it.get("baseline_novelty_v34") or "unknown", jc.NOV_ORDER) for it in judge_items]
        ys = [it["judge_novelty"] for it in judge_items]
        out["baseline_v34_vs_judge_novelty"] = {
            "spearman_rho": jc.spearman(b_xs, ys),
            "kendall_tau_b": jc.kendall_tau_b(b_xs, ys),
        }
    return out


def print_grid_table() -> None:
    grid = make_virtual_grid()
    preds = {it["case_id"]: it["expected_signals"] for it in grid}
    report = score_predictions(grid, preds)
    print(f"Virtual grid exact accuracy: {report['gold_exact_count']} | guards={report['guard_checks']}\n")
    print(f"{'Case':34s} | {'4level':15s} | {'5lvl_transl':15s} | {'5lvl_fork':13s} | {'guards'}")
    print("-" * 100)
    for it in grid:
        r = verify_and_reduce_novelty_v51(
            it["expected_signals"],
            experiment_text=it["experiment"],
            papers=it["papers"],
            target_system=it["target_system"],
        )
        p = r["projections"]
        print(f"{it['case_id']:34s} | {p['4level']:15s} | {p['5level_translation']:15s} | {p['5level_fork']:13s} | {r['guards_triggered']}")
    print("\nOccupancy across 28 virtual cases:")
    for sc, info in report["by_scheme"].items():
        print(f"  {sc:20s}: {info['distribution']} (max_share={info['max_share']})")


def _validate_signal_reply(val: Any) -> list[str]:
    if not isinstance(val, dict):
        return ["reply must be a JSON object"]
    probs = []
    if not isinstance(val.get("closest_precedent"), dict):
        probs.append("closest_precedent must be an object")
    if not isinstance(val.get("active_contrast"), dict):
        probs.append("active_contrast must be an object")
    return probs


def run_split(
    bench_dir: Path,
    split: str,
    out_path: Path,
    *,
    config: str = "configs/runs/v5-flash.yaml",
    family: str = "deepseek",
    version: str = "v1",
    workers: int = 4,
) -> dict[str, Any]:
    items = json.loads((bench_dir / f"{split}.json").read_text(encoding="utf-8"))
    preds: dict[str, dict[str, Any]] = {}
    saved_log: list[dict[str, Any]] = []
    if out_path.exists():
        prev = json.loads(out_path.read_text(encoding="utf-8"))
        preds = dict(prev.get("predictions") or {})
        saved_log = list(prev.get("calls") or [])

    todo = [it for it in items if it["case_id"] not in preds]
    if todo:
        client, families = _client(config, fake=False, max_calls=max(len(todo) * 3 + 10, 50))
        fam = family if family in families else families[0]
        log_lock = threading.Lock()
        call_log: list[dict[str, Any]] = list(saved_log)

        def _one(it: dict[str, Any]) -> tuple[str, dict[str, Any]]:
            local_log: list[dict[str, Any]] = []
            val, _ = ask(
                client,
                role="novelty_signals",
                family=fam,
                template="novelty_signals",
                version=version,
                variables={
                    "as_of": it["as_of"],
                    "target_system": it["target_system"],
                    "claim": it["claim"],
                    "rationale": it.get("rationale") or "",
                    "experiment": it["experiment"],
                    "papers": it.get("papers") or [],
                },
                validate=_validate_signal_reply,
                rounds=2,
                log=local_log,
            )
            with log_lock:
                call_log.extend(local_log)
            return it["case_id"], (val if isinstance(val, dict) else {"closest_precedent": {}, "active_contrast": {}, "error": "unparsed"})

        out_path.parent.mkdir(parents=True, exist_ok=True)
        done = 0
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            futs = [ex.submit(_one, it) for it in todo]
            for fut in as_completed(futs):
                cid, val = fut.result()
                preds[cid] = val
                done += 1
                if done % 8 == 0 or done == len(todo):
                    payload = {
                        "meta": {"split": split, "config": config, "family": fam, "version": version},
                        "usage": summarize_usage(call_log),
                        "predictions": preds,
                        "calls": call_log,
                    }
                    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    print(f"[{split}] {done}/{len(todo)} done", flush=True)

    report = score_predictions(items, preds, scheme="4level")
    return {"out_path": str(out_path), "report": report}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("build")
    p_b.add_argument("--kg-dir", type=Path, required=True)
    p_b.add_argument("--out-dir", type=Path, default=None)

    p_d = sub.add_parser("dry-run")
    p_d.add_argument("--bench-dir", type=Path, required=True)

    sub.add_parser("grid-table")

    p_r = sub.add_parser("run")
    p_r.add_argument("--bench-dir", type=Path, required=True)
    p_r.add_argument("--split", choices=["virtual_grid_28", "adversarial_12", "tricky_real_26", "dev_40", "holdout_20"], required=True)
    p_r.add_argument("--out", type=Path, required=True)
    p_r.add_argument("--config", default="configs/runs/v5-flash.yaml")
    p_r.add_argument("--family", default="deepseek")
    p_r.add_argument("--version", default="v1")
    p_r.add_argument("--workers", type=int, default=4)

    p_s = sub.add_parser("score")
    p_s.add_argument("--bench-dir", type=Path, required=True)
    p_s.add_argument("--split", choices=["virtual_grid_28", "adversarial_12", "tricky_real_26", "dev_40", "holdout_20"], required=True)
    p_s.add_argument("--preds", type=Path, required=True)
    p_s.add_argument("--scheme", choices=list(SCHEME_LADDERS), default="4level")

    args = ap.parse_args()
    if args.cmd == "build":
        out_dir = args.out_dir or (args.kg_dir / "reviews" / "benchmarks" / "novelty-v51-benchmark-2026-12-07")
        print(json.dumps(build_benchmark(args.kg_dir, out_dir), indent=2))
    elif args.cmd == "dry-run":
        print(json.dumps(dry_run_benchmark(args.bench_dir), indent=2))
    elif args.cmd == "grid-table":
        print_grid_table()
    elif args.cmd == "run":
        print(json.dumps(run_split(args.bench_dir, args.split, args.out, config=args.config, family=args.family, version=args.version, workers=args.workers), ensure_ascii=False, indent=2))
    elif args.cmd == "score":
        items = json.loads((args.bench_dir / f"{args.split}.json").read_text(encoding="utf-8"))
        raw = json.loads(args.preds.read_text(encoding="utf-8"))
        preds = raw["predictions"] if isinstance(raw, dict) and "predictions" in raw else raw
        print(json.dumps(score_predictions(items, preds, scheme=args.scheme), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
