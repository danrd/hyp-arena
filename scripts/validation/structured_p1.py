"""Private, offline P1 scoring replay and separate synthetic API v2 checks."""
import argparse
from collections import Counter
from datetime import date
from dataclasses import replace
import hashlib
import json
from pathlib import Path

from hyparena import METHOD_V6_VERSION
from hyparena.normalization import structured as fields
from hyparena.normalization.statements import read
from hyparena.normalization.support import Source
from . import wording_invariance as v1
from .p1_inputs import verified

BASE = "6d2d2435c19c66824ef1f55f79a752162d2204d7aaf4b535218a50149ecdeb4c"
STANDARDS = "5afeba0d6cd9f3d0fe3aad7f79faa6f26bc90bd403f5b6851ea228021211784d"
FIELDS = {"quantity": "planned.total_n", "role": "masked_role"}


def locked(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("unexpected input")
    return json.loads(data)


def score(field, value):
    """Fixed two equal parallel arms. Feed only the typed value to v6."""
    if value is None:
        return None
    if field == "planned.total_n":
        if type(value) is not int or value <= 0 or value % 2:
            raise ValueError("cannot allocate equal arms")
        card = v1.experiment_card("size", "")
        card.decisive_experiment.n_per_contrast = None
        card.decisive_experiment.n_planned = value
    elif field == "masked_role":
        card = v1.experiment_card("blind", "")
        role = {"assessors": "outcomes assessor", "participants": "participant"}[value]
        # Internal checklist input slot only, no assertion of registry provenance.
        card.decisive_experiment.registry = {"masked": [role]}
    else:
        raise ValueError("unsupported experiment")
    result = v1.score_fixture(card, "")
    final = {k: result.pop(k) for k in ("gate", "adequacy", "feasibility")}
    return dict(S5=result, S6=final)


def project(field, raw):
    fact = read(field, raw)
    if not fact.verify(raw):
        raise ValueError("detached field")
    return dict(status=fact.status, rule=fact.rule, value=fact.value,
                scores=score(field, fact.value) if fact.status == "resolved" else None)


def replay(baseline):
    _, pairs, hashes = verified()
    if baseline["input_hashes"] != hashes or baseline["method_version"] != METHOD_V6_VERSION:
        raise ValueError("baseline changed")
    rows, summary = [], {}
    for i, (case, old) in enumerate(zip(pairs, baseline["rows"], strict=True)):
        if case["family"] not in FIELDS or case["skip"]:
            continue
        field = case["field"]
        raw = [case["left"], case["right"]]
        if raw != [r["S0"] for r in old["outputs"]] or field != FIELDS[case["family"]]:
            raise ValueError("misaligned baseline")
        outputs = [project(field, t) for t in raw]
        same = case["relation"] == "same"
        stats = summary.setdefault(case["family"] + "." + case["relation"], Counter())
        stats["n"] += 1
        passed = True
        for result, target in zip(outputs, case["expected"], strict=True):
            if result["scores"] is not None:
                check = result["scores"]["S5"]
                passed &= result["value"] == target
                passed &= (check["size"] == target // 2 if field == "planned.total_n" else
                           check["blind"] == {"assessors": "addressed", "participants": "unreported"}[target])
        comparable = all(r["scores"] is not None for r in outputs)
        if comparable:
            stats["both"] += 1
            for stage in ("S5", "S6"):
                a, b = old["outputs"]
                x, y = [r["scores"][stage] for r in outputs]
                stats["baseline_different_" + stage] += int(a[stage] != b[stage])
                stats["typed_different_" + stage] += int(x != y)
                if same:
                    passed &= x == y
                elif stage == "S5":
                    key = "size" if field == "planned.total_n" else "blind"
                    passed &= x[key] != y[key]
        else:
            stats["abstained"] += 1
            passed &= case["variant"] != "contrast"
        rows.append(dict(index=i, variant=case["variant"], lang=case["lang"], field=field,
                         outputs=outputs, comparison=("compared" if comparable else "abstained"),
                         constraints_met=passed))
    return dict(inputs=hashes, baseline=BASE, rows=rows, summary=summary)


def clinical(fixture, entry):
    name, family, text, value, overrides, expected = entry
    field = FIELDS[family]
    scope = fields.study_scope(fixture["study"])
    start = date(2026, 1, 1)
    primary = Source(field, text, scope, "paper", "1", "/plan", "paper", "source_field", start)
    posted = overrides.get("posted", "2026-02-01")
    if family == "quantity":
        design = dict(enrollmentInfo=dict(type=overrides.get("type", "ESTIMATED"), count=value))
    else:
        design = dict(designInfo=dict(maskingInfo=dict(masking=overrides.get("masking", "SINGLE"),
                                                       whoMasked=value)))
    data = dict(protocolSection=dict(
        identificationModule=dict(nctId=overrides.get("id", scope.study)),
        statusModule=dict(studyFirstPostDateStruct=dict(date=start.isoformat()),
                          lastUpdatePostDateStruct=dict(date=posted)), designModule=design))
    raw = json.dumps(data, sort_keys=True)
    other = Source(field, raw, replace(scope, arm=overrides.get("arm", scope.arm)), "registry", posted,
                   fields.PATHS[field], overrides.get("lineage", "registry"), "source_field",
                   date.fromisoformat(posted))
    resolution = fields.compare(primary, other, cutoff=date.fromisoformat(fixture["cutoff"]),
                                expected_sha256=fields.digest(raw))
    result = score(field, resolution["value"])
    passed = resolution["status"] == expected and (result is not None) == (expected in {"confirmed", "supported"})
    if result:
        check = result["S5"]
        passed &= (check["size"] == value // 2 if family == "quantity" else
                   check["blind"] == ("addressed" if value == ["OUTCOMES_ASSESSOR"] else "unreported"))
    return dict(name=name, expected=expected, resolution=resolution, scores=result, passed=passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    fixture = locked(args.cases, STANDARDS)
    trials = [clinical(fixture, entry) for entry in fixture["ctgov"]]
    report = replay(locked(args.baseline, BASE))
    failures = [r["name"] for r in trials if not r["passed"]]
    failures.extend(r["index"] for r in report["rows"] if not r["constraints_met"])
    with args.out.open("x") as f:
        json.dump(dict(method=METHOD_V6_VERSION, p1=report, synthetic=trials, cases=STANDARDS,
                       constraints_met=not failures, release_eligible=False), f, sort_keys=True, indent=1)
        f.write("\n")
    print(report["summary"], failures)
    raise SystemExit(int(bool(failures)))
