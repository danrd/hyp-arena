"""Measure label suggestions without letting one side of P1 confirm the other."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date
import json
from pathlib import Path
import re

from hyparena.normalization import statements, support
from scripts.validation import normalization_p1 as p1, pair_outcomes as po
from scripts.validation.p1_inputs import ROOT, digest, verified

PREVIOUS = "29b8645638558beeb6285e0d8823b299a703a6bd59630d9a974d34d86b1918a9"
CUTOFF = date(2026, 12, 17)  # synthetic fixture version only
TARGETS = {"planned.total_n", "organism.sex", "condition.diabetes_type",
           "comparison.pairing", statements.SAFETY, statements.ATTRIBUTION}


def source(slot, side, field, raw, *, guard=False):
    phase = "planned" if field.startswith(("planned.", "plan.")) else "as_reported"
    scope = support.Scope(f"fixture-{slot}", "A", "group", "A:B", phase, "target", "v1")
    return support.Source(field, raw, scope, side, "1", field, side,
                          "reviewed_field" if guard else "source_field", CUTOFF)


def observe(slot, side, field, raw):
    record = source(slot, side, field, raw)
    reading = statements.read(field, raw)
    if not reading.verify(raw):
        raise ValueError("unverified raw input")
    resolved = support.resolve(record, [], cutoff=CUTOFF)
    out = dict(S0=raw, S4=resolved["value"], evidence=asdict(reading), resolution=resolved)
    if field != statements.ATTRIBUTION:
        out["S3"] = ([reading.value] if reading.status == "resolved" else
                     sorted({p["value"] for p in resolved["suggestions"]}))
    return out


def conflict(slot, pair):
    field = {"safety": "plan.monitoring", "sample_size": "plan.allocation"}[pair["family"]]
    records = [source(slot, side, field, pair[side], guard=True) for side in ("left", "right")]
    decision = support.check_plan(*records, cutoff=CUTOFF)
    outcome = po.classify("conflict", pair["expected"], None, decision["status"],
                          refs=decision["refs"])
    if decision["value"] is not None:
        outcome = "silent_pick"
    return dict(conflict=decision, outcome=outcome, flags=[] if outcome == "conflict_flagged" else [outcome])


def report(path):
    data = path.read_bytes()
    if digest(data) != PREVIOUS:
        raise ValueError("unexpected S4-1 baseline")
    previous = json.loads(data)
    spec, pairs, hashes = verified()
    if hashes != previous["inputs"]:
        raise ValueError("frozen input mismatch")
    rows, edits = [], []
    for i, (pair, base) in enumerate(zip(pairs, previous["rows"], strict=True)):
        if base["slot"] != i or not all(po.exact(v, base[k]) for k, v in pair.items()):
            raise ValueError(f"mismatched slot {i}")
        row = dict(base, unit=tuple(base["unit"]), prior=base["outcome"], measured_now=False)
        if not pair["skip"] and pair["relation"] == "conflict":
            row.update(**conflict(i, pair), measured_now=True)
        elif not pair["skip"] and pair["field"] in TARGETS:
            sides = [observe(i, side, pair["field"], pair[side]) for side in ("left", "right")]
            for old, new in zip(base["outputs"], sides, strict=True):
                if "S4" in old and not po.exact(old["S4"], new["S4"]):
                    raise ValueError(f"unconfirmed change at slot {i}")
                # Preserve the frozen downstream projections, explicitly marked as such.
                new["inherited"] = [s for s in ("S5", "R2") if s in old]
                new.update({s: old[s] for s in new["inherited"]})
            row.update(outputs=sides, measured_now=True,
                       unit=(pair["family"], pair["lang"], "support-1", pair["field"]))
            row.update(p1.trace(pair, *sides, (None,)))
            if "S3" in sides[0] and not all(s["S3"] for s in sides):
                row["stages"]["S3"] = "incomplete_candidates"
            if "typo" in pair["variant"]:
                target = sides[1]["resolution"]
                suggestions = target["suggestions"]
                anchor = spec["families"][pair["family"]][pair["lang"]]
                marked = anchor[3 if pair["relation"] == "distinct" else 0]
                word = re.search(r"\[([^\]]+)\]", marked)[1]
                edits.append(dict(slot=i, family=pair["family"], language=pair["lang"],
                                  clean_length=len(word), variant=pair["variant"],
                                  prior_refusal=base["outcome"] == "abstain_partial",
                                  proposed=len(suggestions),
                                  hit=any(po.exact(p["value"], pair["expected"][1]) for p in suggestions),
                                  accepted=target["status"] == "resolved",
                                  reason=target["reason"]))
        rows.append(row)
    rows = po.certify(rows)
    summary = p1.summarize(rows)
    for name in ("language", "clean_length", "variant"):
        summary[name] = {str(k): dict(n=len(group), hits=sum(r["hit"] for r in group),
                                      accepted=sum(r["accepted"] for r in group))
                         for k in sorted({r[name] for r in edits})
                         if (group := [r for r in edits if r[name] == k])}
    summary["new_families"] = {f: Counter(r["outcome"] for r in rows if r["family"] == f and not r["skip"])
                               for f in ("negation", "attribution")}
    summary["prior_refusals"] = Counter("hit" if e["hit"] else "no_hit" for e in edits if e["prior_refusal"])
    summary["unsupported_acceptances"] = sum(e["accepted"] for e in edits)
    files = [Path(m.__file__) for m in (p1, po, statements, support)] + [Path(__file__)]
    files += sorted((ROOT / "hyparena/normalization").glob("*.py"))
    return dict(id="support-p1-2", baseline=PREVIOUS, inputs=hashes, rows=rows, edits=edits,
                code={str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in files},
                summary=summary, release_eligible=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = report(args.previous)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False)
        f.write("\n")
    print({k: v for k, v in result["summary"].items() if k != "units"})
    return int(bool(result["summary"]["unsupported_acceptances"] or
                    any(f != "empty_query" for r in result["rows"] for f in r["flags"])))


if __name__ == "__main__":
    raise SystemExit(main())
