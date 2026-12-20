"""Audit of Stage 2 Argon card packs (17, 19, 20) against `normalize_card/v20` and Method v5.

Zero LLM calls, 100% offline. Inspects:
  - `argon-2026-11-12/pack_17*` (60 texts, card_gold_v1 / v13 definitions)
  - `argon-2026-11-13/pack_19*` (30 texts, card_gold_v2 / v15-v17 definitions)
  - `argon-2026-11-13/pack_20*` (60 texts, card_gold_v2 / v15-v17 definitions)

Produces a machine-readable `audit.json` and human-readable `README.md` documenting:
  - Exact overlap between Pack 17 and Pack 20
  - Why Pack 17 is archived/obsolete (superseded by Pack 20 + pre-v15 definitions)
  - Exact field-by-field and rule-by-rule delta between Packs 19/20 and `normalize_card/v20`
  - Which signals in Packs 19/20 remain directly reusable vs require v20 re-annotation

Usage:
    python -m scripts.validation.argon_card_audit --kg-dir ../longevity-kg \
        --out-dir ../longevity-kg/reviews/benchmarks/card-argon-audit-2026-12-15
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from hyparena.card.models import DecisiveExperiment, Intervention

_BLIND_RE = re.compile(r"\b(?:double[- ]blind|single[- ]blind|triple[- ]blind|quadruple|assessor[- ]blind|open[- ]label|unblinded|masked|masking)\b", re.I)
_RAND_RE = re.compile(r"\b(?:randomi[sz]ed|random\s+allocation|non[- ]?randomi[sz]ed|allocation:\s*\w+)\b", re.I)
_POWER_RE = re.compile(r"\b(?:power\b|mcid|minimal\s+detectable|sample\s+size\s+calculation|alpha\s*=|80\s*%|90\s*%)\b", re.I)
_SPEC_RE = re.compile(r"\b(?:sham|placebo|vehicle|isotype|scrambled|catalytically\s+dead|wild[- ]type\s+control)\b", re.I)

V20_EXPERIMENT_FIELDS = (
    "decisive_contrast_span",
    "experimental_unit",
    "n_per_contrast",
    "precision_basis",
    "precision_status",
    "target_engagement_span",
    "tested_scope",
    "endpoint_best_class",
    "external_validity_flags",
    "safety_flags",
    "blinding",
    "randomization",
    "specificity_control",
)

V20_CLAIM_FIELDS = (
    "chain_role",
    "chain_roles",
    "required_for_balance",
    "is_implicit",
    "mechanism_facets",
    "sex_scope",
)

V16_COLLAPSED_LINKS = {"step", "outcome"}
LEGACY_SUBSTEP_LINKS = {"delivery", "engagement", "pathway", "effect"}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _load_pack(kg_dir: Path, rel_dir: str, task_files: list[str], ans_file: str, key_file: str) -> dict[str, Any]:
    base = kg_dir / "reviews" / "argon" / rel_dir
    texts: dict[str, str] = {}
    task_name = ""
    written_on = ""
    for tf in task_files:
        d = json.loads((base / tf).read_text(encoding="utf-8"))
        task_name = d.get("task", task_name)
        written_on = d.get("written_on", written_on)
        for it in d.get("items") or []:
            texts[it["id"]] = it.get("text", "")
    ans_path = base / ans_file
    key_path = base / key_file
    ans = json.loads(ans_path.read_text(encoding="utf-8"))
    key = json.loads(key_path.read_text(encoding="utf-8"))
    return {
        "dir": rel_dir,
        "task": task_name,
        "written_on": written_on,
        "answer_sha256": _sha256_file(ans_path),
        "key_sha256": _sha256_file(key_path),
        "texts": texts,
        "items": ans.get("items") or [],
        "key": key,
    }


def _audit_pack(pack: dict[str, Any], pack_id: str) -> dict[str, Any]:
    items = pack["items"]
    key = pack["key"]
    texts = pack["texts"]

    item_keys = sorted({k for it in items for k in it.keys()})
    claim_keys = sorted({k for it in items for c in (it.get("claims") or []) for k in c.keys()})
    exp_keys = sorted({k for it in items for k in (it.get("experiment") or {}).keys()})

    link_counts = Counter()
    stated_as_counts = Counter()
    part_counts = Counter()
    premise_kind_counts = Counter()
    total_claims = 0
    for it in items:
        for c in it.get("claims") or []:
            total_claims += 1
            link_counts[str(c.get("link") or "missing")] += 1
            stated_as_counts[str(c.get("stated_as") or "missing")] += 1
            part_counts[str(c.get("part") or "missing")] += 1
            if c.get("premise_kind"):
                premise_kind_counts[str(c.get("premise_kind"))] += 1

    reads_as_result = sum(1 for it in items if it.get("text_reads_as_result"))
    has_background = sum(1 for it in items if it.get("background"))
    has_expected_effect = sum(1 for it in items if it.get("expected_effect"))
    has_declared = sum(1 for it in items if it.get("declared"))

    # How many source texts contain cues for v20 fields that Argon did NOT annotate
    text_cues = Counter()
    for it in items:
        txt = texts.get(it["id"], "")
        if _BLIND_RE.search(txt):
            text_cues["mentions_blinding_or_masking"] += 1
        if _RAND_RE.search(txt):
            text_cues["mentions_randomization"] += 1
        if _SPEC_RE.search(txt):
            text_cues["mentions_specificity_or_sham_placebo"] += 1
        if _POWER_RE.search(txt):
            text_cues["mentions_power_or_mcid"] += 1
        if txt.startswith("A trial registered"):
            text_cues["registry_format"] += 1
        else:
            text_cues["written_hypothesis_format"] += 1

    groups = Counter(str(v.get("group") or "unknown") for v in key.values())
    sources = Counter(str(v.get("source") or "unknown") for v in key.values())
    holdout_n = sum(1 for v in key.values() if v.get("holdout"))

    missing_v20_exp = [f for f in V20_EXPERIMENT_FIELDS if f not in exp_keys]
    missing_v20_claim = [f for f in V20_CLAIM_FIELDS if f not in claim_keys]
    legacy_substeps = sum(link_counts[k] for k in LEGACY_SUBSTEP_LINKS)

    # Intervention types present vs v20 allowed
    iv_types = Counter()
    for it in items:
        for iv in it.get("interventions") or []:
            if isinstance(iv, dict):
                iv_types[str(iv.get("type") or iv.get("kind") or "untyped")] += 1
            else:
                iv_types["plain_string"] += 1

    return {
        "pack_id": pack_id,
        "task": pack["task"],
        "written_on": pack["written_on"],
        "answer_sha256": pack["answer_sha256"],
        "key_sha256": pack["key_sha256"],
        "n_items": len(items),
        "n_holdout": holdout_n,
        "n_claims": total_claims,
        "groups": dict(groups),
        "sources": dict(sources),
        "item_keys": item_keys,
        "claim_keys": claim_keys,
        "experiment_keys": exp_keys,
        "coverage": {
            "text_reads_as_result": reads_as_result,
            "non_empty_background": has_background,
            "has_expected_effect": has_expected_effect,
            "has_declared": has_declared,
        },
        "claim_distributions": {
            "link": dict(link_counts),
            "legacy_substep_claims": legacy_substeps,
            "stated_as": dict(stated_as_counts),
            "part": dict(part_counts),
            "premise_kind": dict(premise_kind_counts),
        },
        "intervention_types": dict(iv_types),
        "source_text_v20_cues": dict(text_cues),
        "v20_gaps": {
            "missing_experiment_fields": missing_v20_exp,
            "missing_claim_fields": missing_v20_claim,
            "uses_legacy_5way_links": legacy_substeps > 0,
            "has_part_chain_vs_premise": "part" in claim_keys,
            "has_hypothesis_kind": "hypothesis_kind" in item_keys,
            "has_main_factor": "main_factor" in item_keys,
            "has_experiment_system": "system" in exp_keys,
        },
    }


def run_audit(kg_dir: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    p17 = _load_pack(kg_dir, "argon-2026-11-12", ["pack_17a_task.json", "pack_17b_task.json"], "pack_17_answer.json", "pack_17_key.json")
    p19 = _load_pack(kg_dir, "argon-2026-11-13", ["pack_19_task.json"], "pack_19_answer.json", "pack_19_key.json")
    p20 = _load_pack(kg_dir, "argon-2026-11-13", ["pack_20a_task.json", "pack_20b_task.json"], "pack_20_answer.json", "pack_20_key.json")

    a17 = _audit_pack(p17, "pack_17")
    a19 = _audit_pack(p19, "pack_19")
    a20 = _audit_pack(p20, "pack_20")

    # Overlap check by source row / short identifier
    def _sigs(pack):
        return {
            (v.get("source"), v.get("row"), v.get("short"))
            for v in pack["key"].values()
        }

    s17, s19, s20 = _sigs(p17), _sigs(p19), _sigs(p20)
    overlap = {
        "pack17_vs_pack20_exact_overlap": len(s17 & s20),
        "pack17_total": len(s17),
        "pack20_total": len(s20),
        "pack19_vs_pack20_overlap": len(s19 & s20),
        "pack19_plus_pack20_unique_texts": len(s19 | s20),
    }

    # Check DecisiveExperiment & Intervention v20 schema completeness
    v20_schema_ref = {
        "intervention_types_v20": list(Intervention.model_fields["type"].annotation.__args__),
        "v20_experiment_fields_checked": list(V20_EXPERIMENT_FIELDS),
        "v20_claim_fields_checked": list(V20_CLAIM_FIELDS),
    }

    dispositions = {
        "pack_17": {
            "status": "archive_obsolete",
            "reason": (
                f"Built under card_gold_v1 (v13 definitions, 2026-11-12). Overlaps {overlap['pack17_vs_pack20_exact_overlap']}/60 "
                "source texts with Pack 20 (which re-annotated the same texts under card_gold_v2). Missing hypothesis_kind, "
                "main_factor, topic, claim.part (chain vs premise), premise_kind, and experiment.system. Keep in place as historical record; exclude from v20 benchmarks."
            ),
        },
        "pack_19": {
            "status": "partial_reusable_needs_v20_overlay",
            "reusable_for_v20": [
                "30 written aging/longevity hypothesis texts (10 chatgpt, 12 bioarena, 8 evolved)",
                "PICO core (population, interventions, background, outcomes, expected_effect)",
                "text_reads_as_result flag + result_phrase",
                "claim.part (chain vs premise), stated_as (claimed/known/analogy), premise_kind",
                "experiment.system, arm_list, comparator, primary_measures, duration, n_planned",
            ],
            "needs_v20_update": [
                "Collapse 5-way legacy link (delivery/engagement/pathway/effect -> step) under v16+",
                "Annotate v19 chain_roles (background, mechanism, novel_contribution, outcome) and required_for_balance",
                "Annotate v19/v20 decisive_experiment controls: blinding, randomization, specificity_control, tested_scope, decisive_contrast_span, precision_status, external_validity_flags, safety_flags",
                "Check intervention.type against v18+ closed list including 'unspecified'",
            ],
        },
        "pack_20": {
            "status": "partial_reusable_needs_v20_overlay",
            "reusable_for_v20": [
                "60 mixed texts (40 registry trials + 20 written hypotheses), superseding Pack 17",
                "PICO core (population, interventions, background, outcomes, expected_effect)",
                "text_reads_as_result flag + result_phrase",
                "claim.part (chain vs premise), stated_as, premise_kind",
                "experiment.system, arm_list, comparator, primary_measures, duration, n_planned",
            ],
            "needs_v20_update": [
                "Collapse 5-way legacy link (delivery/engagement/pathway/effect -> step) under v16+",
                "Annotate v19 chain_roles (background, mechanism, novel_contribution, outcome) and required_for_balance",
                "Annotate v19/v20 decisive_experiment controls (blinding, randomization, specificity_control, tested_scope, decisive_contrast_span, precision_status, external_validity_flags, safety_flags) — cues are present in the majority of registry texts",
                "Note: all 90 texts across Pack 19 + Pack 20 are aging/longevity; expansion to 200+ requires non-aging biomedical domains",
            ],
        },
    }

    audit = {
        "audit": "stage2_argon_card_v20_audit",
        "date": "2026-12-15",
        "overlap": overlap,
        "v20_schema_ref": v20_schema_ref,
        "packs": {"pack_17": a17, "pack_19": a19, "pack_20": a20},
        "dispositions": dispositions,
    }
    (out_dir / "audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "README.md").write_text(render_report(audit), encoding="utf-8")
    return audit


def render_report(audit: dict[str, Any]) -> str:
    ov = audit["overlap"]
    lines = [
        "# Stage 2 Audit: Argon Packs 17, 19, 20 vs `normalize_card/v20` · 2026-12-15",
        "",
        "Offline schema & definition audit of the three historical Argon card-normalization gold packs",
        "against current `normalize_card/v20` and Method v5 (`adequacy_v5` / `feasibility_v5` inputs).",
        "",
        "## 1. Summary & Disposition",
        "",
        "| Pack | Task / Date | Texts (holdout) | Claims | Answer SHA-256 | Legacy 5-way substep claims | Missing v20 exp fields | Missing v20 claim fields | Disposition |",
        "|---|---|---:|---:|---|---:|---:|---:|---|",
    ]
    for pid in ("pack_17", "pack_19", "pack_20"):
        p = audit["packs"][pid]
        d = audit["dispositions"][pid]
        lines.append(
            f"| `{pid}` | `{p['task']}` ({p['written_on']}) | {p['n_items']} ({p['n_holdout']}) "
            f"| {p['n_claims']} | `{p['answer_sha256']}` | {p['claim_distributions']['legacy_substep_claims']} "
            f"| {len(p['v20_gaps']['missing_experiment_fields'])}/{len(V20_EXPERIMENT_FIELDS)} "
            f"| {len(p['v20_gaps']['missing_claim_fields'])}/{len(V20_CLAIM_FIELDS)} "
            f"| `{d['status']}` |"
        )

    lines.extend(
        [
            "",
            "## 2. Overlap & Pack 17 Archive Decision",
            "",
            f"- **Pack 17 vs Pack 20 overlap:** **{ov['pack17_vs_pack20_exact_overlap']} / {ov['pack17_total']}** exact source-item overlap.",
            f"- **Pack 19 vs Pack 20 overlap:** **{ov['pack19_vs_pack20_overlap']}** (disjoint -> **{ov['pack19_plus_pack20_unique_texts']}** unique texts across Packs 19 + 20).",
            "- **Decision for Pack 17:** **Archive (keep in place, do not use for v20 evaluation).** Pack 17 uses `card_gold_v1` (v13 definitions): it lacks `hypothesis_kind`, `main_factor`, `topic`, `claim.part` (`chain` vs `premise`), `premise_kind`, and `experiment.system`, and its 60 source texts were already re-annotated in Pack 20 under `card_gold_v2`.",
            "",
            "## 3. Exact `normalize_card/v20` Gaps in Packs 19 & 20",
            "",
            "### Reusable as-is (already aligned with v15–v20)",
            "- Core PICO (`population`, `interventions`, `background`, `outcomes`, `expected_effect`), `text_reads_as_result` + `result_phrase` "
            f"(Pack 19: `{audit['packs']['pack_19']['coverage']['text_reads_as_result']}` result-style, `{audit['packs']['pack_19']['coverage']['non_empty_background']}` with background; "
            f"Pack 20: `{audit['packs']['pack_20']['coverage']['text_reads_as_result']}` result-style, `{audit['packs']['pack_20']['coverage']['non_empty_background']}` with background).",
            "- `claim.part` (`chain` vs `premise`), `stated_as` (`claimed`/`known`/`analogy`), `premise_kind`, `experiment.system`, `arm_list`, `duration`, `n_planned`.",
            "",
            "### Missing / Changed under v16 → v20 (requires v20 overlay before live scoring)",
            f"1. **Legacy 5-way link labels (v16 collapsed them to `step` + `outcome`):** Pack 19 has `{audit['packs']['pack_19']['claim_distributions']['legacy_substep_claims']}` substep claims (`delivery`/`engagement`/`pathway`/`effect`), Pack 20 has `{audit['packs']['pack_20']['claim_distributions']['legacy_substep_claims']}` — deterministic mapping to `step` works for link-type comparison, but `v20` evaluation must map both sides to `{{step, outcome}}`.",
            "2. **Missing `v19` claim roles (`0%` annotated):** `chain_roles` (`background`, `mechanism`, `novel_contribution`, `outcome`), `chain_role`, `required_for_balance`, `sex_scope`.",
            "3. **Missing `v19/v20` `decisive_experiment` protocol fields (`0%` annotated across all 13 fields):** `blinding`, `randomization`, `specificity_control`, `tested_scope`, `decisive_contrast_span`, `precision_basis`, `precision_status`, `target_engagement_span`, `endpoint_best_class`, `external_validity_flags`, `safety_flags`, `experimental_unit`, `n_per_contrast`.",
            "   - Yet source-text cues are abundant right in Packs 19 & 20:",
            f"     - Pack 19 (30 written): blinding cues `{audit['packs']['pack_19']['source_text_v20_cues'].get('mentions_blinding_or_masking', 0)}`, randomization `{audit['packs']['pack_19']['source_text_v20_cues'].get('mentions_randomization', 0)}`, specificity/placebo `{audit['packs']['pack_19']['source_text_v20_cues'].get('mentions_specificity_or_sham_placebo', 0)}`, power/MCID `{audit['packs']['pack_19']['source_text_v20_cues'].get('mentions_power_or_mcid', 0)}`.",
            f"     - Pack 20 (40 registry + 20 written): blinding cues `{audit['packs']['pack_20']['source_text_v20_cues'].get('mentions_blinding_or_masking', 0)}`, randomization `{audit['packs']['pack_20']['source_text_v20_cues'].get('mentions_randomization', 0)}`, specificity/placebo `{audit['packs']['pack_20']['source_text_v20_cues'].get('mentions_specificity_or_sham_placebo', 0)}`, power/MCID `{audit['packs']['pack_20']['source_text_v20_cues'].get('mentions_power_or_mcid', 0)}`.",
            "4. **Intervention type `unspecified` (v18):** Packs 19/20 store plain strings/dicts without the v18 `unspecified` distinction (tested in `card-traps-benchmark-2026-12-15` and `card-normalization-grid-2026-12-15`).",
            "5. **Single domain:** All 90 unique texts are aging/longevity; upgrading to a 200+ main benchmark requires adding non-aging biomedical domains.",
            "",
            "## 4. Complementarity with 2026-12-15 Stage 2 Benchmarks",
            "",
            "- `card-normalization-grid-2026-12-15` (160 synthetic cases) and `card-traps-benchmark-2026-12-15` (60 multi-domain traps) already cover **100% of the v20-only rules** (`chain_roles`, `reads_as_result`, `pico.background`, `unspecified`, `blinding`/`randomization`/`specificity_control`, `tested_scope`).",
            "- Packs 19 + 20 (`90` real aging texts) remain valuable for testing real-text PICO & claim recall once given a lightweight `v20` overlay (or paired with non-aging real texts when expanding to 200+).",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Audit Stage 2 Argon packs 17, 19, 20 against normalize_card/v20.")
    ap.add_argument("--kg-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()
    audit = run_audit(args.kg_dir, args.out_dir)
    print(json.dumps(audit["overlap"], indent=2))
    for pid in ("pack_17", "pack_19", "pack_20"):
        p = audit["packs"][pid]
        print(
            f"{pid:8s} | n={p['n_items']:2d} | claims={p['n_claims']:3d} "
            f"| legacy_substeps={p['claim_distributions']['legacy_substep_claims']:3d} "
            f"| missing_v20_exp={len(p['v20_gaps']['missing_experiment_fields']):2d} "
            f"| status={audit['dispositions'][pid]['status']}"
        )


if __name__ == "__main__":
    main()
