"""Frozen invented checks of the agreed exclusion rule on the combined assembly. No weights, no policy.

Run with python -m scripts.validation.exclusion_grid --out FILE.
"""
from __future__ import annotations

import argparse
import copy
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from hyparena import prespec
from hyparena.scoring import combined, exclusion
from hyparena.tools import compounds
from scripts.validation import combined_order_grid as rows

SPEC = Path("specs/scoring/v62-combined-acceptance-2026-12-30-r12.yaml")
CLAIMS = dict(outcome="c1", background="b1")
RESULT = dict({"pass": "not_excluded"}, filtered="excluded")


def load():
    spec = prespec.load(SPEC)
    for old in spec["amends"]:
        if prespec.digest(Path(old["file"]).read_text()) != old["sha256"]:
            raise ValueError(f"{old['file']} changed after this revision")
    step, first = rows.load(), prespec.load(spec["amends"][0]["file"])
    rules = prespec.load(spec["amends"][-1]["file"])
    step["all_records"].update(rules["records"])
    return dict(rules, step=step, first=first, not_comparable=set(spec["parity_not_comparable"]))


def _old(first, name, case, place="outcome", mirror=False, **places):
    """A case of revision 1 in the terms of this one."""
    want = case
    if mirror:
        want = case["mirror"] if isinstance(case.get("mirror"), dict) else dict(gate=["pass"])
    gate, claim = want["gate"], first["claims"][case.get("claim", "numeric")]
    result = [RESULT[gate[0]]] if len(gate) == 1 else ["undecided", *want["open"]["gate"]]
    out = {"outcome": [], "background": [], **(places or {place: case["records"]}), "mirror": mirror,
           "margin": claim, "result" if place == "outcome" else "result_background": result, "at_least": True}
    if want.get("blocked") != "undecided":
        out["blocked"] = want.get("blocked", False)
    if case.get("warning"):
        out.update(balance=["1", "3"], warning=True)
    return out


def manifest(spec):
    first, cases = spec["first"], {}
    families = first["families"]
    for family in ("F1_identity", "F2_applicability", "F3_overlap", "F4_gate"):
        for name, case in families[family]["cases"].items():
            if family == "F1_identity" and name == "two_ids":
                case = dict(case, gate=["pass", "filtered"], open={"gate": ["multiple_study_ids"]})    # revision 2
            cases[name] = _old(first, name, case)
            if family != "F4_gate":
                if case.get("mirror", True) is not False:
                    cases[name + "/mirror"] = _old(first, name, case, mirror=True)
            elif "background" in case.get("location", families[family]["location"]):
                cases[name + "/background"] = _old(first, name, case, place="background")
    for name, case in families["T14_routes"]["cases"].items():
        place = "background" if case["location"] == ["background"] else "outcome"
        via = case.get("via_d6", [])
        own = [] if case.get("outcome_empty") else [r for r in case["records"] if r not in via or r == "n80"]
        cases[name] = _old(first, name, case, place, **({"background": case["records"]} if place == "background" else
                                                        {"outcome": own, "background": [f"{r}@d6" for r in via]}))
    for name in spec["step"]["neighbours"]:
        _, summary, neighbour, sign, location = name.split("/")
        excluded = sign == "minus" and (summary == "meta_analysis" or neighbour == "rct")
        case = dict(records=[f"summary_{summary}_{sign}", f"neighbour_{neighbour}_{sign}"], gate=["filtered" if excluded else "pass"])
        cases[name] = _old(first, name, case, "background" if location == "background" else "outcome")
    n_old = len(cases)
    for name, case in spec["cases"].items():
        if name in cases:
            raise ValueError("Repeated case names")
        cases[name] = {"outcome": [], "background": [], **case}
    return cases, n_old


def interval(spec, name, mirror):
    """Of the invented record: d of its kind plus or minus the half width for N, both frozen in revision 1."""
    base = name.partition("@")[0]
    kind, n = spec["step"]["all_records"][base][3], spec["step"]["all_records"][base][4]
    d = Decimal(str(spec["step"]["kinds"][rows.MIRROR_KIND.get(kind, kind) if mirror else kind]["d"]))
    half = Decimal(str(spec["first"]["half_width"][n]))
    return [str(d - half), str(d + half)]


