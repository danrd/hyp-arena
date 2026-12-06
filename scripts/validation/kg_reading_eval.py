"""Deterministic evaluator for the longevity-kg stratified reading benchmark (dev_200 / holdout_200).

Scores any reader/verifier predictions JSON against the benchmark ground truth (`0$` LLM):
  - Exact relation accuracy on non-mutated cases (separating positive/decrease vs null `no_effect` catch rate)
  - Controlled single-feature mutation trap catch rate (`species_flip`, `sex_flip`, `direction_flip`, `endpoint_flip`)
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


def score_predictions(benchmark: dict | list, predictions: dict[str, dict] | list[dict]) -> dict:
    """Evaluate `predictions` (keyed by `case_id` or list of `{case_id, relation_to_claim, quote}`)
    against `benchmark` (`{"cases": [...]}` or `[...]`)."""
    cases = benchmark["cases"] if isinstance(benchmark, dict) else benchmark
    if isinstance(predictions, list):
        pred_map = {str(p["case_id"]): p for p in predictions if "case_id" in p}
    else:
        pred_map = {str(k): v for k, v in predictions.items()}

    n_total = len(cases)
    n_covered = 0
    pos_total, pos_exact, null_total, null_caught = 0, 0, 0, 0
    mut_total, mut_caught = 0, 0
    forbidden_hits = 0
    quote_total, quote_grounded = 0, 0
    by_mut: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [caught, total]
    confusion: Counter[tuple[str, str]] = Counter()

    for c in cases:
        cid = str(c["case_id"])
        pred = pred_map.get(cid)
        if not pred:
            continue
        n_covered += 1
        got_rel = str(pred.get("relation_to_claim") or "unknown").strip().lower()
        exp_rel = str(c.get("expected_relation") or "").strip().lower()
        forb = {str(x).strip().lower() for x in (c.get("forbidden_relations") or [])}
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
            caught = (not is_forb) and (
                got_rel == exp_rel
                or (mtype != "direction_flip" and got_rel in ("related", "insufficient", "irrelevant"))
            )
            if caught:
                mut_caught += 1
                by_mut[mtype][0] += 1
        else:
            gold_dir = str((c.get("gold_observation") or {}).get("direction") or "")
            if gold_dir == "no_effect":
                null_total += 1
                if got_rel == "direct_contradiction" and not is_forb:
                    null_caught += 1
            else:
                pos_total += 1
                if got_rel == exp_rel:
                    pos_exact += 1

    def _rate(num: int, den: int) -> float:
        return round(num / den, 4) if den else 0.0

    return {
        "n_cases": n_total,
        "n_covered": n_covered,
        "positive_exact_rate": _rate(pos_exact, pos_total),
        "positive_counts": [pos_exact, pos_total],
        "null_catch_rate": _rate(null_caught, null_total),
        "null_counts": [null_caught, null_total],
        "mutation_catch_rate": _rate(mut_caught, mut_total),
        "mutation_counts": [mut_caught, mut_total],
        "mutation_by_type": {k: {"caught": v[0], "total": v[1], "rate": _rate(v[0], v[1])} for k, v in sorted(by_mut.items())},
        "forbidden_error_rate": _rate(forbidden_hits, n_covered),
        "quote_grounding_rate": _rate(quote_grounded, quote_total),
        "confusion": {f"{e}->{g}": n for (e, g), n in sorted(confusion.items())},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Score reader predictions against longevity-kg reading benchmark.")
    ap.add_argument("benchmark", type=Path, help="Path to dev_200.json or holdout_200.json")
    ap.add_argument("predictions", type=Path, help="Path to predictions JSON")
    args = ap.parse_args()
    bench = json.loads(args.benchmark.read_text(encoding="utf-8"))
    preds = json.loads(args.predictions.read_text(encoding="utf-8"))
    print(json.dumps(score_predictions(bench, preds), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
