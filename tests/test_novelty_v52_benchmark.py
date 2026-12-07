"""Unit tests for the expanded 3-layer Method v5.2 novelty benchmark builder (synthetic fixtures only)."""
from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.validation.novelty_v52_expanded_benchmark import (
    aggregate_pilot_judge_novelty,
    build_temporal_pairs,
    parse_registry_trial,
    stratified_sample_bioarena,
    stratified_sample_registry,
)


def test_parse_registry_trial_filters_placebo_and_generic_condition():
    txt = (
        "A trial registered to test the following.\n"
        "Title: Effects of Compound Alpha on Sarcopenia in Older Adults\n"
        "Conditions: Healthy Volunteer; Sarcopenia; Aging\n"
        "Interventions: Matched Placebo (drug): Sugar pill.; Compound Alpha (drug): 50 mg oral daily.\n"
        "Summary: Randomized trial testing Compound Alpha."
    )
    parsed = parse_registry_trial(txt)
    assert parsed is not None
    assert parsed["core_intervention"] == "Compound Alpha"
    assert parsed["core_condition"] == "Sarcopenia"
    assert parsed["intervention_type"] == "drug"
    assert parsed["interventions"] == ["Compound Alpha"]


def test_stratified_registry_and_temporal_pairs_are_disjoint():
    trials = []
    mods = ["drug_bio", "supplement", "device_proc", "behavioral"]
    eras = ["<=2017", "2018-2021", ">=2022"]
    for i in range(60):
        m = mods[i % len(mods)]
        e = eras[i % len(eras)]
        yr = "2016" if e == "<=2017" else ("2020" if e == "2018-2021" else "2024")
        trials.append({
            "case_id": f"ctgov:NCT{10000 + i}",
            "source": "ctgov",
            "source_id": f"NCT{10000 + i}",
            "as_of": f"{yr}-05-01",
            "era_bucket": e,
            "modality_bucket": m,
            "intervention_type": "drug" if m == "drug_bio" else "dietary_supplement",
            "core_intervention": f"Agent_{i:02d}",
            "core_condition": f"Disease_{i % 12}",
            "claim": f"Trial of Agent_{i:02d} in Disease_{i % 12}",
            "rationale": "Synthetic trial.",
        })

    dev, hold = stratified_sample_registry(trials, n_dev=20, n_holdout=10, seed=42)
    assert len(dev) == 20 and len(hold) == 10
    dev_ids = {x["case_id"] for x in dev}
    hold_ids = {x["case_id"] for x in hold}
    assert dev_ids.isdisjoint(hold_ids)

    t_dev, t_hold = build_temporal_pairs(trials, exclude_ids=dev_ids | hold_ids, n_dev=8, n_holdout=4, seed=42)
    assert len(t_dev) == 8 and len(t_hold) == 4
    t_ids = {x["source_case_id"] for x in t_dev + t_hold}
    assert t_ids.isdisjoint(dev_ids | hold_ids)
    assert all(p["t_early"] < p["t_late"] for p in t_dev + t_hold)


def test_stratified_bioarena_covers_quartiles():
    rows = [
        {
            "source_id": f"ba-{i}",
            "author_kind": "AI agent" if i % 2 == 0 else "unknown",
            "written_on": "2026-10-01",
            "source_scores": {"rating": 1800.0 - i * 5.0, "rank": i + 1},
            "text": f"Hypothesis title {i}\n\nDetailed synthetic rationale text for hypothesis number {i} with enough length to pass filter.",
        }
        for i in range(40)
    ]
    dev, hold = stratified_sample_bioarena(rows, n_dev=12, n_holdout=4, seed=7)
    assert len(dev) == 12 and len(hold) == 4
    assert {x["case_id"] for x in dev}.isdisjoint({x["case_id"] for x in hold})
    assert len({x["elo_quartile"] for x in dev + hold}) == 4


def test_aggregate_pilot_judge_novelty_from_raw_pairs():
    import tempfile

    pairs = {"pairs": [{"pair_id": "P1", "hypothesis_ids": ["H01", "H02"]}]}
    judgements = {
        "judgements": [
            {
                "pair_id": "P1",
                "criteria": {
                    "grounding": {"preferred": "tie"},
                    "novelty": {"preferred": "H02"},
                    "benefit": {"preferred": "H01"},
                    "testability": {"preferred": "tie"},
                },
            }
        ]
    }
    with tempfile.TemporaryDirectory() as td:
        tp = Path(td)
        pp = tp / "pairs.json"
        jp = tp / "judge.json"
        pp.write_text(json.dumps(pairs), encoding="utf-8")
        jp.write_text(json.dumps(judgements), encoding="utf-8")
        st = aggregate_pilot_judge_novelty(jp, pp)
    assert st["H02"]["novelty"] == 1.0
    assert st["H01"]["novelty"] == 0.0
    assert st["H01"]["games"] == 1
