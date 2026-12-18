"""Offline P1. Observe existing interfaces, never reconstruct facts from scores."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from hyparena import METHOD_V6_VERSION
from hyparena.card.canonical import dose
from hyparena.card.normalizer import duration_class
from hyparena.reading.sources import _sex
from hyparena.scoring.rules import species_key
from scripts.validation import pair_outcomes as po
from scripts.validation import wording_invariance as v1
from scripts.validation.p1_inputs import ROOT, digest, verified

STAGES = ("S0", "S1", "S2", "S3", "S4", "S5", "S6", "R2")
DECISIONS = ("gate", "adequacy", "feasibility")


def observe(probe, text):
    stages = {"S0": text}
    if probe == "unavailable":
        return stages
    if probe == "curated_sex":
        stages["S4"] = _sex([{"gender": text}])
    elif probe == "species_key":
        stages["S2"] = species_key(text)
    elif probe == "registry":
        stages["S2"] = v1.evaluate("registry", text)["target"]
    elif probe == "query":
        stages["R2"] = v1.evaluate("query", text)["target"]
    elif probe == "dose_key":
        stages["S2"] = dose(text)
    elif probe == "duration_class":
        stages["S5"] = {"duration_class": duration_class(text)}
    else:
        raw = v1.evaluate(probe, text)
        stages["S6"] = {k: raw.pop(k) for k in DECISIONS}
        raw.pop("target")
        stages["S5"] = raw
    return stages


def trace(pair, left, right, abstain):
    relation = pair["relation"]
    stages = {}
    for stage in STAGES:
        if stage not in left or stage not in right:
            stages[stage] = "not_computed"
        else:
            stages[stage] = "equal" if po.exact(left[stage], right[stage]) else "differ"
    flags = []
    outcome = "not_computed"
    if relation == "reject" and pair["probe"] == "registry":
        args = pair["expected"], left["S2"], right["S2"]
        outcome = po.classify("reject", *args)
        flags = po.guard_flags(*args)
    elif pair["family"] == "prose_swap":
        if all(stages[s] != "not_computed" for s in ("S5", "S6")):
            flags = [f"prose_change_{s}" for s in ("S5", "S6") if stages[s] == "differ"]
            outcome = "prose_changed" if flags else "prose_equal"
    elif stages["S4"] != "not_computed" and relation in ("same", "distinct"):
        outcome = po.classify(relation, pair["expected"], left["S4"], right["S4"], abstain)
        if outcome == "false_merge":
            flags.append("false_merge_S4")
    # Earlier representations are separate diagnostics, never a substitute for S4.
    if relation == "distinct":
        if pair["probe"] == "registry" and stages["S2"] == "equal" and left["S2"] is not None:
            flags.append("false_merge_S2")
        if pair["probe"] == "query":
            if not left.get("R2") or not right.get("R2"):
                flags.append("empty_query")
            elif stages["R2"] == "equal":
                flags.append("false_merge_R2")
    first = None
    if relation in {"same", "distinct"}:
        # Distinct facts may share a score. Never infer a factual merge from S5/S6.
        order = ["S4", "S5", "S6"] if relation == "same" else ["S4"]
        start = "S5" if pair["family"] == "prose_swap" else "S4"
        if pair["probe"] == "registry":
            order.insert(0, "S2")
            start = "S2"
        first, trail = po.first_divergence(order, relation, start, left, right, abstain)
        stages.update(trail)
        if "false_merge_R2" in flags:
            first = "R2"
    return dict(outcome=outcome, flags=flags, first_observed=first, stages=stages)


def run(spec, pairs):
    rows = []
    for pair in pairs:
        family, adapter = pair["family"], pair["probe"]
        unit = (family, pair["lang"], adapter, pair["field"])
        if pair["skip"]:
            rows.append(dict(**pair, unit=unit, kind="skipped", outcome="not_applicable",
                             flags=[], first_observed=None, stages={}))
            continue
        a, b = (observe(adapter, pair[k]) for k in ("left", "right"))
        kind = {"distinct": "control", "same": "invariance"}.get(pair["relation"], "guard")
        if family == "prose_swap":
            kind = "guard"
        result = trace(pair, a, b, spec["abstain_proxies"].get(family, ()))
        rows.append(dict(**pair, unit=unit, kind=kind, outputs=[a, b], **result))
    return po.certify(rows)


def summarize(rows):
    by_unit = defaultdict(list)
    for row in rows:
        if row["kind"] in {"invariance", "control"}:
            by_unit[row["unit"]].append(row)
    units = []
    for key, items in sorted(by_unit.items()):
        controls = [r for r in items if r["kind"] == "control"]
        if not any(r["variant"] == "contrast" for r in controls):
            raise ValueError(f"missing clean control: {key}")
        required = [r for r in items if "typo" not in r["variant"]]
        covered = all(r["outcome"] != "not_computed" for r in items)
        units.append(dict(unit=key, covered=covered, members=Counter(r["credit"] for r in items),
                          certified=covered and all(r["outcome"] == "discriminated" for r in controls)
                          and all(r["credit"] == "credited" for r in required if r["kind"] == "invariance")))
    considered = [r for r in rows if r["kind"] != "skipped"]
    return dict(slots=len(rows), evaluated=len(considered), units=units,
                skips=Counter(r["skip"] for r in rows if r["skip"]),
                outcomes=Counter(r["outcome"] for r in considered),
                covered_units=sum(u["covered"] for u in units),
                certified_units=sum(u["certified"] for u in units),
                flags=Counter(f for r in considered for f in r["flags"]),
                first_observed=Counter(r["first_observed"] for r in considered if r["first_observed"]),
                coverage={s: sum(r["stages"][s] != "not_computed" for r in considered) for s in STAGES},
                invariant_delta={s: sum(r["stages"][s] == "differ" for r in considered
                                        if r["kind"] == "invariance") for s in ("S5", "S6")})


def report():
    spec, pairs, hashes = verified()
    rows = run(spec, pairs)
    files = [Path(__file__), Path(v1.__file__), Path(po.__file__)]
    files += sorted((ROOT / "hyparena").rglob("*.py"))
    code = {str(f.relative_to(ROOT)): digest(f.read_bytes()) for f in files}
    return dict(id=spec["id"], method_version=METHOD_V6_VERSION, input_hashes=hashes,
                code=code, summary=summarize(rows), rows=rows,
                release_eligible=False, reason="development baseline only; P2 required")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = report()
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, sort_keys=True, ensure_ascii=False, indent=1, allow_nan=False)
        f.write("\n")
    print({k: v for k, v in result["summary"].items() if k != "units"})
    print("DEVELOPMENT ONLY — not release eligible")


if __name__ == "__main__":
    main()