def inputs(spec, case, move=None, reverse=False):
    """((card, assembly arguments), stage 4 arguments, alias of a record ID)."""
    places = {p: list(case[p])[::-1 if reverse else 1] for p in ("outcome", "background")}
    if move:
        places = {move: places["outcome"] or places["background"], ({"outcome", "background"} - {move}).pop(): []}
    want = {k: case[k] for k in ("none", "record", "critical") if k in case}
    if move and "critical" in want:
        want["critical"] = {move: next(iter(want["critical"].values()))}
    args, alias = rows.inputs(spec["step"], dict(places, alternative=[], want=want, marks=case.get("marks", {}),
                                                 mirror=case.get("mirror", False)), reverse=reverse)
    given = case.get("margin", "numeric")
    claim = spec["first"]["claims"]["numeric"] if isinstance(given, str) else given
    margin = dict(operator=claim["operator"], value=claim["target"], measure=claim["scale"], source_ref="example parameter")
    if isinstance(given, str) and given not in ("numeric", "absent", "background_only", "other_measure"):
        margin["value"] = given
    if given == "other_measure":
        margin["measure"] = "other scale"
    on = [] if given == "absent" or margin["value"] is None else ["b1"] if given == "background_only" else ["c1", "b1"]
    estimates = {}
    for ref, name in alias.items():
        bounds = case.get("interval", {}).get(name, interval(spec, name, case.get("mirror", False)))
        if bounds and name.partition("@")[0] != "n5000_no_interval":
            estimates[ref] = dict(lower=bounds[0], upper=bounds[1], orientation="forward", measure="smd", source_ref=f"invented {name}")
    more = dict(margins={c: margin for c in on}, estimates=estimates)
    if (state := case.get("necessity", "necessary")) != "absent":
        more["necessity"] = {"b1": dict(state=state, source_ref="example")}
    if "balance" in case:
        plus, minus = case["balance"]
        more["balance"] = {c: dict(plus=plus, minus=minus, source_ref="invented") for p, c in CLAIMS.items() if places[p]}
    return args, more, alias


def build(args, more, evaluate):
    assembly = combined.assemble(*args)
    return assembly, evaluate(args[0], assembly, **more)


def view(result, alias, assembly):
    """Results without positions. The two decisions of each claim, its questions and both sides."""
    names = {p.path: alias[p.reference] for p in assembly.view.places}
    label = lambda pairs: sorted((names[path.split(" -> ")[0]], n) for path, n in pairs)
    return {c.claim_id: (c.refutation, c.outcome, c.questions, label(c.refuting), label(c.blocking), c.blocked_by_direct_plus,
                         c.warnings) for c in result.claims}


def check(spec, case, evaluate=exclusion.evaluate):
    errors = []
    args, more, alias = inputs(spec, case)
    before = copy.deepcopy((rows.snapshot(args), more))
    assembly, result = build(args, more, evaluate)
    frozen, by_claim = repr(assembly), {c.claim_id: c for c in result.claims}
    for place, claim_id in CLAIMS.items():
        found, want = by_claim[claim_id], case.get("result" if place == "outcome" else "result_background", ["not_excluded"])
        questions = found.questions if found.outcome == "undecided" else ()
        same = set(want[1:]) <= set(questions) if case.get("at_least") else set(want[1:]) == set(questions)
        if found.outcome != want[0] or not same or (found.outcome == "undecided") != bool(questions):
            errors.append(f"result_{place}")
    main = by_claim["c1" if case["outcome"] or not case["background"] else "b1"]
    if "blocked" in case and (main.blocked_by_direct_plus != case["blocked"] or (case["blocked"] and not (
            main.refuting and main.blocking and all(n for _, n in main.refuting + main.blocking)))):
        errors.append("blocked")
    if "warning" in case and bool(main.warnings) != case["warning"]:
        errors.append("warning")
    if "card" in case and result.outcome != case["card"]:
        errors.append("card")
    names = {p.path: alias[p.reference] for p in assembly.view.places}
    gaps = {names[f.path]: list(f.gaps) for f in result.findings if f.gaps}
    if gaps != case.get("gaps_seen", {}):
        errors.append("gaps")

    seen = view(result, alias, assembly)
    if repr(evaluate(args[0], assembly, **more)) != repr(result) or repr(assembly) != frozen or (rows.snapshot(args), more) != before:
        errors.append("replay")
    moved, extra, _ = inputs(spec, case, reverse=True)
    again, other = build(moved, extra, evaluate)
    if view(other, alias, again) != seen:
        errors.append("orders")
    for plus, minus in ((0, 9), (9, 0), (1, 1)):
        given = {c: dict(plus=plus, minus=minus, source_ref="invented") for c in CLAIMS.values()}
        varied = view(evaluate(args[0], assembly, **dict(more, balance=given)), alias, assembly)
        if {k: v[:-1] for k, v in varied.items()} != {k: v[:-1] for k, v in seen.items()}:
            errors.append("balance")
    if bool(case["outcome"]) != bool(case["background"]) and not any("@" in r for r in case["background"]) and (
            case.get("margin") != "background_only"):
        both = []
        for place, claim_id in CLAIMS.items():
            there, extra, _ = inputs(spec, case, move=place)
            base, out = build(there, extra, evaluate)
            decided = sorted((alias[p.reference], d.outcome, d.reason) for p in base.view.places for d in base.decisions if d.path == p.path)
            both.append([decided, *((v[0], tuple(q for q in v[2] if q != "premise_necessity"), *v[3:6]) for k, v in view(out, alias, base).items() if k == claim_id)])
        if both[0][1:] != both[1][1:]:             # always compared, a difference is excused by other admitted rows only
            errors.append("parity" if both[0][0] == both[1][0] else "parity_other_rows")
    return errors


