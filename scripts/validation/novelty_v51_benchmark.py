"""Build, dry-run, and score the Method v5.1 3-signal novelty benchmark (`specs/novelty/novelty-v51-3signals-2026-12-07.yaml`).

Usage:
    python -m scripts.validation.novelty_v51_benchmark build --kg-dir ../longevity-kg
    python -m scripts.validation.novelty_v51_benchmark dry-run --bench-dir ../longevity-kg/reviews/novelty-v51-benchmark-2026-12-07
    python -m scripts.validation.novelty_v51_benchmark score --split adversarial_12 --bench-dir ... --preds preds.json
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.llm.prompts import render
from hyparena.novelty.novelty_v51 import (
    LEVELS_V51,
    build_papers_packet,
    infer_target_system,
    verify_and_reduce_novelty_v51,
)
from scripts.calibration import judge_components as jc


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
            "gold_level": "incremental",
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
            "gold_level": "incremental",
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
            "gold_level": "incremental",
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
            "gold_level": "incremental",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000004",
                    "prior_system_match": "same_system",
                    "prior_condition_match": "same_condition",
                    "prior_factor_match": "exact_or_partial",
                    "precedent_quote": "phase 2 randomized trial of oral potentiator W in adults with COPD and chronic bronchitis",
                },
                # Simulated adversarial hallucinated contrast_span that code guard MUST downgrade to none -> incremental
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
            "gold_level": "analog_or_adjacent",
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
            "gold_level": "analog_or_adjacent",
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
            "trap_type": "phase1_healthy_volunteers_not_incremental",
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
            "gold_level": "substantive_new",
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
            "gold_level": "substantive_new",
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
            "gold_level": "substantive_new",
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
            "gold_level": "novel_link",
            "expected_signals": {
                "closest_precedent": {
                    "pmid": "90000010",
                    # Even if an LLM mistakenly writes same_system because species==human, code guard MUST cap to other_species_or_in_vitro!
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
            "gold_level": "substantive_new",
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
            "gold_level": "novel_link",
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
        out.append({
            "case_id": f"{pilot_tag}:{hid}",
            "pilot": pilot_tag,
            "hypothesis_id": hid,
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
    adv_12 = make_adversarial_12()

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, payload in (
        ("dev_40.json", dev_40),
        ("holdout_20.json", holdout_20),
        ("adversarial_12.json", adv_12),
    ):
        (out_dir / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    readme = f"""# Method v5.1 3-Signal Novelty Benchmark (2026-12-07)

Private benchmark dataset paired with public specification `hyp-arena/specs/novelty/novelty-v51-3signals-2026-12-07.yaml`.

