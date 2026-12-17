"""Empty terms and collisions across scripts. No external data or inference."""
import argparse
import hashlib
import json
from itertools import combinations
from pathlib import Path

import yaml

from hyparena.alternatives.alternatives_v3 import _content_tokens
from hyparena.evolution.evolution_rules import _content
from hyparena.search.search_rank import query_terms, tokens

SPEC = Path(__file__).resolve().parents[2] / "specs/whole-system/wording-token-loss-2026-12-17.yaml"
PATHS = {
    "search.search_rank.query_terms": lambda s: query_terms([s]),
    "search.search_rank.tokens": tokens,
    "alternatives.alternatives_v3._content_tokens": _content_tokens,
    "evolution.evolution_rules._content": _content,
}


def diagnose(spec):
    rows = []
    for path in spec["paths"]:
        for index, language in enumerate(spec["languages"]):
            labels = {key: values[index] for key, values in spec["concepts"].items()}
            results = {key: sorted(set(PATHS[path](text))) for key, text in labels.items()}
            rows.append(dict(path=path, language=language, labels=labels, terms=results,
                             lost=[k for k, v in results.items() if not v],
                             collisions=[[a, b] for a, b in combinations(results, 2)
                                         if results[a] and results[a] == results[b]]))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    raw = SPEC.read_bytes()
    spec = yaml.safe_load(raw)
    rows = diagnose(spec)
    passed = bool(rows) and not any(r["lost"] or r["collisions"] for r in rows)
    report = dict(id=spec["id"], spec_sha256=hashlib.sha256(raw).hexdigest(),
                  runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  rows=rows, passed=passed)
    args.out.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print("PASS" if passed else "FAIL", report["id"])
    return int(args.strict and not passed)


if __name__ == "__main__":
    raise SystemExit(main())
