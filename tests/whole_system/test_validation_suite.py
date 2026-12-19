"""Unit tests for Stage 5 R2 v5 recheck, Stage 2 Argon audit, and unified validation suite."""
from __future__ import annotations

import json
from pathlib import Path

from hyparena.card.models import Claim, ClaimVerification, Entity, EvidenceRecord
from scripts.validation import argon_card_audit, r2_v5_recheck, validation_suite


def _make_rec(pmid: str, design: str, effect_class: str = "medium", n: int = 120) -> EvidenceRecord:
    return EvidenceRecord(
        source="pubmed",
        record_id=f"PMID:{pmid}",
        design=design,
        n_total=n,
        comparison="between_groups",
        effect_class=effect_class,
        qualifiers_match={"intervention_match": "exact"},
        quote="Randomized trial showing clear change.",
        quote_role="finding",
    )


def test_r2_v5_recheck_dedup_and_scoring() -> None:
    claim = Claim(
        id="c1",
        subject=Entity(label="DrugX"),
        relation="improves_healthspan_in",
        object=Entity(label="humans"),
        role="outcome",
        link="outcome",
    )
    cv = ClaimVerification(
        id="c1",
        status="supported",
        evidence=[
            _make_rec("10001", "rct", "medium", 200),
            _make_rec("10002", "review", "medium", 100),
            _make_rec("10003", "rct", "large", 350),
        ],
        counterevidence=[
            _make_rec("10004", "observational", "small", 80),
        ],
    )
    years = {"10001": 2018, "10002": 2019, "10003": 2022, "10004": 2020}
    links = [{"sample": "test", "unit": "NCT0001", "claim_id": "c1", "claim": claim, "cv": cv}]

    targets, counts = r2_v5_recheck.build_r2_targets(links, years)
    assert len(targets) == 1
    assert targets[0]["target_pmid"] == "10003"
    assert targets[0]["label"] == 1
    assert len(targets[0]["earlier"]) == 3
    assert counts.get("records_without_year", 0) == 0

    s_raw, d_raw = r2_v5_recheck.score_target(targets[0], "v36_raw")
    s_dedup, d_dedup = r2_v5_recheck.score_target(targets[0], "rules_v5_dedup")
    s_full, d_full = r2_v5_recheck.score_target(targets[0], "rules_v5_full")
    assert 0.0 < s_raw < 1.0
    assert 0.0 < s_dedup < 1.0
    assert abs(s_dedup - s_full) < 1e-9
    assert d_raw["reviews_dedup"] == 0
    assert d_dedup["reviews_dedup"] == 1
    assert d_full["reviews_dedup"] == 1


def test_argon_card_audit_synthetic(tmp_path: Path) -> None:
    def _mk_pack(sub: str, task_fn: str, ans_fn: str, key_fn: str, task_name: str, with_part: bool) -> None:
        d = tmp_path / "reviews" / sub
        d.mkdir(parents=True, exist_ok=True)
        (d / task_fn).write_text(
            json.dumps(
                {
                    "task": task_name,
                    "written_on": "2026-11-13",
                    "items": [{"id": "I1", "text": "A randomized double-blind placebo trial of DrugX in adults."}],
                }
            ),
            encoding="utf-8",
        )
        claim = {"id": "c1", "subject": "DrugX", "relation": "improves_healthspan_in", "object": "humans", "link": "pathway", "stated_as": "claimed"}
        if with_part:
            claim["part"] = "chain"
        item = {
            "id": "I1",
            "text_reads_as_result": False,
            "background": [],
            "interventions": [{"label": "DrugX"}],
            "claims": [claim],
            "experiment": {"design": "rct", "system": "human"} if with_part else {"design": "rct"},
        }
        if with_part:
            item["hypothesis_kind"] = "interventional"
            item["main_factor"] = "DrugX"
        (d / ans_fn).write_text(json.dumps({"items": [item]}), encoding="utf-8")
        (d / key_fn).write_text(json.dumps({"I1": {"source": "ctgov", "row": 1, "short": "X1", "group": "g1", "holdout": False}}), encoding="utf-8")

    _mk_pack("argon/argon-2026-11-12", "pack_17a_task.json", "pack_17_answer.json", "pack_17_key.json", "card_gold_v1", False)
    ((tmp_path / "reviews" / "argon" / "argon-2026-11-12" / "pack_17b_task.json")).write_text(json.dumps({"task": "card_gold_v1", "items": []}), encoding="utf-8")
    _mk_pack("argon/argon-2026-11-13", "pack_19_task.json", "pack_19_answer.json", "pack_19_key.json", "card_gold_v2", True)
    _mk_pack("argon/argon-2026-11-13", "pack_20a_task.json", "pack_20_answer.json", "pack_20_key.json", "card_gold_v2", True)
    ((tmp_path / "reviews" / "argon" / "argon-2026-11-13" / "pack_20b_task.json")).write_text(json.dumps({"task": "card_gold_v2", "items": []}), encoding="utf-8")

    out_dir = tmp_path / "out_audit"
    res = argon_card_audit.run_audit(tmp_path, out_dir)
    assert res["overlap"]["pack17_vs_pack20_exact_overlap"] == 1
    assert res["dispositions"]["pack_17"]["status"] == "archive_obsolete"
    assert res["packs"]["pack_20"]["source_text_v20_cues"]["mentions_blinding_or_masking"] == 1
    assert (out_dir / "audit.json").exists()
    assert (out_dir / "README.md").exists()


def test_unified_traps_registry_synthetic(tmp_path: Path) -> None:
    rev = tmp_path / "reviews"
    (rev / "card-traps-benchmark-2026-12-15").mkdir(parents=True)
    (rev / "card-traps-benchmark-2026-12-15" / "benchmark.json").write_text(
        json.dumps({"cases": [{"case_id": "CT-1", "trap_type": "reads_as_result", "domain": "oncology", "expected": {"ok": True}}]}),
        encoding="utf-8",
    )
    (rev / "stage8-clinicality-hype-2026-12-15").mkdir(parents=True)
    (rev / "stage8-clinicality-hype-2026-12-15" / "benchmark.json").write_text(
        json.dumps(
            {
                "clinicality_cases": [
                    {
                        "case_id": "S8-T1",
                        "kind": "surrogate_trap",
                        "domain": "cardiovascular",
                        "surrogate_type": "imaging",
                        "expected_clinicality": "biomarker",
                        "forbidden_levels": ["clinical_event"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "traps_out"
    summary = validation_suite.build_traps_registry(tmp_path, out_dir)
    assert summary["n_traps_total"] == 2
    assert summary["n_stages_covered"] == 2
    lines = (out_dir / "traps_registry.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert (out_dir / "README.md").exists()
