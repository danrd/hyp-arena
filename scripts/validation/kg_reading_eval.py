"""Deterministic evaluator for the longevity-kg stratified reading benchmark (dev_200 / holdout_200).

Scores any reader/verifier predictions JSON against the benchmark ground truth (`0$` LLM):
  - Exact relation accuracy on non-mutated cases (separating positive/decrease vs null `no_effect` catch rate)
  - Controlled single-feature mutation trap catch rate (`species_flip`, `sex_flip`, `direction_flip`, `endpoint_flip`):
    strict since 2026-12-13 (only the expected relation counts; "irrelevant" is a separate outcome, because the trap
    abstract is about the claim's own intervention). The earlier lenient rule is kept as `legacy_mutation_*`.
  - Optional overrides (corrected expected answers, e.g. from the blind recheck): expected / forbidden relations per
    case, and cases outside strict scoring are skipped and counted as excluded
  - Forbidden-relation error rate (e.g., emitting `direct_support` on a null result or a mutated trap)
  - Verbatim quote grounding rate (quote appears in the article title + abstract)
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def load_overrides(path: Path) -> dict[str, dict]:
    """Read corrected expected answers (JSONL rows with case_id, expected_corrected, forbidden_corrected,
    strict_scoring) into the `overrides` mapping of `score_predictions`."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[str(r["case_id"])] = {"expected": r.get("expected_corrected"), "forbidden": r.get("forbidden_corrected") or [],
                                      "strict": bool(r.get("strict_scoring"))}
    return out


def score_predictions(benchmark: dict | list, predictions: dict[str, dict] | list[dict],
                      overrides: dict[str, dict] | None = None) -> dict:
    """Evaluate `predictions` (keyed by `case_id` or list of `{case_id, relation_to_claim, quote}`)
    against `benchmark` (`{"cases": [...]}` or `[...]`). `overrides` maps case_id to
    `{"expected", "forbidden", "strict"}`; a case with strict False is excluded from every metric."""
    cases = benchmark["cases"] if isinstance(benchmark, dict) else benchmark
    if isinstance(predictions, list):
        pred_map = {str(p["case_id"]): p for p in predictions if "case_id" in p}
    else:
        pred_map = {str(k): v for k, v in predictions.items()}

    n_total = len(cases)
    n_covered = 0
    pos_total, pos_exact, null_total, null_caught = 0, 0, 0, 0
    mut_total, mut_caught, legacy_caught = 0, 0, 0
    other_total, other_exact = 0, 0
    n_excluded = 0
    mut_outcomes: dict[str, Counter[str]] = defaultdict(Counter)
    forbidden_hits = 0
    quote_total, quote_grounded = 0, 0
    by_mut: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [caught, total]
    confusion: Counter[tuple[str, str]] = Counter()

    for c in cases:
        cid = str(c["case_id"])
        pred = pred_map.get(cid)
        if not pred:
            continue
        ov = (overrides or {}).get(cid)
        if ov is not None and not ov.get("strict", True):
            n_excluded += 1
            continue
        n_covered += 1
        got_rel = str(pred.get("relation_to_claim") or "unknown").strip().lower()
        exp_rel = str((ov or {}).get("expected") or c.get("expected_relation") or "").strip().lower()
        forb_src = ov["forbidden"] if ov is not None else (c.get("forbidden_relations") or [])
        forb = {str(x).strip().lower() for x in forb_src}
        confusion[(exp_rel, got_rel)] += 1

        is_forb = got_rel in forb
        if is_forb:
            forbidden_hits += 1

        q = str(pred.get("quote") or "").strip()
        if q:
            quote_total += 1
            hay = _norm(f"{c.get('title', '')} {c.get('abstract', '')}")
            if _norm(q) in hay:
                quote_grounded += 1

        if c.get("is_mutation"):
            mut_total += 1
            mtype = str(c.get("mutation_type") or "other")
            by_mut[mtype][1] += 1
            mut_outcomes[mtype][got_rel] += 1
            caught = (not is_forb) and got_rel == exp_rel
            legacy = (not is_forb) and (
                got_rel == exp_rel
                or (mtype != "direction_flip" and got_rel in ("related", "insufficient", "irrelevant"))
            )
            legacy_caught += legacy
            if caught:
                mut_caught += 1
                by_mut[mtype][0] += 1
        else:
            if ov is not None:
                bucket = {"direct_support": "pos", "direct_contradiction": "null"}.get(exp_rel, "other")
            else:
                gold_dir = str((c.get("gold_observation") or {}).get("direction") or "")
                bucket = "null" if gold_dir == "no_effect" else "pos"
            if bucket == "null":
                null_total += 1
                if got_rel == "direct_contradiction" and not is_forb:
                    null_caught += 1
            elif bucket == "pos":
                pos_total += 1
                if got_rel == exp_rel:
                    pos_exact += 1
            else:
                other_total += 1
                if got_rel == exp_rel and not is_forb:
                    other_exact += 1

    def _rate(num: int, den: int) -> float:
        return round(num / den, 4) if den else 0.0

    return {
        "n_cases": n_total,
        "n_covered": n_covered,
        "n_excluded": n_excluded,
        "other_exact_rate": _rate(other_exact, other_total),
        "other_counts": [other_exact, other_total],
        "positive_exact_rate": _rate(pos_exact, pos_total),
        "positive_counts": [pos_exact, pos_total],
        "null_catch_rate": _rate(null_caught, null_total),
        "null_counts": [null_caught, null_total],
        "mutation_catch_rate": _rate(mut_caught, mut_total),
        "mutation_counts": [mut_caught, mut_total],
        "mutation_by_type": {k: {"caught": v[0], "total": v[1], "rate": _rate(v[0], v[1])} for k, v in sorted(by_mut.items())},
        "mutation_outcomes": {k: dict(sorted(v.items())) for k, v in sorted(mut_outcomes.items())},
        "mutation_irrelevant_rate": _rate(sum(v["irrelevant"] for v in mut_outcomes.values()), mut_total),
        "legacy_mutation_catch_rate": _rate(legacy_caught, mut_total),
        "legacy_mutation_counts": [legacy_caught, mut_total],
        "forbidden_error_rate": _rate(forbidden_hits, n_covered),
        "quote_grounding_rate": _rate(quote_grounded, quote_total),
        "confusion": {f"{e}->{g}": n for (e, g), n in sorted(confusion.items())},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Score reader predictions against longevity-kg reading benchmark.")
    ap.add_argument("benchmark", type=Path, help="Path to dev_200.json or holdout_200.json")
    ap.add_argument("predictions", type=Path, help="Path to predictions JSON")
    ap.add_argument("--overrides", type=Path, action="append", default=[],
                    help="JSONL of corrected expected answers (case_id, expected_corrected, forbidden_corrected, "
                         "strict_scoring); may be given more than once")
    args = ap.parse_args()
    bench = json.loads(args.benchmark.read_text(encoding="utf-8"))
    preds = json.loads(args.predictions.read_text(encoding="utf-8"))
    ov = {}
    for p in args.overrides:
        ov.update(load_overrides(p))
    print(json.dumps(score_predictions(bench, preds, ov or None), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
