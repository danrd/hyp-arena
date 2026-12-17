"""Separate S2/S3 diagnostics. No changes to the measured S4 outcomes or credits."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path

from hyparena.normalization import keys, taxon_terms
from scripts.validation import pair_outcomes as po
from scripts.validation.p1_inputs import ROOT, digest, verified

BASE = "b3567000b115504a0879f0680d64d4b79f89abda805f0dd65e596212079794be"
STAGE = {"species": "S3", "identifier_digit": "S2", "collision": "S2"}


def project(family, raw):
    if family == "species":
        return taxon_terms.candidate(raw)
    return keys.key({"identifier_digit": "registry", "collision": "label"}[family], raw)


def report(path):
    data = path.read_bytes()
    if digest(data) != BASE:
        raise ValueError("unexpected protected P1 input")
    base = json.loads(data)
    _, pairs, hashes = verified()
    if base["inputs"] != hashes:
        raise ValueError("input drift")
    rows = []
    for i, (pair, old) in enumerate(zip(pairs, base["rows"], strict=True)):
        if old["slot"] != i or any(not po.exact(old[k], v) for k, v in pair.items()):
            raise ValueError(f"changed slot {i}")
        if old["outcome"] != "not_computed":
            continue
        family = pair["family"]
        readings = [project(family, pair[k]) for k in ("left", "right")]
        values = [r.value for r in readings]
        if family == "identifier_digit" and values != [r["S2"] for r in old["outputs"]]:
            raise ValueError(f"registry drift {i}")
        outcome = po.classify(pair["relation"], pair["expected"], *values, (None,))
        flags = []
        if family == "collision" and not po.exact(values, pair["expected"]):
            flags.append("literal_changed")
        if outcome not in ("literal", "kept_correct", "discriminated", "abstain_partial", "abstain_both"):
            flags.append("wrong_projection")
        if pair["variant"] == "contrast" and outcome != "discriminated":
            flags.append("missing_contrast")
        if "typo" in pair["variant"] and values[1] is not None:
            flags.append("review_literal_collision")
        rows.append(dict(slot=i, family=family, lang=pair["lang"], variant=pair["variant"],
                         stage=STAGE[family], evidence=list(map(asdict, readings)),
                         early_outcome=outcome, flags=flags))
    files = [Path(m.__file__) for m in (keys, taxon_terms, po)] + [Path(__file__)]
    return dict(id="early-p1-1", baseline=BASE, inputs=hashes, rows=rows,
                code={str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in files},
                summary={f: Counter(r["early_outcome"] for r in rows if r["family"] == f) for f in STAGE},
                release_eligible=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = report(args.previous)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False)
        f.write("\n")
    print(result["summary"])
    return int(any(r["flags"] for r in result["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
