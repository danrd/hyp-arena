"""Stage 7A Benchmark: Real ClinicalTrials.gov v2 Protocols -> Deterministic `adequacy_v5` & `threats.checklist_v5`.

Builds a multi-domain benchmark of 250-300 real interventional trials directly from ClinicalTrials.gov
API v2 across 6 non-infectious biomedical domains, stratified to cover ALL human `adequacy_v5` tiers
(`flawed`, `indirect_human_proxy`, `direct_partial`, `direct_rigorous`) and methodological design
combinations (`single_arm`, `non_randomized`, `open_label`, `double_blind`, `placebo`, `active`,
`usual_care`, small/large N, clinical vs biomarker surrogate endpoints).

Each case provides:
  - `protocol_text`: clean pre-results registry protocol text (for testing LLM normalizer extraction
    of `design`, `control`, `blinding`, `randomization`, `n_planned`, `primary_outcomes`),
  - `ctgov_fields`: exact structured registry fields, and
  - `expected`: deterministic `adequacy_v5`, `worst_domain_risk`, `domains`, `violated_threats`,
    and `open_threats` computed by Method v5 directly from the structured CT.gov fields.

Usage:
    python -m scripts.validation.ctgov_adequacy_bench build --out-dir /path/to/ctgov-adequacy-benchmark
    python -m scripts.validation.ctgov_adequacy_bench evaluate /path/to/benchmark.json --out baseline_v5.json
    python -m scripts.validation.ctgov_adequacy_bench score /path/to/benchmark.json baseline_v5.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path
from typing import Any

from hyparena.alternatives import threats
from hyparena.card.models import ClaimVerification, HypothesisCard
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation.rob_threats_bench import _card_from_ctgov
from scripts.validation.stage8_bench import classify_trial_clinicality, fetch_multidomain_ctgov_pool


def _card_with_v5_fields(row: dict[str, Any], cid: str) -> tuple[HypothesisCard, dict[str, Any]]:
    """Build exact CT.gov-grounded card with biomarker surrogate flag and power tier."""
    ep_cls = classify_trial_clinicality(row["primary_outcomes"]) or "biomarker"
    case_stub = {
        "case_id": cid,
        "title": row["brief_title"],
        "ctgov_protocol": row,
    }
    card = _card_from_ctgov(case_stub)
    if ep_cls == "biomarker":
        card.decisive_experiment.endpoint = "biomarker"
        card.decisive_experiment.external_validity_flags = ["unvalidated_surrogate"]
    else:
        card.decisive_experiment.endpoint = "healthspan"
        card.decisive_experiment.external_validity_flags = []

    n = row.get("n_planned")
    if isinstance(n, int) and n >= 100 and card.decisive_experiment.control != "none":
        card.decisive_experiment.n_per_contrast = str(n // 2)
        card.decisive_experiment.precision_status = "stated_for_contrast"
        card.decisive_experiment.precision_basis = f"CT.gov planned enrollment N={n} ({n // 2} per arm)"
    else:
        card.decisive_experiment.precision_status = "missing"
        card.decisive_experiment.precision_basis = ""

    impl = {
        "overall_evidence_status": "confirmed",
        "min_readiness_score": 1.0,
        "component_checks": [{"component": "intervention_delivery", "evidence_status": "confirmed", "readiness_score": 1.0, "quote": "Registered clinical intervention."}],
    }
    return card, impl


def build_benchmark(out_dir: Path, *, per_domain: int = 100, max_per_domain: int = 50) -> dict[str, Any]:
    """Harvest and stratify 250-300 real multi-domain CT.gov protocols with deterministic v5 truth."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pool = fetch_multidomain_ctgov_pool(per_domain=per_domain)

    orig_lookup = compounds.lookup
    compounds.lookup = lambda *a, **kw: None
    try:
        by_dom_adeq: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
        for row in pool:
            cid_tmp = f"CTG-{row['nct_id']}"
            card, impl = _card_with_v5_fields(row, cid_tmp)
            cv = ClaimVerification(id="c1", evidence=[], counterevidence=[])
            res = rules_v5.evaluate(card, [cv], implementation=impl, experiment_text=card.decisive_experiment.span or "")
            ck = res.checklist or {}
            doms = dict(ck.get("domains") or {})
            entry = {
                "domain": row["domain"],
                "nct_id": row["nct_id"],
                "submit_date": row.get("submit_date", ""),
                "title": row["brief_title"],
                "protocol_text": row["protocol_text"],
                "ctgov_fields": {
                    "allocation": row["allocation"],
                    "model": row["model"],
                    "masking": row["masking"],
                    "masked": row["masked"],
                    "n_planned": row["n_planned"],
                    "n_arms": len(row.get("arms") or []),
                    "arm_types": [a.get("type", "") for a in (row.get("arms") or [])],
                    "primary_outcomes": row["primary_outcomes"],
                },
                "card": card.model_dump(),
                "implementation": impl,
                "expected": {
                    "adequacy": res.adequacy,
                    "adequacy_reasons": list(res.adequacy_reasons),
                    "worst_domain_risk": res.worst_domain_risk,
                    "domains": doms,
                    "violated_threats": sorted(ck.get("violated") or []),
                    "open_threats": sorted(k for k, v in doms.items() if v != "addressed"),
                },
            }
            by_dom_adeq[(row["domain"], res.adequacy)].append(entry)

        # Stratified round-robin selection per domain across adequacy levels so no single tier dominates
        cases: list[dict[str, Any]] = []
        idx = 0
        domains = sorted({k[0] for k in by_dom_adeq})
        adeq_order = ("direct_rigorous", "direct_partial", "indirect_human_proxy", "flawed")
        for dom in domains:
            chosen: list[dict[str, Any]] = []
            buckets = {a: sorted(by_dom_adeq[(dom, a)], key=lambda x: x["nct_id"]) for a in adeq_order}
            cursors = {a: 0 for a in adeq_order}
            while len(chosen) < max_per_domain:
                progressed = False
                for a in adeq_order:
                    if cursors[a] < len(buckets[a]):
                        chosen.append(buckets[a][cursors[a]])
                        cursors[a] += 1
                        progressed = True
                        if len(chosen) >= max_per_domain:
                            break
                if not progressed:
                    break
            for item in chosen:
                idx += 1
                item["case_id"] = f"CTGA-{idx:03d}"
                item["card"]["id"] = item["case_id"]
                item["card"]["raw_id"] = item["case_id"]
                cases.append(item)
    finally:
        compounds.lookup = orig_lookup

    by_dom = dict(sorted(collections.Counter(c["domain"] for c in cases).items()))
    by_ad = dict(sorted(collections.Counter(c["expected"]["adequacy"] for c in cases).items()))
    doc = {
        "name": "ctgov-adequacy-benchmark",
        "version": "v1-2026-12-15",
        "n_cases": len(cases),
        "by_domain": by_dom,
        "by_adequacy": by_ad,
        "cases": cases,
    }
    raw = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    (out_dir / "benchmark.json").write_text(raw, encoding="utf-8")
    return {
        "n_cases": len(cases),
        "by_domain": by_dom,
        "by_adequacy": by_ad,
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12],
    }


