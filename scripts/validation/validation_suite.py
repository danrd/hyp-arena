"""Unified Traps Registry builder & Single Offline Verification CLI for HypArena benchmarks.

Resolves Problem #8 of `benchmark-revision-2026-12-13.md` ("Ловушки разбросаны — общего
набора и единого учёта типов ловушек нет") and provides one fast, zero-LLM, offline command
to verify integrity (SHA-256) and deterministic Method v5 self-checks across all frozen stage
benchmarks.

Usage:
    python -m scripts.validation.validation_suite build-traps-registry \
        --kg-dir ../longevity-kg \
        --out-dir ../longevity-kg/reviews/benchmarks/unified-traps-registry-2026-12-15

    python -m scripts.validation.validation_suite verify --kg-dir ../longevity-kg
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    """LF-normalized SHA-256[:12] so hashes are identical across Windows CRLF and Linux/Git LF."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12]


def sha256_obj(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


# ---------------------------------------------------------------------------
# 1. Unified Traps Registry (read-only across all stages)
# ---------------------------------------------------------------------------

def collect_all_traps(kg_dir: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Collect traps from every stage benchmark in `longevity-kg/reviews/` (strictly read-only)."""
    rev = kg_dir / "reviews"
    rows: list[dict[str, Any]] = []
    sources: dict[str, dict[str, Any]] = {}

    def _add(
        *,
        stage: str,
        stage_name: str,
        source_dataset: str,
        source_case_id: str,
        trap_family: str,
        trap_type: str,
        domain: str,
        expected_summary: str,
        dataset_sha256: str,
    ) -> None:
        rows.append(
            {
                "trap_id": f"TRAP-{len(rows) + 1:04d}",
                "stage": stage,
                "stage_name": stage_name,
                "source_dataset": source_dataset,
                "source_case_id": source_case_id,
                "trap_family": trap_family,
                "trap_type": trap_type,
                "domain": domain,
                "expected_summary": expected_summary,
                "dataset_sha256": dataset_sha256,
            }
        )

    # Stage 2: Card normalization v20 traps (60)
    p = rev / "card-traps-benchmark-2026-12-15" / "benchmark.json"
    if p.exists():
        h = sha256_file(p)
        d = json.loads(p.read_text(encoding="utf-8"))
        n0 = len(rows)
        for c in d.get("cases") or []:
            _add(
                stage="2",
                stage_name="card_normalization",
                source_dataset="card-traps-benchmark-2026-12-15/benchmark.json",
                source_case_id=str(c.get("case_id", "")),
                trap_family="card_v20_rule",
                trap_type=str(c.get("trap_type", "unknown")),
                domain=str(c.get("domain", "unknown")),
                expected_summary=json.dumps(c.get("expected") or {}, ensure_ascii=False)[:180],
                dataset_sha256=h,
            )
        sources["stage2_card_traps"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    # Stage 3: Objective search traps (60)
    p = rev / "search-benchmark-2026-12-15" / "benchmark.json"
    if p.exists():
        h = sha256_file(p)
        d = json.loads(p.read_text(encoding="utf-8"))
        n0 = len(rows)
        for t in d.get("traps") or []:
            _add(
                stage="3",
                stage_name="literature_search",
                source_dataset="search-benchmark-2026-12-15/benchmark.json",
                source_case_id=str(t.get("trap_id", "")),
                trap_family="search_integrity",
                trap_type=str(t.get("trap_type", "unknown")),
                domain=str(t.get("domain", "unknown")),
                expected_summary=str(t.get("expected_behavior") or t.get("trap_type", "")),
                dataset_sha256=h,
            )
        sources["stage3_search_traps"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    # Stage 4a: Claim verification strict mutation traps (190)
    p = rev / "kg-reading-benchmark-2026-12-06" / "blind-recheck-2026-12-13" / "mutations_corrected.jsonl"
    if p.exists():
        h = sha256_file(p)
        n0 = len(rows)
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            m = json.loads(line)
            if not m.get("strict_scoring"):
                continue
            _add(
                stage="4a",
                stage_name="claim_verification",
                source_dataset="kg-reading-benchmark-2026-12-06/blind-recheck-2026-12-13/mutations_corrected.jsonl",
                source_case_id=str(m.get("case_id", "")),
                trap_family="claim_mutation",
                trap_type=str(m.get("mutation_type", "unknown")),
                domain="aging_geroscience",
                expected_summary=f"expected={m.get('expected_corrected')} forbidden={m.get('forbidden_corrected')}",
                dataset_sha256=h,
            )
        sources["stage4a_claim_mutations"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    # Stage 4b: Full-text extraction hard cases (5)
    hc_dir = rev / "hard-cases-2026-12-13"
    if hc_dir.exists():
        subdirs = sorted(d for d in hc_dir.iterdir() if d.is_dir())
        n0 = len(rows)
        h_all = sha256_obj([d.name for d in subdirs])
        for d in subdirs:
            _add(
                stage="4b",
                stage_name="fulltext_extraction",
                source_dataset=f"hard-cases-2026-12-13/{d.name}",
                source_case_id=d.name,
                trap_family="fulltext_hard_case",
                trap_type=d.name.split("-", 1)[1] if "-" in d.name else d.name,
                domain="aging_geroscience",
                expected_summary="verbatim full-text extraction edge case",
                dataset_sha256=h_all,
            )
        sources["stage4b_fulltext_hard_cases"] = {
            "path": "hard-cases-2026-12-13",
            "sha256": h_all,
            "count": len(rows) - n0,
        }

    # Stage 5: Evidence synthesis grid traps (dedup_independence, rob_scaling, mixed_conflict, legacy_class)
    p = rev / "evidence-synthesis-grid-2026-12-15" / "grid.json"
    if p.exists():
        h = sha256_file(p)
        d = json.loads(p.read_text(encoding="utf-8"))
        n0 = len(rows)
        for c in d.get("cases") or []:
            sg = str(c.get("subgrid", ""))
            if sg == "core":
                continue
            factors = c.get("factors") or {}
            tt = str(factors.get("scenario") or factors.get("rob") or sg)
            _add(
                stage="5",
                stage_name="evidence_synthesis",
                source_dataset="evidence-synthesis-grid-2026-12-15/grid.json",
                source_case_id=str(c.get("case_id", "")),
                trap_family=f"synthesis_{sg}",
                trap_type=tt,
                domain="synthetic_domain_neutral",
                expected_summary=json.dumps(c.get("expected") or {}, ensure_ascii=False)[:180],
                dataset_sha256=h,
            )
        sources["stage5_synthesis_traps"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    # Stage 6: Novelty adversarial traps (read-only reference to existing Stage 6 files)
    p = rev / "novelty-v52-expanded-benchmark-2026-12-07" / "adversarial_12.json"
    if p.exists():
        h = sha256_file(p)
        items = json.loads(p.read_text(encoding="utf-8"))
        n0 = len(rows)
        for it in items:
            _add(
                stage="6",
                stage_name="novelty",
                source_dataset="novelty-v52-expanded-benchmark-2026-12-07/adversarial_12.json",
                source_case_id=str(it.get("case_id", "")),
                trap_family="novelty_adversarial",
                trap_type=str(it.get("trap_type", "unknown")),
                domain="aging_geroscience",
                expected_summary=f"gold_level={it.get('gold_level')}",
                dataset_sha256=h,
            )
        sources["stage6_novelty_adversarial"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    # Stage 7: Confounders / negative barriers (56 leaky-vs-closed pairs)
    p = rev / "confounders-benchmark-2026-12-15" / "benchmark.json"
    if p.exists():
        h = sha256_file(p)
        d = json.loads(p.read_text(encoding="utf-8"))
        n0 = len(rows)
        for sc in d.get("scenarios") or []:
            _add(
                stage="7",
                stage_name="experiment_and_alternatives",
                source_dataset="confounders-benchmark-2026-12-15/benchmark.json",
                source_case_id=str(sc.get("scenario_id", "")),
                trap_family=f"confounder_{sc.get('alt_kind', 'unknown')}",
                trap_type=str(sc.get("family", "unknown")),
                domain=str(sc.get("domain", "unknown")),
                expected_summary="leaky=unchanged, closed=eliminated, I_closed>I_leaky",
                dataset_sha256=h,
            )
        sources["stage7_confounder_pairs"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    # Stage 7: Experiment adequacy flawed-protocol traps (196 in experiment_grid)
    p = rev / "experiment-adequacy-grid-2026-12-15" / "grid.json"
    if p.exists():
        h = sha256_file(p)
        d = json.loads(p.read_text(encoding="utf-8"))
        n0 = len(rows)
        for c in d.get("cases") or []:
            exp = c.get("expected") or {}
            if exp.get("adequacy") != "flawed":
                continue
            reasons = exp.get("flawed_reasons") or exp.get("reasons") or []
            tt = reasons[0] if reasons else str((c.get("factors") or {}).get("control", "flawed_design"))
            _add(
                stage="7",
                stage_name="experiment_and_alternatives",
                source_dataset="experiment-adequacy-grid-2026-12-15/grid.json",
                source_case_id=str(c.get("case_id", "")),
                trap_family="flawed_experiment_design",
                trap_type=str(tt),
                domain="synthetic_domain_neutral",
                expected_summary="adequacy=flawed",
                dataset_sha256=h,
            )
        sources["stage7_flawed_experiment_traps"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    # Stage 8: Surrogate-masquerading-as-clinical traps (40)
    p = rev / "stage8-clinicality-hype-2026-12-15" / "benchmark.json"
    if p.exists():
        h = sha256_file(p)
        d = json.loads(p.read_text(encoding="utf-8"))
        n0 = len(rows)
        for c in d.get("clinicality_cases") or []:
            if c.get("kind") != "surrogate_trap":
                continue
            _add(
                stage="8",
                stage_name="clinicality_and_hype",
                source_dataset="stage8-clinicality-hype-2026-12-15/benchmark.json",
                source_case_id=str(c.get("case_id", "")),
                trap_family="surrogate_masquerading_as_clinical",
                trap_type=str(c.get("surrogate_type", "unknown")),
                domain=str(c.get("domain", "unknown")),
                expected_summary=f"expected={c.get('expected_clinicality')} forbidden={c.get('forbidden_levels')}",
                dataset_sha256=h,
            )
        sources["stage8_surrogate_traps"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    # Stage 10: Versions / evolution rules gaming traps (24)
    p = rev / "versions-edit-grid-2026-12-15" / "grid.json"
    if p.exists():
        h = sha256_file(p)
        d = json.loads(p.read_text(encoding="utf-8"))
        n0 = len(rows)
        for c in d.get("cases") or []:
            if c.get("subgrid") != "evolution_rules":
                continue
            factors = c.get("factors") or {}
            _add(
                stage="10",
                stage_name="versions_and_evolution",
                source_dataset="versions-edit-grid-2026-12-15/grid.json",
                source_case_id=str(c.get("case_id", "")),
                trap_family="evolution_gaming_trap",
                trap_type=str(factors.get("rule") or factors.get("edit_kind") or "evolution_rule"),
                domain="synthetic_domain_neutral",
                expected_summary=json.dumps(c.get("expected") or {}, ensure_ascii=False)[:180],
                dataset_sha256=h,
            )
        sources["stage10_evolution_traps"] = {"path": str(p.relative_to(rev)), "sha256": h, "count": len(rows) - n0}

    return rows, sources


def build_traps_registry(kg_dir: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows, sources = collect_all_traps(kg_dir)

    jsonl_path = out_dir / "traps_registry.jsonl"
    jsonl_path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )

    by_stage = Counter(f"Stage {r['stage']} ({r['stage_name']})" for r in rows)
    by_family = Counter(r["trap_family"] for r in rows)
    by_domain = Counter(r["domain"] for r in rows)
    by_type = Counter(f"{r['stage']}:{r['trap_type']}" for r in rows)

    summary = {
        "registry": "hyparena_unified_traps_registry",
        "date": "2026-12-15",
        "n_traps_total": len(rows),
        "n_stages_covered": len({r["stage"] for r in rows}),
        "registry_sha256": sha256_file(jsonl_path),
        "by_stage": dict(sorted(by_stage.items())),
        "by_family": dict(by_family.most_common()),
        "by_domain": dict(by_domain.most_common()),
        "sources": sources,
        "top_trap_types": dict(by_type.most_common(30)),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    md = [
        "# Unified Traps Registry · HypArena · 2026-12-15",
        "",
        "Single machine-readable catalog of all frozen adversarial/edge-case traps across HypArena",
        "stages (resolving Problem #8 in `benchmark-revision-2026-12-13.md`). Built strictly read-only",
        "from each stage's frozen benchmark file with verified SHA-256 provenance.",
        "",
        f"- **Total traps indexed:** **{summary['n_traps_total']}** across **{summary['n_stages_covered']}** stages",
        f"- **Registry SHA-256 (`traps_registry.jsonl`):** `{summary['registry_sha256']}`",
        "",
        "## Coverage by Stage & Source Dataset",
        "",
        "| Source Key | Stage | Traps | Source Path | Source SHA-256 |",
        "|---|---|---:|---|---|",
    ]
    stage_by_src = {}
    for r in rows:
        stage_by_src.setdefault(r["source_dataset"], f"Stage {r['stage']} ({r['stage_name']})")
    for skey, info in sources.items():
        st_lbl = next((v for k, v in stage_by_src.items() if info["path"] in k or k.startswith(info["path"])), "—")
        md.append(f"| `{skey}` | {st_lbl} | {info['count']} | `{info['path']}` | `{info['sha256']}` |")

    md.extend(["", "## Distribution by Trap Family", "", "| Trap Family | Count |", "|---|---:|"])
    for fam, cnt in by_family.most_common():
        md.append(f"| `{fam}` | {cnt} |")

    md.extend(["", "## Distribution by Domain", "", "| Domain | Count |", "|---|---:|"])
    for dom, cnt in by_domain.most_common():
        md.append(f"| `{dom}` | {cnt} |")

    (out_dir / "README.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return summary


# ---------------------------------------------------------------------------
# 2. Single Offline Verification CLI (`verify`)
# ---------------------------------------------------------------------------

def verify_all(kg_dir: Path, *, ranking_k: int = 1000) -> dict[str, Any]:
    """Verify SHA-256 integrity and run every fast deterministic offline v5 benchmark check."""
    from scripts.validation import (
        card_grid,
        card_main_bench,
        card_traps_bench,
        confounders_bench,
        ctgov_adequacy_bench,
        evidence_grid,
        experiment_grid,
        ranking_grid,
        search_bench,
        stage8_bench,
        versions_grid,
    )

    rev = kg_dir / "reviews"
    checks: list[dict[str, Any]] = []
    t_all = time.perf_counter()

    def _run_check(name: str, path: Path, fn) -> None:
        t0 = time.perf_counter()
        if not path.exists():
            checks.append({"name": name, "ok": False, "error": f"missing file: {path}", "seconds": 0.0})
            return
        h = sha256_file(path)
        try:
            res = fn(json.loads(path.read_text(encoding="utf-8")))
            checks.append(
                {
                    "name": name,
                    "ok": bool(res.get("ok")),
                    "sha256": h,
                    "metrics": res.get("metrics", {}),
                    "seconds": round(time.perf_counter() - t0, 3),
                }
            )
        except Exception as exc:
            checks.append(
                {
                    "name": name,
                    "ok": False,
                    "sha256": h,
                    "error": f"{type(exc).__name__}: {exc}",
                    "seconds": round(time.perf_counter() - t0, 3),
                }
            )

    # 1. Stage 2 Card Normalization Grid (160)
    def _chk_card_grid(doc):
        pred = card_grid.verify_reference_cards(doc)
        sc = card_grid.score_grid(doc, pred)
        ok = sc["n_cases"] == 160 and sc["schema_valid_rate"] == 1.0 and sc["exact_rate"] == 1.0
        return {"ok": ok, "metrics": {"n": sc["n_cases"], "exact_rate": sc["exact_rate"]}}

    _run_check("stage2_card_grid", rev / "card-normalization-grid-2026-12-15" / "grid.json", _chk_card_grid)

    # 2. Stage 2 Card Traps (60)
    def _chk_card_traps(doc):
        pred = card_traps_bench.verify_reference_cards(doc)
        sc = card_traps_bench.score_traps(doc, pred)
        ok = sc["n_cases"] == 60 and sc["pass_rate"] == 1.0
        return {"ok": ok, "metrics": {"n": sc["n_cases"], "pass_rate": sc["pass_rate"]}}

    _run_check("stage2_card_traps", rev / "card-traps-benchmark-2026-12-15" / "benchmark.json", _chk_card_traps)

    # 2b. Stage 2 Card Main Benchmark (210 objective CT.gov + 90 Argon)
    def _chk_card_main(doc):
        pred = card_main_bench.verify_reference_cards(doc)
        sc = card_main_bench.score_ref_check(doc, pred)
        ok = sc["n_cases"] == 210 and sc["all_pass_rate"] == 1.0
        return {"ok": ok, "metrics": {"n_layer_a": sc["n_cases"], "pass_rate": sc["all_pass_rate"]}}

    _run_check("stage2_card_main", rev / "card-main-benchmark-2026-12-15" / "benchmark.json", _chk_card_main)

    # 3. Stage 3 Search Benchmark Integrity & Cutoff Grid Monotonicity (166 targets, 100x5 grid, 60 traps)
    def _chk_search(doc):
        rep = search_bench.verify_benchmark_integrity(doc)
        ok = (
            len(rep["errors"]) == 0
            and rep["n_targets"] == 166
            and rep["targets_date_clean"] == 166
            and rep["n_cutoff_grid_targets"] == 100
            and rep["cutoff_grid_strictly_monotone"] == 100
            and rep["n_traps"] == 60
        )
        return {
            "ok": ok,
            "metrics": {
                "targets": rep["n_targets"],
                "monotone": rep["cutoff_grid_strictly_monotone"],
                "traps": rep["n_traps"],
                "errors": len(rep["errors"]),
            },
        }

    _run_check("stage3_search_integrity", rev / "search-benchmark-2026-12-15" / "benchmark.json", _chk_search)

    # 4. Stage 5 Evidence Synthesis Grid (292 exact + 205 pairwise)
    def _chk_evidence(doc):
        pred = evidence_grid.evaluate_grid(doc)
        sc = evidence_grid.score_grid(doc, pred)
        ok = sc["n_cases"] == 292 and sc["exact_rate"] == 1.0 and sc["pairwise_pass_rate"] == 1.0
        return {
            "ok": ok,
            "metrics": {"n": sc["n_cases"], "exact": sc["exact_rate"], "pairwise": sc["pairwise_pass_rate"]},
        }

    _run_check("stage5_evidence_grid", rev / "evidence-synthesis-grid-2026-12-15" / "grid.json", _chk_evidence)

    # 5. Stage 7 Experiment Adequacy Grid (316)
    def _chk_exp(doc):
        pred = experiment_grid.evaluate_grid(doc)
        sc = experiment_grid.score_grid(doc, pred)
        ok = sc["n_cases"] == 316 and sc["full_rate"] == 1.0
        return {"ok": ok, "metrics": {"n": sc["n_cases"], "full_rate": sc["full_rate"]}}

    _run_check("stage7_experiment_grid", rev / "experiment-adequacy-grid-2026-12-15" / "grid.json", _chk_exp)

    # 6. Stage 7A CT.gov Adequacy Benchmark (300)
    def _chk_ctgov(doc):
        pred = ctgov_adequacy_bench.evaluate_baseline(doc)
        sc = ctgov_adequacy_bench.score_benchmark(doc, pred)
        ok = sc["n_cases"] == 300 and sc["adequacy_exact_rate"] == 1.0
        return {"ok": ok, "metrics": {"n": sc["n_cases"], "exact_rate": sc["adequacy_exact_rate"]}}

    _run_check("stage7a_ctgov_adequacy", rev / "ctgov-adequacy-benchmark-2026-12-15" / "benchmark.json", _chk_ctgov)

    # 7. Stage 7C Confounders Benchmark (56 pairs / 112 protocols)
    def _chk_conf(doc):
        pred = confounders_bench.evaluate_grounding_baseline(doc)
        sc = confounders_bench.score_benchmark(doc, pred)
        ok = sc["n_scenarios"] == 56 and sc["full_pair_pass_rate"] == 1.0 and sc["i_trial_pair_separation_rate"] == 1.0
        return {
            "ok": ok,
            "metrics": {
                "scenarios": sc["n_scenarios"],
                "full_pair_pass": sc["full_pair_pass_rate"],
                "i_sep": sc["i_trial_pair_separation_rate"],
            },
        }

    _run_check("stage7c_confounders", rev / "confounders-benchmark-2026-12-15" / "benchmark.json", _chk_conf)

    # 8. Stage 8 COMET Clinicality & Surrogate Traps (300 real + 40 traps)
    def _chk_stage8(doc):
        pred = stage8_bench.evaluate_clinicality_baseline(doc)
        sc = stage8_bench.score_clinicality(doc, pred)
        ok = (
            sc["n_real"] == 300
            and sc["real_exact_rate"] == 1.0
            and sc["n_surrogate_traps"] == 40
            and sc["surrogate_trap_exact_rate"] == 1.0
            and sc["surrogate_trap_forbidden_rate"] == 0.0
        )
        return {
            "ok": ok,
            "metrics": {
                "real_exact": sc["real_exact_rate"],
                "traps_exact": sc["surrogate_trap_exact_rate"],
                "forbidden": sc["surrogate_trap_forbidden_rate"],
            },
        }

    _run_check("stage8_clinicality_traps", rev / "stage8-clinicality-hype-2026-12-15" / "benchmark.json", _chk_stage8)

    # 9. Stage 9 Ranking Invariance Grid (60 pools)
    def _chk_ranking(doc):
        pred = ranking_grid.evaluate_grid(doc, K=ranking_k, seed=42)
        sc = ranking_grid.score_grid(doc, pred)
        ok = sc["n_cases"] == 60 and sc["case_pass_rate"] == 1.0
        return {"ok": ok, "metrics": {"n": sc["n_cases"], "pass_rate": sc["case_pass_rate"], "K": ranking_k}}

    _run_check("stage9_ranking_grid", rev / "ranking-invariance-grid-2026-12-15" / "grid.json", _chk_ranking)

    # 10. Stage 10 Versions Controlled Edit Grid (164 pairs)
    def _chk_versions(doc):
        pred = versions_grid.evaluate_grid(doc)
        sc = versions_grid.score_grid(doc, pred)
        ok = sc["n_cases"] == 164 and sc["pass_rate"] == 1.0
        return {"ok": ok, "metrics": {"n": sc["n_cases"], "pass_rate": sc["pass_rate"]}}

    _run_check("stage10_versions_grid", rev / "versions-edit-grid-2026-12-15" / "grid.json", _chk_versions)

    # Artifact presence & JSON integrity checks for non-executable/report benchmarks
    artifact_files = {
        "stage7b_rob_threats": rev / "rob-threats-benchmark-2026-12-15" / "benchmark.json",
        "stage5_r2_v5_recheck": rev / "r2-v5-recheck-2026-12-15" / "r2_v5_summary.json",
        "stage2_argon_audit": rev / "card-argon-audit-2026-12-15" / "audit.json",
        "unified_traps_registry": rev / "unified-traps-registry-2026-12-15" / "summary.json",
    }
    artifacts: dict[str, dict[str, Any]] = {}
    for key, fp in artifact_files.items():
        if fp.exists():
            data = json.loads(fp.read_text(encoding="utf-8"))
            artifacts[key] = {"exists": True, "sha256": sha256_file(fp), "valid_json": isinstance(data, dict)}
        else:
            artifacts[key] = {"exists": False, "sha256": None, "valid_json": False}

    n_ok = sum(1 for c in checks if c["ok"])
    all_ok = n_ok == len(checks) and all(a["exists"] and a["valid_json"] for a in artifacts.values())
    return {
        "suite": "hyparena_v5_offline_validation_suite",
        "all_ok": all_ok,
        "checks_passed": n_ok,
        "checks_total": len(checks),
        "total_seconds": round(time.perf_counter() - t_all, 3),
        "checks": checks,
        "artifacts": artifacts,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="HypArena Unified Traps Registry & Offline Benchmark Verifier.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_reg = sub.add_parser("build-traps-registry", help="Build unified traps registry across all stages.")
    p_reg.add_argument("--kg-dir", type=Path, required=True)
    p_reg.add_argument("--out-dir", type=Path, required=True)

    p_ver = sub.add_parser("verify", help="Verify SHA-256 & run all fast deterministic offline v5 checks.")
    p_ver.add_argument("--kg-dir", type=Path, required=True)
    p_ver.add_argument("--ranking-k", type=int, default=1000)
    p_ver.add_argument("--out-json", type=Path, default=None)

    args = ap.parse_args()
    if args.cmd == "build-traps-registry":
        summary = build_traps_registry(args.kg_dir, args.out_dir)
        print(
            f"Unified Traps Registry built: {summary['n_traps_total']} traps across "
            f"{summary['n_stages_covered']} stages | SHA={summary['registry_sha256']}"
        )
        for k, v in summary["by_stage"].items():
            print(f"  {k:42s}: {v}")
        return

    res = verify_all(args.kg_dir, ranking_k=args.ranking_k)
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in res["checks"]:
        status = "PASS" if c["ok"] else "FAIL"
        detail = c.get("error") or c.get("metrics")
        print(f"[{status}] {c['name']:28s} | sha={c.get('sha256', '-'):12s} | {c['seconds']:5.2f}s | {detail}")
    for k, a in res["artifacts"].items():
        status = "PASS" if (a["exists"] and a["valid_json"]) else "FAIL"
        print(f"[{status}] artifact:{k:22s} | sha={str(a['sha256']):12s}")
    print(f"TOTAL: {res['checks_passed']}/{res['checks_total']} executable checks passed in {res['total_seconds']}s | all_ok={res['all_ok']}")
    if not res["all_ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
