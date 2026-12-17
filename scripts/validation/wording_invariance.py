"""Offline v5 development probes. See docs/validation/wording-invariance.md."""
import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

from hyparena.card.models import Claim, DecisiveExperiment, HypothesisCard
from hyparena.card.normalizer import age_class
from hyparena.novelty.bibliometric import build_pubmed_term
from hyparena.novelty.novelty_v52 import normalize_precedent_source_id
from hyparena.reading.effect_class import effect_class
from hyparena.scoring import rules_v5

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "specs/whole-system/wording-invariance-2026-12-17.yaml"


def edits(marked):
    """Emit the clean anchor first. Only the marked word is editable."""
    prefix, word, suffix = re.fullmatch(r"([^\[\]]*)\[([^\[\]]+)\]([^\[\]]*)", marked).groups()
    if not word.isalpha() or len(word) < 5:
        raise ValueError(word)
    yield "clean", prefix + word + suffix
    seen = set()
    for i in range(len(word)):
        short = word[:i] + word[i+1:]
        if short not in seen:
            yield "delete", prefix + short + suffix
            seen.add(short)
        if i and word[i] != word[i-1]:
            swapped = word[:i-1] + word[i] + word[i-1] + word[i+1:]
            yield "swap", prefix + swapped + suffix


def evaluate(adapter, text, *, scoped_background=False):
    """One fresh fixture per call. No model extraction, search or scoring mocks."""
    if scoped_background and adapter != "background":
        raise ValueError("background fixture required")
    if adapter == "age":
        return {"target": age_class(text, "NCBITaxon:10090")}
    if adapter == "registry":
        normalized, kind = normalize_precedent_source_id(text)
        return {"target": normalized if kind == "registry" else None}
    if adapter == "query":
        return {"target": build_pubmed_term(text)}
    if adapter == "effect":
        return {"target": effect_class(text, "unclear")}

    card = experiment_card(adapter, text)
    experiment_text = card.decisive_experiment.span
    if adapter == "background" and not scoped_background:
        experiment_text = text + " " + experiment_text
    result = score_fixture(card, experiment_text)
    key = {"background": "pairing", "fixed_blind": "blind", "pilot": "safety"}.get(adapter, adapter)
    return dict(result, target=result[key])


def score_fixture(card, experiment_text):
    ready = "confirmed_in_context"
    r = rules_v5.evaluate(
        card, [], {}, implementation=dict(
            min_readiness_score=1.0, overall_evidence_status=ready,
            component_checks=[dict(component="delivery_or_intervention", evidence_status=ready, notes="")]),
        experiment_text=experiment_text)
    p = r.precision_diagnostic
    return dict(pairing=p["design_pairing"], size=p["n_per_contrast_unit"], mde=p["d_min_80power"],
                  measure=(p["mcid_match"] or {}).get("measure"), power=p["null_inference_supported"],
                  pseudo=p["pseudoreplication_risk"], blind=r.checklist["domains"]["blinding"],
                  safety=r.operational_feasibility["readiness_score"], gate=r.gate,
                  adequacy=r.adequacy, feasibility=r.feasibility)


def experiment_card(adapter, text):
    """Build the same controlled experiment for legacy and scoped projections."""
    label, kind = {
        "safety": ("stimulation", "device"),
        "gate": ("irreversible procedure", "procedure"),
        "pilot": ("cycling ergometer", "device"),
    }.get(adapter, ("walking programme", "exercise"))
    field = {"size": "n_per_contrast", "measure": "primary_outcome"}.get(adapter, "span")
    exp = dict(system="human", design="rct", control="active", n_planned=100,
               endpoint="function", arms=["A", "B"], primary_outcome="walking speed",
               tested_scope="direct", duration_class="weeks", span="")
    if adapter == "background":
        exp["span"] = "A parallel trial of walking training."
    else:
        exp[field] = text
    if adapter == "power":
        exp["primary_outcome"] = "daily step count"
    if adapter in {"blind", "fixed_blind"}:
        exp["blinding"] = "open_label" if adapter == "fixed_blind" else "unknown"
    if adapter == "pseudo":
        exp["experimental_unit"] = "participant"
    if adapter in {"safety", "gate"}:
        exp["safety_flags"] = ["on_target_pleiotropy" if adapter == "safety" else "irreversible_no_ltfu"]
    claim = Claim(id="out", subject=label, relation="changes_biomarker", object=exp["primary_outcome"],
                  role="outcome", link="outcome", primary=True, qualifiers={"species": "human"})
    card = HypothesisCard(id="test", hypothesis_type="interventional",
                          claim_plain="The intervention improves function in older adults.",
                          pico=dict(intervention=[dict(label=label, type=kind)]),
                          claims=[claim], decisive_experiment=DecisiveExperiment(**exp))
    return card


