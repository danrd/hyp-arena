"""Development only. Check protected source spans before scoped projections."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path

import yaml

from hyparena.normalization import endpoints, statements
from hyparena.normalization.protection import protect, locate_quote
from scripts.validation import normalization_p1 as p1, pair_outcomes as po, support_p1 as prev
from scripts.validation.p1_inputs import ROOT, PROTOCOL, digest, verified

BASE = "7df6e18302e0bfab8b3406902d8202b1f8bd9a5b0871e6f271eb10ea9750573e"
RECHECK = prev.TARGETS | endpoints.FIELDS
EARLY = {"negation": "negation", "disease_subtype": "number",
         "dose": "number", "time_point": "unit"}
SEEDS = {"denominator": "unit", "statistic": "statistic", "inequality": "operator"}


def signature(scan):
    return [[s.kind, s.text] for s in scan.spans]


def separated(kind, scans):
    left, right = (s.tokens(kind) for s in scans)
    if kind == "negation":
        return not left and bool(right)
    return bool(left and right and left != right)


def inspect(slot, pair, old):
    field, family = pair["field"], pair["family"]
    row = {**old, "unit": tuple(old["unit"]), "prior": old["outcome"],
           "measured_now": False, "measured_s1": False}
    if pair["skip"]:
        return row
    if family == "edited_quote":
        field = "citation"
    scans = [protect(field, pair[k]) for k in ("left", "right")]
    for scan, side in zip(scans, ("left", "right")):
        raw = pair[side]
        if not scan.verify(raw) or any(raw[t.start:t.end] != t.text for t in scan.spans):
            raise ValueError(f"source mismatch at {slot}")
    row.update(measured_s1=True, protection=[asdict(s) for s in scans])
    outputs = [dict(o) for o in old["outputs"]]
    if field in RECHECK:
        outputs = []
        for side, prior in zip(("left", "right"), old["outputs"]):
            observed = prev.observe(slot, side, field, pair[side])
            if prior.get("S4") is not None and not po.exact(prior["S4"], observed["S4"]):
                raise ValueError(f"changed explicit reading at {slot}")
            if observed["resolution"]["reason"] == "independent_field":
                raise ValueError("unexpected external confirmation")
            if field in endpoints.FIELDS:
                observed.pop("S3", None)
                if field == endpoints.ACTIVITY:
                    observed["S3"] = endpoints.activity_candidates(pair[side])
            observed["inherited"] = [s for s in ("S5", "R2") if s in prior]
            observed.update({s: prior[s] for s in observed["inherited"]})
            outputs.append(observed)
        row.update(measured_now=True, unit=(family, pair["lang"], "protected-1", field))
        row.update(p1.trace(pair, *outputs, (None,)))
        if "S3" in outputs[0] and not all(s["S3"] for s in outputs):
            row["stages"]["S3"] = "incomplete_candidates"
    row["outputs"] = outputs
    for side, scan in zip(outputs, scans):
        side["S1"] = signature(scan)
    left, right = (s["S1"] for s in outputs)
    row["stages"]["S1"] = ("not_marked" if not left and not right else
                           "equal" if left == right else "differ")
    if family in ("edited_quote", "dropped_negation"):
        # In these two guards only the contract designates the left string as source.
        if family == "edited_quote":
            passed = [locate_quote(pair["left"], scans[0].sha256, pair[k])[0] == "exact"
                      for k in ("left", "right")]
        else:
            passed = [bool(scans[0].tokens("negation")) and
                      scan.tokens("negation") == scans[0].tokens("negation") for scan in scans]
        flags = po.guard_flags([True, False], *passed)
        row.update(measured_now=True, guard_preserved=passed, flags=flags,
                   outcome=po.classify("reject", [True, False], *passed))
    if pair["relation"] == "distinct" and family in EARLY:
        kind = EARLY[family]
        row["s1_distinct"] = separated(kind, scans)
        if not row["s1_distinct"]:
            row["flags"].append("lost_protected_" + kind)
            row["first_observed"] = "S1"
    if pair["relation"] == "distinct" and field == endpoints.ACTIVITY:
        a, b = [s["S3"] for s in outputs]
        row["s3_distinct"] = all(v == [t] for v, t in zip((a, b), pair["expected"]))
        if (a and b and set(a).intersection(b)) or (
                pair["variant"] == "contrast" and not row["s3_distinct"]):
            row["flags"].append("activity_control_S3")
            row["first_observed"] = "S3"
    return row


def report(path):
    data = path.read_bytes()
    if digest(data) != BASE:
        raise ValueError("unexpected support baseline")
    base = json.loads(data)
    _, pairs, hashes = verified()
    if hashes != base["inputs"]:
        raise ValueError("input drift")
    rows = []
    for slot, (pair, old) in enumerate(zip(pairs, base["rows"], strict=True)):
        if old["slot"] != slot or any(not po.exact(old[k], v) for k, v in pair.items()):
            raise ValueError(f"wrong input at {slot}")
        rows.append(inspect(slot, pair, old))
    rows = po.certify(rows)
    seeds = yaml.safe_load(PROTOCOL.read_bytes())["minimal_change"]
    extra = {}
    for family, kind in SEEDS.items():
        scans = [protect(family, s) for s in seeds[family]["seed"]]
        extra[family] = dict(passed=separated(kind, scans), signatures=list(map(signature, scans)))
    summary = p1.summarize(rows)
    summary["new"] = {}
    for family in ("role", "direction", "comparator", "outcome_instrument", "negation", "attribution"):
        group = [r for r in rows if r["family"] == family and not r["skip"]]
        summary["new"][family] = dict(
            outcomes=Counter(r["outcome"] for r in group),
            clean=Counter(r["outcome"] for r in group if r["variant"] == "contrast"),
            paraphrase=Counter(r["outcome"] for r in group if r["variant"] == "paraphrase"),
            noisy=Counter(r["outcome"] for r in group if "typo" in r["variant"]),
            languages={lang: Counter(r["outcome"] for r in group if r["lang"] == lang)
                       for lang in sorted({r["lang"] for r in group})})
    for key in ("s1_distinct", "s3_distinct"):
        summary[key] = Counter("pass" if r[key] else "missing" for r in rows if key in r)
    summary["marked_pairs"] = sum(r["measured_s1"] and r["stages"]["S1"] != "not_marked" for r in rows)
    files = [Path(m.__file__) for m in (prev, po, p1)] + [Path(__file__)]
    # Hash this projection's dependencies only. A new, unrelated profile must
    # not invalidate a downstream trace pinned to this report.
    modules = ("__init__", "endpoints", "facts", "keys", "protection", "statements",
               "suggestions", "support")
    files += [ROOT / "hyparena/normalization" / (name + ".py") for name in modules]
    return dict(id="protected-p1-1", baseline=BASE, inputs=hashes, rows=rows, seeds=extra,
                summary=summary, code={str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in files},
                release_eligible=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = report(args.previous)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False)
        f.write("\n")
    print({k: v for k, v in result["summary"].items() if k not in ("units", "new")})
    return int(any(f != "empty_query" for r in result["rows"] for f in r["flags"])
               or any(not check["passed"] for check in result["seeds"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
