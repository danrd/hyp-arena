"""Frozen invented checks of group relations, no scoring.

Run with python -m scripts.validation.group_topology_grid --out FILE.
"""
from __future__ import annotations

import argparse
import copy
from dataclasses import asdict, replace
import hashlib
from itertools import combinations, permutations
import json
from pathlib import Path
import subprocess

from hyparena import prespec
from hyparena.normalization.group_topology import Membership, Statement, topology
from hyparena.normalization.record_links import Row

SPEC = Path("specs/scoring/v62-combined-acceptance-2026-12-30-r3.yaml")


def alias(path):
    """Rows are named alias/occurrence/copy."""
    return path.split("/")[0]


def make(name, data, path):
    """One row and its declaration. Identifiers are synthetic and never looked up."""
    number, observation, studies, blocks = data
    ids = {f"study_{i}": f"NCT{s:08d}" for i, s in enumerate(studies)}
    row = Row(path, f"PMID:{97000000 + number}", ids, observation=observation, content=number)
    return row, [] if blocks is None else [Membership(path, frozenset(blocks), f"source of {name}")]


def manifest(step):
    """Cases of this revision and the relations of the first one, in one form."""
    first = prespec.load(step["first"])
    records = {name: [i, r[6], r[5] if isinstance(r[5], list) else [r[5]], r[7]]
               for i, (name, r) in enumerate(first["records"].items(), 100)}
    old = {name: case for family in first["families"].values() for name, case in family.get("cases", {}).items()}
    cases = {}
    for name, case in step["cases"].items():
        data = {n: step["rows"][n] for n in case["rows"]}
        cases[name] = dict(case, data=data, units=case.get("units", [[n] for n in case["rows"]]))
    for name, pairs in step["from_revision_1"].items():
        listed = old[name]["records"]
        data = {n: records[n] for n in listed}
        units = {}
        for n in data:
            units.setdefault(data[n][1], []).append(n)
        full = {}
        for pair, state in pairs.items():
            sides = [data[n][3] for n in pair.split("/")]
            kind = "missing" if not all(sides) else "shared" if set(sides[0]) & set(sides[1]) else "disjoint"
            full[pair] = [state, [f"membership_{kind}"]]
        cases["revision_1/" + name] = dict(rows=listed, data=data, units=list(units.values()), pairs=full)
    return cases


def inputs(case, copies=1):
    rows, memberships = [], []
    for i, name in enumerate(case["rows"]):
        for c in range(copies):
            row, marks = make(name, case["data"][name], f"{name}/{i}/{c}")
            rows.append(row)
            memberships += marks
    path = {alias(r.path): r.path for r in rows}
    statements = [Statement(path[a], path[b], state, f"statement {i}")
                  for i, (a, b, state) in enumerate(case.get("statements", []))]
    return rows, memberships, statements


def summary(result):
    """States without unit keys: partition, relations, conflicts and flags by alias."""
    units = {u.key: frozenset(map(alias, u.parents)) for u in result.index.units}
    if len(set(units.values())) != len(units):
        raise ValueError("Repeated rows in different units")
    return dict(units=set(units.values()),
                pairs={frozenset((units[r.a], units[r.b])): (r.state, tuple(x.kind for x in r.reasons), r.conflict)
                       for r in result.relations},
                flags={units[g.unit]: g.flags for g in result.groups if g.flags})


def expected(case):
    of = {n: frozenset(u) for u in case["units"] for n in u}
    return dict(units=set(of.values()),
                pairs={frozenset(of[n] for n in pair.split("/")): (state, tuple(reasons), pair in case.get("conflict", []))
                       for pair, (state, reasons) in case["pairs"].items()},
                flags={of[n]: tuple(flags) for n, flags in case.get("unit_flags", {}).items()})


def dump(result):
    return json.dumps(asdict(result), sort_keys=True)


def _renamed(rows, memberships, statements):
    def ids(row):
        return {k: v.replace("NCT0", "NCT7") for k, v in row.identifiers.items()}

    return ([replace(r, record_id=r.record_id.replace("PMID:97", "PMID:98"), identifiers=ids(r),
                     observation=r.observation and "z" + r.observation) for r in rows],
            [replace(m, blocks=frozenset("z" + b for b in m.blocks)) for m in memberships], statements)


