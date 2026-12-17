"""Pair outcome classes, first divergent stage and certified invariance for the normalization benchmark v2.

Pure functions, no model, network or method import. The protocol is
specs/whole-system/normalization-benchmark-2026-12-17.yaml (docs/validation/normalization-benchmark.md).

    python -m scripts.validation.pair_outcomes check
    python -m scripts.validation.pair_outcomes reclassify RUN_V1.json --out OUT.json

`reclassify` re-reads a saved v1 report (scripts/validation/wording_invariance.py) under the v2 classes.
It does not re-run anything and does not change the v1 PASS/FAIL.
"""
import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "specs/whole-system/normalization-benchmark-2026-12-17.yaml"
DISPUTES = ROOT / "specs/whole-system/normalization-disputes-2026-12-17.yaml"
RELATIONS = {"same", "equivalent", "distinct", "reject", "conflict", "collision"}
MISSING = object()   # stage not computed by the implementation under test


def classify(relation, expected, left, right, abstain=frozenset()):
    """Outcome class of one pair at one stage. expected = (value for left, value for right)."""
    if relation not in RELATIONS:
        raise ValueError(relation)
    ea, eb = expected
    # a refusal value is an abstention only where the protocol does not expect exactly that value
    la, ra = _is(left, abstain) and left != ea, _is(right, abstain) and right != eb
    if relation in {"same", "equivalent"}:
        if la and ra:
            return "abstain_both"
        if la or ra:
            other_ok = (right == eb) if la else (left == ea)
            return "abstain_partial" if other_ok else "broken_both_wrong"
        if left == right:
            return "kept_correct" if (left == ea and right == eb) else "kept_wrong"
        ok_l, ok_r = left == ea, right == eb
        return "broken_lost" if ok_l and not ok_r else "broken_gained" if ok_r and not ok_l else "broken_both_wrong"
    if relation == "distinct":
        if ea == eb:
            raise ValueError("distinct pair with equal expectations")
        if la and ra:
            return "abstain_both"
        if la or ra:
            other_ok = (right == eb) if la else (left == ea)
            return "abstain_partial" if other_ok else "wrong_split"
        if left == right:
            return "false_merge"
        return "discriminated" if (left == ea and right == eb) else "wrong_split"
    if relation == "reject":
        if left != ea:
            return "anchor_wrong"
        if ra or right is None or right == eb:
            return "rejected"
        return "false_accept" if right == ea else "other_value"
    if relation == "conflict":
        # one evaluation over both statements; expected[1] is the conflict status value
        return "conflict_flagged" if right == eb else "silent_pick"
    # collision: expected = (intended value, literal value)
    if ra:
        return "abstained"
    return "literal" if right == eb else "recovered_unconfirmed" if right == ea else "other_value"


def _is(value, abstain):
    try:
        return value in abstain
    except TypeError:
        return False


def first_divergence(order, relation, start, left, right, abstain=frozenset()):
    """First stage >= start where the pair departs from its relation, or None.

    left/right map stage -> value; a missing stage is skipped (not_computed), never treated as equal.
    same/equivalent: first computed stage with unequal values. distinct: first computed stage with equal
    confident values (a false merge). Returns (stage, [(stage, status)]) where status is equal, differ,
    abstain or not_computed.
    """
    if start not in order:
        raise ValueError(start)
    trail, hit = [], None
    for stage in order[order.index(start):]:
        a, b = left.get(stage, MISSING), right.get(stage, MISSING)
        if a is MISSING or b is MISSING:
            trail.append((stage, "not_computed"))
            continue
        if _is(a, abstain) or _is(b, abstain):
            trail.append((stage, "abstain"))
            continue
        status = "equal" if a == b else "differ"
        trail.append((stage, status))
        if hit is None and ((relation in {"same", "equivalent"} and status == "differ")
                            or (relation == "distinct" and status == "equal")):
            hit = stage
    return hit, trail