def compare(group, case, language, adapter, a, b, targets):
    x, y = a["output"], b["output"]
    observed = [x["target"], y["target"]]
    changed = observed[0] != observed[1]
    if group == "query":
        passed = all(observed) and changed
    else:
        passed = observed == targets and changed == (group in {"contrast", "identifier"})
    return dict(group=group, case=case, language=language, adapter=adapter,
                left=a, right=b, expected=targets, changed=changed, passed=passed,
                delta=sorted(k for k in x if x[k] != y[k] and k != "target"))


def run(spec):
    rows = []
    anchors = {}
    languages = spec["languages"]
    for case, adapter, expected, *sentences in spec["cases"]:
        for lang, marked in zip(languages, sentences, strict=True):
            for group, text in edits(marked):
                value = dict(input=text, output=evaluate(adapter, text))
                if group == "clean":
                    if (case, lang) in anchors:
                        raise ValueError(case)
                    anchors[case, lang] = adapter, expected, value
                    if lang != "en":
                        rows.append(compare("translate", case, lang, adapter, anchors[case, "en"][2],
                                            value, [expected]*2))
                rows.append(compare(group, case, lang, adapter, anchors[case, lang][2],
                                    value, [expected]*2))
    for one, two in spec["contrasts"]:
        for lang in languages:
            adapter, x, a = anchors[one, lang]
            other, y, b = anchors[two, lang]
            if adapter != other or x == y:
                raise ValueError((one, two))
            rows.append(compare("contrast", one + "/" + two, lang, adapter, a, b, [x, y]))
    for i, (group, adapter, x, y, a, b) in enumerate(spec["extra"]):
        rows.append(compare(group, f"{adapter}-{i}", "shared", adapter,
                            dict(input=x, output=evaluate(adapter, x)),
                            dict(input=y, output=evaluate(adapter, y)), [a, b]))
    for i, (x, y) in enumerate(spec["queries"]):
        rows.append(compare("query", f"query-{i}", "shared", "query",
                            dict(input=x, output=evaluate("query", x)),
                            dict(input=y, output=evaluate("query", y)), "distinct nonempty"))
    return rows


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        for name in (row["group"], row["group"] + "/" + row["language"]):
            groups[name].append(row)
    result = {}
    for key, items in groups.items():
        result[key] = dict(n=len(items), passed=sum(r["passed"] for r in items),
                           changed=sum(r["changed"] for r in items),
                           cases=len({r["case"] for r in items}),
                           cases_changed=sorted({r["case"] for r in items if r["changed"]}),
                           decision_changes=sum(bool({"gate", "adequacy", "feasibility"}.intersection(r["delta"]))
                                                for r in items))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trace", type=Path, help="Record production line visits, not branch coverage")
    parser.add_argument("--strict", action="store_true", help="Exit 1 on a failed check")
    args = parser.parse_args(argv)
    raw = SPEC.read_bytes()
    spec = yaml.safe_load(raw)
    visited = defaultdict(set)
    prefix = str(ROOT / "hyparena") + "/"

    def record(frame, event, arg):
        path = frame.f_code.co_filename
        if not path.startswith(prefix):
            return None
        if event == "line":
            visited[path[len(str(ROOT))+1:]].add(frame.f_lineno)
        return record

    previous = sys.gettrace()
    if args.trace:
        sys.settrace(record)
    try:
        rows = run(spec)
    finally:
        if args.trace:
            sys.settrace(previous)
    if args.trace:
        args.trace.write_text(json.dumps({k: sorted(v) for k, v in visited.items()}, sort_keys=True) + "\n")
    passed = bool(rows) and all(row["passed"] for row in rows)
    report = dict(id=spec["id"], spec_sha256=hashlib.sha256(raw).hexdigest(),
                  runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  passed=passed, summary=summarize(rows), rows=rows)
    args.out.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print("PASS" if passed else "FAIL", report["id"])
    return int(args.strict and not passed)


if __name__ == "__main__":
    sys.exit(main())