def check(case, step, build=topology):
    errors, want = [], expected(case)
    args = inputs(case)
    before = copy.deepcopy(args)
    result = build(*args)
    text, (rows, memberships, statements) = dump(result), args
    if summary(result) != want:
        errors.append("expected")
    if dump(build(*args)) != text or args != before:
        errors.append("replay")
    swapped = [replace(s, a=s.b, b=s.a) for s in statements[::-1]]
    if any(dump(build(list(p), m, s)) != text for p in permutations(rows)
           for m, s in ((memberships, statements), (memberships[::-1], swapped))):
        errors.append("orders")
    for n in step["checks"]["copies"]:
        if summary(build(*inputs(case, n))) != want:
            errors.append(f"copies_{n}")
    if summary(build(*_renamed(*args))) != want:
        errors.append("renaming")
    more = summary(build([*rows, Row("extra", "PMID:99000001", content="extra")], memberships, statements))
    extra = frozenset(["extra"])
    if ({k: v for k, v in more["pairs"].items() if extra not in k} != want["pairs"]
            or any(v[0] != "unknown" for k, v in more["pairs"].items() if extra in k)
            or sum(extra in k for k in more["pairs"]) != len(want["units"])):
        errors.append("added_unknown")
    keys = [u.key for u in result.index.units]
    if ({frozenset((r.a, r.b)) for r in result.relations} != {frozenset(p) for p in combinations(keys, 2)}
            or len(result.relations) != len(keys) * (len(keys) - 1) // 2
            or sorted(p for u in result.index.units for p in u.parents) != sorted(r.path for r in rows)):
        errors.append("complete")
    marks = {(path, blocks, source) for g in result.groups for path, blocks, source in g.declared}
    said = {s for r in result.relations for x in r.reasons if x.kind.startswith("statement") for s in x.sources}
    said |= {source for g in result.groups for _, source in g.self_statements}
    if (marks != {(m.path, tuple(sorted(m.blocks)), m.source_ref) for m in memberships}
            or said != {s.source_ref for s in statements}):
        errors.append("sources")
    if any(result.confirmed_disjoint((r.a, r.b)) != (r.state == "disjoint") for r in result.relations):
        errors.append("confirmed_disjoint")
    return errors


def refused(kind, build=topology):
    a, b = Row("a", "PMID:97000001"), Row("b", "PMID:97000002")
    m, s = Membership("a", frozenset(["A"]), "table"), Statement("a", "b", "disjoint", "table")
    args = {"placeholder_label": ([m, replace(m, blocks=frozenset(["Unknown"]))], []),
            "empty_label": ([replace(m, blocks=frozenset([" "]))], []),
            "missing_source": ([replace(m, source_ref="")], []),
            "unknown_path": ([replace(m, path="c")], []),
            "unknown_state": ([], [replace(s, state="unknown")]),
            "statement_about_one_row": ([], [replace(s, b="a")])}[kind]
    try:
        build([a, b], *args)
    except (TypeError, ValueError):
        return True
    return False


def load():
    spec = prespec.load(SPEC)
    for old in spec["amends"]:
        if prespec.digest(Path(old["file"]).read_text()) != old["sha256"]:
            raise ValueError(f"{old['file']} changed after this revision")
    return dict(spec["topology"], first=spec["amends"][0]["file"])


def run(step, build=topology):
    cases, limits = manifest(step), step["acceptance"]
    if (len(cases) != limits["cases"] + limits["from_revision_1"]
            or len(step["refused_inputs"]) != limits["refused_inputs"]):
        raise ValueError("Incomplete manifest")
    failures = {name: bad for name, case in cases.items() if (bad := check(case, step, build))}
    failures.update({f"refused/{k}": ["accepted"] for k in step["refused_inputs"] if not refused(k, build)})
    return dict(input_sha256=hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest(),
                n_cases=len(cases), n_refused=len(step["refused_inputs"]), failures=failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    stamp = prespec.begin(SPEC, {"stage": "scoring"})
    step = load()
    report = run(step)
    report["meta"] = dict(spec=stamp, scoring=False, code_commit=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip())
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['n_cases']} cases, {report['n_refused']} refused inputs, failures: {report['failures']}")
    return int(len(report["failures"]) > step["acceptance"]["allowed_failures"])


if __name__ == "__main__":
    raise SystemExit(main())
