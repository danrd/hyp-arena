"""Offline diagnostic on locked P1, with the original v6 trace retained separately."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path

from hyparena.normalization import facts, keys
from scripts.validation import normalization_p1 as p1, pair_outcomes as po, wording_invariance as v1
from scripts.validation.p1_inputs import ROOT, digest, verified

BASE = "6d2d2435c19c66824ef1f55f79a752162d2204d7aaf4b535218a50149ecdeb4c"
MASS = {"lookalike_unit": 1, "ambiguous_locale": "1.5"}


def project(field, raw):
    out = {"S0": raw}
    if field == "registry.nct":
        result = keys.key("registry", raw)
        out.update(S2=result.value, evidence=asdict(result))
    elif field == "diagnostics":
        selected = v1.evaluate("background", raw, scoped_background=True)
        selected.pop("target")
        out["S6"] = {k: selected.pop(k) for k in p1.DECISIONS}
        out["S5"] = selected
    elif field in facts.FIELDS:
        fact = facts.parse(field, raw)
        if not fact.verify(raw):
            raise ValueError("evidence mismatch")
        out.update(S4=fact.value, evidence=asdict(fact))
        if field == "condition.diabetes_type":
            query = facts.diabetes_query(fact)
            if query is not None:
                out["R2"] = query
        if field == "comparison.pairing":
            p = facts.comparison_precision(v1.experiment_card("pairing", raw), fact)
            if p is not None:
                out["S5"] = dict(pairing=p["design_pairing"], size=p["n_per_contrast_unit"],
                                 mde=p["d_min_80power"])
    return out


def evaluate(pair, base):
    field = pair["field"]
    if pair["family"] in MASS:
        field = "mass.mg"
    elif pair["probe"] == "registry":
        field = "registry.nct"
    outputs = [project(field, pair[k]) for k in ("left", "right")]
    a, b = outputs
    result = p1.trace(pair, a, b, (None,))
    if field == "mass.mg":
        expected = [MASS[pair["family"]], None]
        result["guard_target"] = expected
        result["outcome"] = po.classify("reject", expected, a["S4"], b["S4"])
        result["flags"] = po.guard_flags(expected, a["S4"], b["S4"])
    if field == "condition.diabetes_type" and pair["variant"] == "contrast":
        if not all(f'type {target} diabetes' in side.get("R2", "")
                   for target, side in zip(pair["expected"], outputs)):
            result["flags"].append("query_subtype_missing")
    if field == "diagnostics":
        for stage in ("S5", "S6"):
            if not po.exact(a[stage], base["outputs"][0][stage]):
                result["flags"].append("anchor_changed_" + stage)
    return dict(**result, outputs=outputs)


def report(path):
    spec, pairs, hashes = verified()
    data = path.read_bytes()
    if digest(data) != BASE:
        raise ValueError("unexpected baseline")
    baseline = json.loads(data)
    if hashes != baseline["input_hashes"]:
        raise ValueError("baseline input mismatch")
    rows = []
    for index, (pair, base) in enumerate(zip(pairs, baseline["rows"], strict=True)):
        if not all(po.exact(v, base[k]) for k, v in pair.items()):
            raise ValueError(f"mismatched slot {index}")
        unit = (pair["family"], pair["lang"], "scoped-1", pair["field"])
        row = dict(**pair, slot=index, unit=unit, kind=base["kind"],
                   baseline_outcome=base["outcome"], baseline_flags=base["flags"])
        if pair["skip"]:
            row.update(outcome="not_applicable", flags=[], first_observed=None, stages={})
        else:
            row.update(evaluate(pair, base))
        rows.append(row)
    rows = po.certify(rows)
    summary = p1.summarize(rows)
    summary["families"] = {}
    for family in spec["families"]:
        members = [r for r in rows if r["family"] == family and not r["skip"]]
        summary["families"][family] = {
            "outcomes": Counter(r["outcome"] for r in members),
            "clean_controls": Counter(r["outcome"] for r in members if r["variant"] == "contrast"),
            "noisy_controls": Counter(r["outcome"] for r in members if r["variant"] == "contrast_with_typo"),
            "statuses": Counter(o["evidence"]["status"] for r in members for o in r["outputs"]
                                if "S4" in o),
        }
    files = [Path(m.__file__) for m in (p1, po, v1)] + [Path(__file__)]
    files += sorted((ROOT / "hyparena").rglob("*.py"))
    return dict(id="scoped-p1-v1", inputs=hashes, baseline=BASE, rows=rows, summary=summary,
                code={str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in files},
                release_eligible=False, reason="partial development projections only")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = report(args.baseline)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, sort_keys=True, ensure_ascii=False, indent=1, allow_nan=False)
        f.write("\n")
    print({k: v for k, v in result["summary"].items() if k not in ("units", "families")})


if __name__ == "__main__":
    main()