def pair(spec, full, gap, evaluate=exclusion.evaluate):
    """The two rows of a pair are seen alike but for the gap and the questions it raises."""
    seen = []
    for name in (full, gap):
        args, more, _ = inputs(spec, spec["cases_all"][name])
        assembly, result = build(args, more, evaluate)
        seen.append(([(v.path, v.side, v.unit) for v in assembly.votes],
                     [(f.path, f.side, f.n_total, f.direct, f.precision, f.detail) for f in result.findings],
                     [f.gaps for f in result.findings if f.gaps]))
    return seen[0][:2] == seen[1][:2] and not seen[0][2] and bool(seen[1][2])


def refused(kind):
    margin = dict(operator=">=", value="0.4", measure="smd", source_ref="example")
    estimate = dict(lower="-0.1", upper="0.2", orientation="forward", measure="smd", source_ref="example")
    good = [(exclusion.Margin, margin), (exclusion.Estimate, estimate), (exclusion.Necessity, dict(state="necessary", source_ref="x")),
            (exclusion.Balance, dict(plus=1, minus=2, source_ref="x"))]
    for model, data in good:
        model.model_validate(data)
    model, data = {
        "margin_without_source": (exclusion.Margin, dict(margin, source_ref=" ")),
        "margin_unknown_operator": (exclusion.Margin, dict(margin, operator="about")),
        "margin_without_value": (exclusion.Margin, {k: v for k, v in margin.items() if k != "value"}),
        "interval_without_source": (exclusion.Estimate, dict(estimate, source_ref="")),
        "interval_unordered": (exclusion.Estimate, dict(estimate, lower="0.3")),
        "interval_not_finite": (exclusion.Estimate, dict(estimate, upper="NaN")),
        "ratio_not_positive": (exclusion.Estimate, dict(estimate, kind="ratio")),
        "necessity_without_source": (exclusion.Necessity, dict(state="necessary", source_ref="")),
        "unknown_necessity": (exclusion.Necessity, dict(state="perhaps", source_ref="x")),
        "balance_without_source": (exclusion.Balance, dict(plus=1, minus=2)),
        "balance_negative": (exclusion.Balance, dict(plus=-1, minus=2, source_ref="x")),
    }[kind]
    try:
        model.model_validate(data)
    except ValueError:
        return True
    return False


def run(spec):
    cases, n_old = manifest(spec)
    spec["cases_all"], limits = cases, spec["acceptance"]
    if (n_old, len(cases) - n_old, len(spec["refused_inputs"])) != (
            limits["from_revision_1"], limits["cases"], limits["refused_inputs"]):
        raise ValueError(f"Incomplete manifest: {n_old}, {len(cases) - n_old}")
    with patch.object(compounds, "lookup", return_value=None):
        failures = {name: bad for name, case in cases.items() if (bad := check(spec, case))}
        for name in spec["not_comparable"]:        # listed cases, no more and no less
            failures[name] = [e for e in failures.get(name, ["comparable"]) if e != "parity_other_rows"]
        failures = {name: bad for name, bad in failures.items() if bad}
        pairs = [n for n in cases if n.startswith("pair_") and n.endswith("_gap")]
        failures.update({f"{n}/pair": ["differs"] for n in pairs if not pair(spec, n.replace("_gap", "_full"), n)})
        payload = {}
        for name, case in cases.items():
            args, more, _ = inputs(spec, case)
            payload[name] = [[cv.model_dump(mode="json") for cv in args[1]], args[3], *args[5:], more]
    failures.update({f"refused/{k}": ["accepted"] for k in spec["refused_inputs"] if not refused(k)})
    return dict(input_sha256=hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(), n_cases=len(cases),
                n_pairs=len(pairs), n_refused=len(spec["refused_inputs"]), failures=failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    stamp = prespec.begin(SPEC, {"stage": "scoring"})
    spec = load()
    report = run(spec)
    report["meta"] = dict(spec=stamp, scoring=False, code_commit=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip())
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['n_cases']} cases, {report['n_pairs']} pairs, {report['n_refused']} refused inputs, failures: {report['failures']}")
    return int(len(report["failures"]) > spec["acceptance"]["allowed_failures"])


if __name__ == "__main__":
    raise SystemExit(main())
