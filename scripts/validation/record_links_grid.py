"""Frozen invented checks of study links and repeats, no scoring.

Run with python -m scripts.validation.record_links_grid --out FILE.
"""
from __future__ import annotations

import argparse
import copy
from dataclasses import asdict, replace
import hashlib
from itertools import permutations
import json
from pathlib import Path
import subprocess

from hyparena import prespec
from hyparena.normalization import record_links

SPEC = Path("specs/scoring/v62-combined-acceptance-2026-12-30-r2.yaml")


def make(name, data, path=None):
    record_id, ref, observation, identifiers, content = data
    return record_links.Row(path or name, record_id, dict(identifiers), ref, observation, content)


def dump(result):
    return json.dumps(asdict(result), sort_keys=True)


def summary(result, name=lambda path: path):
    """Partition with links, flags and pairs, independent of unit keys and order."""
    def rows(unit):
        return frozenset(name(p) for p in unit.parents)

    units = {u.key: rows(u) for u in result.units}
    if len(set(units.values())) != len(units):
        raise ValueError("Repeated rows in different units")
    return dict(units={rows(u): (u.study_ids, u.flags) for u in result.units},
                pairs={frozenset((units[p.a], units[p.b])): (p.state, p.basis) for p in result.pairs})


def expected(case):
    units = [frozenset(u) for u in case["units"]]
    flags = case.get("flags", [[] for _ in units])
    return dict(units={u: (tuple(i), tuple(f)) for u, i, f in zip(units, case["ids"], flags, strict=True)},
                pairs={frozenset((units[a], units[b])): (state, tuple(basis))
                       for a, b, state, basis in case.get("pairs", [])})


def refused(kind, build):
    good = record_links.Row("a", "PMID:96000001")
    rows = {"repeated_path": [good, good],
            "placeholder_observation": [replace(good, observation=" Unknown ")],
            "placeholder_result_ref": [replace(good, result_ref="?")],
            "non_string_identifier": [replace(good, identifiers={"reports_trial": 1})],
            "empty_record_id": [replace(good, record_id=" ")]}[kind]
    try:
        build(rows)
    except (TypeError, ValueError):
        return True
    return False


def check(case, spec, build):
    """Problems of one case for `build`, the index function under test."""
    errors, want = [], expected(case)
    rows = [make(n, spec["rows"][n]) for n in case["rows"]]
    before = copy.deepcopy(rows)
    result = build(rows)
    text = dump(result)
    if summary(result) != want:
        errors.append("expected")
    if dump(build(rows)) != text or rows != before:
        errors.append("replay")
    if any(dump(build(list(order))) != text for order in permutations(rows)):
        errors.append("orders")
    for n in spec["checks"]["copies"]:
        many = [make(r, spec["rows"][r], f"{r}/{i}") for i in range(n) for r in case["rows"]]
        if summary(build(many), lambda p: p.split("/")[0]) != want:
            errors.append(f"copies_{n}")
    renamed = [replace(r, record_id=r.record_id.replace("960000", "970000"),
                       observation=r.observation and "renamed " + r.observation) for r in rows]
    if summary(build(renamed)) != want:
        errors.append("renaming")
    paths = [p for u in result.units for p in u.parents]
    if sorted(paths) != sorted(case["rows"]):
        errors.append("conservation")
    links = [x for u in result.units for x in u.links]
    if {(x.path, x.field, x.raw) for x in links} != {(r.path, f, v) for r in rows for f, v in r.identifiers.items()}:
        errors.append("raw")
    if sorted(x.item for x in links if not x.study_id) != sorted(case.get("unresolved", [])):
        errors.append("unresolved")
    return errors


def run(spec, build=record_links.index):
    step = spec["identity_step"]
    cases, limits = step["cases"], step["acceptance"]
    if len(cases) != limits["cases"] or len(step["refused_inputs"]) != limits["refused_inputs"]:
        raise ValueError("Incomplete manifest")
    failures = {name: bad for name, case in cases.items() if (bad := check(case, step, build))}
    failures.update({f"refused/{k}": ["accepted"] for k in step["refused_inputs"] if not refused(k, build)})
    payload = json.dumps([step["rows"], cases], sort_keys=True).encode()
    return dict(input_sha256=hashlib.sha256(payload).hexdigest(), n_cases=len(cases),
                n_refused=len(step["refused_inputs"]), failures=failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    stamp = prespec.begin(SPEC, {"stage": "scoring"})
    spec = prespec.load(SPEC)
    report = run(spec)
    report["meta"] = dict(spec=stamp, scoring=False, code_commit=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip())
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['n_cases']} cases, {report['n_refused']} refused inputs, failures: {report['failures']}")
    return int(len(report["failures"]) > spec["identity_step"]["acceptance"]["allowed_failures"])


if __name__ == "__main__":
    raise SystemExit(main())