def evaluate_baseline(bench: dict[str, Any]) -> dict[str, Any]:
    """Deterministic offline self-check of Method v5 over all frozen CT.gov cards."""
    orig_lookup = compounds.lookup
    compounds.lookup = lambda *a, **kw: None
    try:
        preds: dict[str, Any] = {}
        for c in bench["cases"]:
            card = HypothesisCard.model_validate(c["card"])
            cv = ClaimVerification(id="c1", evidence=[], counterevidence=[])
            res = rules_v5.evaluate(card, [cv], implementation=c["implementation"], experiment_text=card.decisive_experiment.span or "")
            ck = res.checklist or {}
            doms = dict(ck.get("domains") or {})
            preds[c["case_id"]] = {
                "adequacy": res.adequacy,
                "worst_domain_risk": res.worst_domain_risk,
                "domains": doms,
                "violated_threats": sorted(ck.get("violated") or []),
                "open_threats": sorted(k for k, v in doms.items() if v != "addressed"),
            }
        return {"engine": "rules_v5+threats.checklist_v5", "n_cases": len(preds), "predictions": preds}
    finally:
        compounds.lookup = orig_lookup


def score_benchmark(bench: dict[str, Any], pred_doc: dict[str, Any]) -> dict[str, Any]:
    """Score predicted `adequacy_v5` and `threats.checklist_v5` domains by adequacy tier and domain."""
    preds = pred_doc["predictions"]
    ad_ok = th_ok = full_ok = 0
    by_ad: dict[str, list[bool]] = collections.defaultdict(list)
    by_dom: dict[str, list[bool]] = collections.defaultdict(list)
    failures: list[dict[str, Any]] = []
    for c in bench["cases"]:
        cid = c["case_id"]
        exp = c["expected"]
        got = preds[cid]
        a = got["adequacy"] == exp["adequacy"]
        t = (
            got["worst_domain_risk"] == exp["worst_domain_risk"]
            and got["domains"] == exp["domains"]
            and sorted(got["violated_threats"]) == sorted(exp["violated_threats"])
        )
        both = a and t
        ad_ok += int(a)
        th_ok += int(t)
        full_ok += int(both)
        by_ad[exp["adequacy"]].append(both)
        by_dom[c["domain"]].append(both)
        if not both:
            failures.append({"case_id": cid, "expected": exp, "got": got})
    n = max(len(bench["cases"]), 1)
    return {
        "n_cases": len(bench["cases"]),
        "adequacy_exact_rate": round(ad_ok / n, 4),
        "threats_exact_rate": round(th_ok / n, 4),
        "full_exact_rate": round(full_ok / n, 4),
        "by_adequacy": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_ad.items())},
        "by_domain": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_dom.items())},
        "failures": failures[:20],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 7A real CT.gov adequacy_v5 benchmark")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_b = sub.add_parser("build")
    p_b.add_argument("--out-dir", required=True)
    p_e = sub.add_parser("evaluate")
    p_e.add_argument("benchmark")
    p_e.add_argument("--out", required=True)
    p_s = sub.add_parser("score")
    p_s.add_argument("benchmark")
    p_s.add_argument("predictions")
    p_s.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "build":
        print(json.dumps(build_benchmark(Path(args.out_dir)), indent=2, ensure_ascii=False))
    elif args.cmd == "evaluate":
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        res = evaluate_baseline(b)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_cases']} CT.gov protocols -> {args.out}")
    else:
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_benchmark(b, p)
        if args.out:
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