## Splits
- `dev_40.json` ({len(dev_40)} real hypotheses): `v3-vs-v5` ({len(v35)}) + `v5-vs-v6` ({len(v56)}) — tuning & prompt iteration only.
- `holdout_20.json` ({len(holdout_20)} real hypotheses): `v5-vs-v7` ({len(holdout_20)}) — locked unseen confirmation split.
- `adversarial_12.json` ({len(adv_12)} synthetic traps): anti-gaming & verbatim-guard verification (surrogate renaming, schedule-only active control, prose buzzword fork, fabricated contrast span, same-class analog, adjacent organ disease, Phase I healthy volunteers, 2x2 factorial interaction, polarity/phase reversal, human cell culture trap, preclinical transfer, no prior precedent).
"""
    (out_dir / "README.md").write_text(readme, encoding="utf-8")
    return {"out_dir": str(out_dir), "dev_40": len(dev_40), "holdout_20": len(holdout_20), "adversarial_12": len(adv_12)}


def dry_run_benchmark(bench_dir: Path) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for split in ("adversarial_12", "dev_40", "holdout_20"):
        items = json.loads((bench_dir / f"{split}.json").read_text(encoding="utf-8"))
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
        est_input_tokens = sum(chars) // 4
        summary[split] = {
            "n_cases": len(items),
            "mean_prompt_chars": round(sum(chars) / max(len(chars), 1)),
            "est_total_input_tokens": est_input_tokens,
            "est_total_output_tokens": len(items) * 180,
        }
    return summary


def score_predictions(items: list[dict[str, Any]], preds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Score raw model predictions after deterministic verification & reduction."""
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
        )

    dist = Counter(r["novelty_v51"] for r in reduced.values())
    max_share = round(max(dist.values()) / len(reduced), 4) if reduced else 0.0
    out: dict[str, Any] = {
        "n_scored": len(reduced),
        "level_distribution": dict(dist),
        "max_single_level_share": max_share,
    }

    # Adversarial gold exact-match scoring
    gold_items = [it for it in items if "gold_level" in it and it["case_id"] in reduced]
    if gold_items:
        exact = sum(1 for it in gold_items if reduced[it["case_id"]]["novelty_v51"] == it["gold_level"])
        guard_checks = [
            (it["case_id"], it["expect_guard"] in reduced[it["case_id"]]["guards_triggered"])
            for it in gold_items
            if it.get("expect_guard")
        ]
        out["adversarial_exact_accuracy"] = round(exact / len(gold_items), 4)
        out["adversarial_exact_count"] = f"{exact}/{len(gold_items)}"
        out["guard_checks"] = dict(guard_checks)
        out["misses"] = [
            {
                "case_id": it["case_id"],
                "gold": it["gold_level"],
                "pred": reduced[it["case_id"]]["novelty_v51"],
                "subtag": reduced[it["case_id"]]["subtag"],
            }
            for it in gold_items
            if reduced[it["case_id"]]["novelty_v51"] != it["gold_level"]
        ]

    # Real pilot correlation against Judge novelty (and baseline v34)
    judge_items = [it for it in items if "judge_novelty" in it and it["case_id"] in reduced]
    if len(judge_items) >= 3:
        xs = [reduced[it["case_id"]]["level_index"] for it in judge_items]
        ys = [it["judge_novelty"] for it in judge_items]
        b_xs = [jc._ord_frac(it.get("baseline_novelty_v34") or "unknown", jc.NOV_ORDER) for it in judge_items]
        tier_means = {}
        for lvl in LEVELS_V51:
            vals = [it["judge_novelty"] for it in judge_items if reduced[it["case_id"]]["novelty_v51"] == lvl]
            tier_means[lvl] = round(sum(vals) / len(vals), 4) if vals else None
        out["v51_vs_judge_novelty"] = {
            "spearman_rho": jc.spearman(xs, ys),
            "kendall_tau_b": jc.kendall_tau_b(xs, ys),
        }
        out["baseline_v34_vs_judge_novelty"] = {
            "spearman_rho": jc.spearman(b_xs, ys),
            "kendall_tau_b": jc.kendall_tau_b(b_xs, ys),
        }
        out["tier_judge_novelty_means"] = tier_means
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("build")
    p_b.add_argument("--kg-dir", type=Path, required=True)
    p_b.add_argument("--out-dir", type=Path, default=None)

    p_d = sub.add_parser("dry-run")
    p_d.add_argument("--bench-dir", type=Path, required=True)

    p_s = sub.add_parser("score")
    p_s.add_argument("--bench-dir", type=Path, required=True)
    p_s.add_argument("--split", choices=["adversarial_12", "dev_40", "holdout_20"], required=True)
    p_s.add_argument("--preds", type=Path, required=True)

    args = ap.parse_args()
    if args.cmd == "build":
        out_dir = args.out_dir or (args.kg_dir / "reviews" / "novelty-v51-benchmark-2026-12-07")
        print(json.dumps(build_benchmark(args.kg_dir, out_dir), indent=2))
    elif args.cmd == "dry-run":
        print(json.dumps(dry_run_benchmark(args.bench_dir), indent=2))
    elif args.cmd == "score":
        items = json.loads((args.bench_dir / f"{args.split}.json").read_text(encoding="utf-8"))
        preds = json.loads(args.preds.read_text(encoding="utf-8"))
        print(json.dumps(score_predictions(items, preds), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