def certify(rows):
    """rows: dicts with unit (hashable), kind ('invariance' or 'control') and outcome.

    Returns the rows with `credit`: credited, kept_uncertified, no_control, or the outcome itself.
    """
    controls = defaultdict(list)
    for r in rows:
        if r["kind"] == "control":
            controls[r["unit"]].append(r["outcome"])
    out = []
    for r in rows:
        credit = r["outcome"]
        if r["kind"] == "invariance" and r["outcome"] == "kept_correct":
            seen = controls.get(r["unit"])
            credit = "no_control" if not seen else "credited" if "discriminated" in seen else "kept_uncertified"
        out.append({**r, "credit": credit})
    return out


# ---- spec validation -------------------------------------------------------------------------------------------

def load(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def validate(spec, disputes=None, obligations=None, probes=None):
    errs = []
    stages = {b: [s[0] for s in spec["stages"][b]] for b in spec["stages"]}
    allowed = {s for v in stages.values() for s in v}
    same, minimal, guards = spec["same_meaning"], spec["minimal_change"], spec["guards"]
    if set(spec["relations"]) != RELATIONS:
        errs.append(f"relations must be {sorted(RELATIONS)}")
    for k, v in same.items():
        if v.get("merge_at") not in allowed:
            errs.append(f"same_meaning.{k}: merge_at {v.get('merge_at')!r} not a stage")
        if not (isinstance(v.get("seed"), list) and len(v["seed"]) == 2):
            errs.append(f"same_meaning.{k}: seed must be a pair")
    for k, v in minimal.items():
        if v.get("distinct_from") not in allowed:
            errs.append(f"minimal_change.{k}: distinct_from not a stage")
        if not isinstance(v.get("protected"), bool):
            errs.append(f"minimal_change.{k}: protected must be bool")
        if not (isinstance(v.get("seed"), list) and len(v["seed"]) == 2 and v["seed"][0] != v["seed"][1]):
            errs.append(f"minimal_change.{k}: seed must be two different strings")
        for m in v.get("may_merge", []):
            if m not in allowed or stages["main"].index(m) <= stages["main"].index(v["distinct_from"]):
                errs.append(f"minimal_change.{k}: may_merge {m} must be a later main stage")
    if set(same) & set(minimal):
        errs.append(f"family in both groups: {set(same) & set(minimal)}")
    targets = set(same) | set(minimal) | {f"{g}.{k}" for g in ("reject", "conflict") for k in guards[g] if k != "note"}
    cw = spec["crosswalk"]
    for name, ref in cw.items():
        bad = {k: v for k, v in ref.items() if v not in targets}
        if bad:
            errs.append(f"crosswalk.{name}: unknown targets {bad}")
    if obligations is not None and sorted(cw["obligations_v1"]) != list(range(len(obligations["obligations"]))):
        errs.append("crosswalk.obligations_v1 must map every v1 obligation index exactly once")
    if probes is not None:
        if set(cw["cases_v1"]) != {c[0] for c in probes["cases"]}:
            errs.append("crosswalk.cases_v1 must map every v1 case")
        if sorted(cw["extra_v1"]) != list(range(len(probes["extra"]))):
            errs.append("crosswalk.extra_v1 must map every v1 extra pair")
        if sorted(cw["queries_v1"]) != list(range(len(probes["queries"]))):
            errs.append("crosswalk.queries_v1 must map every v1 query pair")
        for a, b in probes["contrasts"]:
            if cw["cases_v1"].get(a) != cw["cases_v1"].get(b):
                errs.append(f"v1 contrast {a}/{b} maps to two families")
    p1 = spec["pilot"]["P1"]
    for f in p1["families"]:
        if f not in minimal:
            errs.append(f"pilot.P1 family {f} not in minimal_change")
    if disputes is not None:
        ids = [e["id"] for e in disputes["entries"]]
        if len(ids) != len(set(ids)):
            errs.append("duplicate dispute ids")
        groups = {"same_meaning", "minimal_change", "collision"}
        for e in disputes["entries"]:
            if e["family"] not in set(same) | set(minimal) | groups:
                errs.append(f"dispute {e['id']}: unknown family {e['family']}")
            for k in ("pair", "question", "options", "interim", "blocks", "decide"):
                if k not in e:
                    errs.append(f"dispute {e['id']}: missing {k}")
    return errs


# ---- v1 reclassification ---------------------------------------------------------------------------------------

# v5 has no explicit refusal status. These values are its nearest equivalent of "not recognised" and are treated
# as abstentions so they are not counted as confident answers; this is a reading of v5, not a v5 property.
V1_ABSTAIN = {"effect": {"unclear"}, "blind": {"unreported"}, "measure": {None}}
V1_RELATION = {"translate": "same", "delete": "same", "swap": "same", "format": "same",
               "contrast": "distinct", "query": "distinct"}


def reclassify(report, spec):
    cw = spec["crosswalk"]
    rows = []
    for r in report["rows"]:
        group, adapter = r["group"], r["adapter"]
        a, b = r["left"]["output"]["target"], r["right"]["output"]["target"]
        abstain = frozenset(V1_ABSTAIN.get(adapter, ()))
        if group == "clean":
            continue
        if group == "identifier":
            relation = "reject" if r["expected"][1] is None else "distinct"
        else:
            relation = V1_RELATION[group]
        if group == "query":
            expected = ("__nonempty_a__", "__nonempty_b__")
            outcome = "discriminated" if (a and b and a != b) else "false_merge" if a == b else "wrong_split"
        else:
            expected = tuple(r["expected"])
            outcome = classify(relation, expected, a, b, abstain)
        if r["language"] == "shared":
            family = cw["extra_v1"].get(int(r["case"].rsplit("-", 1)[1])) if group != "query" else cw["queries_v1"][0]
            unit = ("shared", r["case"])
        else:
            first = r["case"].split("/")[0]
            family = cw["cases_v1"][first]
            unit = (adapter, r["language"])
        kind = "control" if relation == "distinct" and r["language"] != "shared" else "invariance" \
            if relation == "same" else "guard"
        rows.append(dict(group=group, case=r["case"], language=r["language"], adapter=adapter, family=family,
                         relation=relation, kind=kind, outcome=outcome,
                         unit=(r["case"].split("/")[0] if kind != "control" else None, r["language"]),
                         pair_cases=r["case"].split("/") if kind == "control" else None))
    # a control covers both member cases in its language
    expanded = []
    for row in rows:
        if row["kind"] == "control":
            for c in row["pair_cases"]:
                expanded.append({**row, "unit": (c, row["language"])})
        else:
            expanded.append(row)
    certified = [r for r in certify(expanded) if r["kind"] != "control" or r["unit"][0] == r["pair_cases"][0]]
    summary = defaultdict(Counter)
    for r in certified:
        summary[r["group"]][r["credit"]] += 1
        summary[r["group"] + "/" + r["language"]][r["credit"]] += 1
    units = defaultdict(Counter)
    for r in certified:
        if r["kind"] == "invariance":
            units[r["unit"]][r["credit"]] += 1
    return dict(rows=[{k: v for k, v in r.items() if k not in {"pair_cases"}} for r in certified],
                summary={k: dict(v) for k, v in sorted(summary.items())},
                units={f"{u[0]}/{u[1]}": dict(c) for u, c in sorted(units.items())})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    r = sub.add_parser("reclassify")
    r.add_argument("run", type=Path)
    r.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    spec = load(SPEC)
    if a.cmd == "check":
        errs = validate(spec, load(DISPUTES), load(ROOT / spec["reuses"]["obligations_v1"]),
                        load(ROOT / spec["reuses"]["probes_v1"]))
        for e in errs:
            print(e)
        print("OK" if not errs else f"{len(errs)} problems")
        return int(bool(errs))
    raw = a.run.read_bytes()
    out = reclassify(json.loads(raw), spec)
    out.update(spec_sha256=hashlib.sha256(SPEC.read_bytes()).hexdigest(),
               run_sha256=hashlib.sha256(raw).hexdigest(),
               runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    a.out.write_text(json.dumps(out, ensure_ascii=False, sort_keys=True, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in out["summary"].items() if "/" not in k}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
