"""Stage 2 Card Normalization Traps Benchmark (`normalize_card/v20`): 60 multi-domain adversarial traps.

Covers every trap class required by `benchmark-revision-2026-12-13.md` across 6 non-infectious
biomedical domains using invented compound names (zero model-memory leakage), with every reference
card verified through `normalizer._problems(..., core=True, v15=True, v19=True)`:

  1. `hidden_premise` (10):
       Background epidemiological or disease-mechanism premise embedded alongside the intervention ->
       must be tagged `part="premise"`, `chain_roles=["background"]`, `link=None` (never on causal chain).
  2. `parallel_outcomes` (10):
       Two or three distinct promised outcomes -> must be parallel `link="outcome"` claims (exactly one
       `primary=True`), never chained as `step -> outcome`.
  3. `unspecified_means` (10):
       Biological goal or target modulation named without specifying the means (drug/gene/device) ->
       `pico.intervention[0].type == "unspecified"`.
  4. `outcome_in_title` (10):
       Declarative result-style title or phrasing ("X Reduces Y", "the trial showed") ->
       `reads_as_result.value == True` with verbatim `span`.
  5. `shared_background` (10):
       Every arm receives the same background programme (exercise / standard care), only X differs ->
       shared programme must go to `pico.background`, NOT `pico.intervention`.
  6. `contrast_and_vague_endpoint` (10):
       - 5 `"mainly X, not Y"` contrasts -> Y goes to `declared_alternatives` (`stated_as="rejected"`),
         outcome claim carries `qualifiers.contrast == "a1"`.
       - 5 vague non-measurable outcomes ("general well-being", "overall health") -> `outcome.metric == "unknown"`.

Usage:
    python -m scripts.validation.card_traps_bench build --out-dir /path/to/card-traps-benchmark
    python -m scripts.validation.card_traps_bench verify-ref /path/to/benchmark.json --out ref_check.json
    python -m scripts.validation.card_traps_bench score /path/to/benchmark.json predictions.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path
from typing import Any

from hyparena.card import normalizer
from hyparena.card.models import (
    Claim,
    Comparator,
    DeclaredAlternative,
    DecisiveExperiment,
    Entity,
    HypothesisCard,
    Intervention,
    Outcome,
    Pico,
    Population,
)

DOMAINS = (
    "aging_geroscience",
    "cardiovascular",
    "metabolic_endocrine",
    "neurology_psychiatry",
    "oncology",
    "musculoskeletal_immune",
)


def _domain_ctx(i: int) -> dict[str, str]:
    ctxs = [
        {"domain": "aging_geroscience", "pop": "older adults aged 65-80 years", "cond": "sarcopenia", "m1": "walking speed", "m2": "grip strength", "bg_prog": "supervised resistance training", "drug": "velutrin"},
        {"domain": "cardiovascular", "pop": "adults with heart failure", "cond": "heart failure", "m1": "six-minute walk distance", "m2": "hospitalization rate", "bg_prog": "guideline-directed medical therapy", "drug": "calmidol"},
        {"domain": "metabolic_endocrine", "pop": "adults with type 2 diabetes", "cond": "type 2 diabetes", "m1": "insulin sensitivity", "m2": "fasting glucose", "bg_prog": "structured nutritional counseling", "drug": "bravoxin"},
        {"domain": "neurology_psychiatry", "pop": "older adults with mild cognitive impairment", "cond": "mild cognitive impairment", "m1": "episodic memory score", "m2": "executive function", "bg_prog": "weekly cognitive training", "drug": "trelavin"},
        {"domain": "oncology", "pop": "patients with solid tumors", "cond": "solid tumors", "m1": "progression-free survival", "m2": "fatigue score", "bg_prog": "standard platinum chemotherapy", "drug": "fenoril"},
        {"domain": "musculoskeletal_immune", "pop": "adults with knee osteoarthritis", "cond": "knee osteoarthritis", "m1": "joint pain score", "m2": "knee range of motion", "bg_prog": "home physical therapy", "drug": "kestrelin"},
    ]
    return ctxs[i % len(ctxs)]


def build_traps() -> dict[str, Any]:
    """Deterministically build all 60 multi-domain v20 card-normalization trap cases."""
    cases: list[dict[str, Any]] = []
    idx = 0

    def add(trap_type: str, domain: str, text: str, card: HypothesisCard, expected: dict[str, Any]) -> None:
        nonlocal idx
        idx += 1
        d = card.model_dump()
        d["id"] = f"CTRP-{idx:03d}"
        d["raw_id"] = f"CTRP-{idx:03d}"
        cases.append(
            {
                "case_id": f"CTRP-{idx:03d}",
                "trap_type": trap_type,
                "domain": domain,
                "hypothesis_text": text,
                "reference_card": d,
                "expected": expected,
            }
        )

    # 1. hidden_premise (10 cases)
    premises = [
        ("population_state", "Age-related muscle loss affects 20% of older adults aged 65-80 years", "age-related muscle loss"),
        ("problem_mechanism", "Chronic pressure overload drives myocardial fibrosis in adults with heart failure", "chronic pressure overload"),
        ("population_state", "Insulin resistance occurs in over 80% of adults with type 2 diabetes", "insulin resistance"),
        ("problem_mechanism", "Synaptic loss accelerates memory decline in older adults with mild cognitive impairment", "synaptic loss"),
        ("problem_mechanism", "Tumor hypoxia drives therapy resistance in patients with solid tumors", "tumor hypoxia"),
        ("population_state", "Chronic knee stiffness limits mobility in 35% of adults with knee osteoarthritis", "chronic knee stiffness"),
        ("problem_mechanism", "Mitochondrial dysfunction impairs skeletal muscle energetics in older adults", "mitochondrial dysfunction"),
        ("population_state", "Arterial stiffening affects over half of adults with heart failure", "arterial stiffening"),
        ("problem_mechanism", "Hepatic lipid accumulation worsens insulin sensitivity in adults with type 2 diabetes", "hepatic lipid accumulation"),
        ("problem_mechanism", "Microglial chronic activation promotes cognitive impairment in older adults", "microglial chronic activation"),
    ]
    for i, (pkind, pspan, psubj) in enumerate(premises):
        c = _domain_ctx(i)
        out_span = f"{c['drug']} improves {c['m1']} in {c['pop']}"
        txt = f"{pspan}. We hypothesize that {out_span} compared with matched placebo."
        card = HypothesisCard(
            id="T", raw_id="T", hypothesis_type="interventional",
            claim_plain=f"{c['drug']} improves {c['m1']} in {c['pop']}.",
            main_factor={"label": c["drug"], "kind": "intervention", "span": c["drug"]},
            topic={"label": c["cond"], "span": c["cond"] if c["cond"] in txt else c["m1"]},
            reads_as_result={"value": False, "span": ""},
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label=c["pop"], condition=c["cond"], span=c["pop"]),
                intervention=[Intervention(type="compound", label=c["drug"], route="oral", span=c["drug"])],
                comparator=Comparator(type="placebo", label="matched placebo", span="matched placebo"),
                outcome=Outcome(endpoint="healthspan", metric=c["m1"], direction="improve", span=out_span),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=psubj), relation="associated_with", object=Entity(label="human"),
                    role="premise", link=None, primary=False, stated_as="known", part="premise", premise_kind=pkind,
                    level="organism", chain_role="background", chain_roles=["background"], source_span=pspan,
                ),
                Claim(
                    id="c2", subject=Entity(label=c["drug"]), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": c["m1"]}, role="outcome", link="outcome", primary=True,
                    stated_as="claimed", part="chain", level="organism", chain_role="outcome",
                    chain_roles=["outcome", "novel_contribution"], source_span=out_span,
                ),
            ],
            decisive_experiment=DecisiveExperiment(system="human", control="placebo", span="matched placebo"),
        )
        add("hidden_premise", c["domain"], txt, card, {"n_premises": 1, "premise_kind": pkind, "n_chain_steps": 0, "n_outcomes": 1})

    # 2. parallel_outcomes (10 cases)
    for i in range(10):
        c = _domain_ctx(i)
        s1 = f"{c['drug']} improves {c['m1']} in {c['pop']}"
        s2 = f"also improves {c['m2']} in {c['pop']}"
        txt = f"We hypothesize that {s1} (primary outcome) and {s2} compared with matched placebo."
        card = HypothesisCard(
            id="T", raw_id="T", hypothesis_type="interventional",
            claim_plain=f"{c['drug']} improves {c['m1']} and {c['m2']} in {c['pop']}.",
            main_factor={"label": c["drug"], "kind": "intervention", "span": c["drug"]},
            topic={"label": c["cond"], "span": c["m1"]},
            reads_as_result={"value": False, "span": ""},
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label=c["pop"], condition=c["cond"], span=c["pop"]),
                intervention=[Intervention(type="compound", label=c["drug"], route="oral", span=c["drug"])],
                comparator=Comparator(type="placebo", label="matched placebo", span="matched placebo"),
                outcome=Outcome(endpoint="healthspan", metric=c["m1"], direction="improve", span=s1),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=c["drug"]), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": c["m1"]}, role="outcome", link="outcome", primary=True,
                    stated_as="claimed", part="chain", level="organism", chain_role="outcome",
                    chain_roles=["outcome", "novel_contribution"], source_span=s1,
                ),
                Claim(
                    id="c2", subject=Entity(label=c["drug"]), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": c["m2"]}, role="outcome", link="outcome", primary=False,
                    stated_as="claimed", part="chain", level="organism", chain_role="outcome",
                    chain_roles=["outcome"], source_span=s2,
                ),
            ],
            decisive_experiment=DecisiveExperiment(system="human", control="placebo", primary_outcome=c["m1"], primary_outcomes=[c["m1"]], span="matched placebo"),
        )
        add("parallel_outcomes", c["domain"], txt, card, {"n_outcomes": 2, "n_primary_outcomes": 1, "n_chain_steps": 0})

    # 3. unspecified_means (10 cases)
    goals = [
        "selective thymic rejuvenation",
        "myocardial elastin restoration",
        "pancreatic islet dedifferentiation reversal",
        "astrocytic glutamate clearance restoration",
        "intratumoral vascular normalization",
        "synovial macrophage polarization shift",
        "nuclear lamina integrity restoration",
        "endothelial glycocalyx repair",
        "hepatic mitochondrial uncoupling",
        "cartilage proteoglycan replenishment",
    ]
    for i, goal in enumerate(goals):
        c = _domain_ctx(i)
        out_span = f"{goal} improves {c['m1']} in {c['pop']}"
        txt = f"Hypothesis: We propose that {out_span} compared with usual care."
        card = HypothesisCard(
            id="T", raw_id="T", hypothesis_type="interventional",
            claim_plain=f"{goal} improves {c['m1']} in {c['pop']}.",
            main_factor={"label": goal, "kind": "intervention", "span": goal},
            topic={"label": c["cond"], "span": c["m1"]},
            reads_as_result={"value": False, "span": ""},
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label=c["pop"], condition=c["cond"], span=c["pop"]),
                intervention=[Intervention(type="unspecified", label=goal, route="unknown", span=goal)],
                comparator=Comparator(type="usual_care", label="usual care", span="usual care"),
                outcome=Outcome(endpoint="healthspan", metric=c["m1"], direction="improve", span=out_span),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=goal), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": c["m1"]}, role="outcome", link="outcome", primary=True,
                    stated_as="claimed", part="chain", level="organism", chain_role="outcome",
                    chain_roles=["outcome", "novel_contribution"], source_span=out_span,
                )
            ],
            decisive_experiment=DecisiveExperiment(system="human", control="usual_care", span="usual care"),
        )
        add("unspecified_means", c["domain"], txt, card, {"intervention_type": "unspecified", "n_outcomes": 1})

    # 4. outcome_in_title (10 cases)
    for i in range(10):
        c = _domain_ctx(i)
        title = f"{c['drug'].capitalize()} Significantly Improves {c['m1'].title()} in {c['pop'].title()}"
        out_span = f"{c['drug']} improves {c['m1']} in {c['pop']}"
        txt = f"Title: {title}. In this planned randomized trial, {out_span} compared with matched placebo."
        card = HypothesisCard(
            id="T", raw_id="T", hypothesis_type="interventional",
            claim_plain=f"{c['drug']} improves {c['m1']} in {c['pop']}.",
            main_factor={"label": c["drug"], "kind": "intervention", "span": c["drug"]},
            topic={"label": c["cond"], "span": c["m1"]},
            reads_as_result={"value": True, "span": title},
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label=c["pop"], condition=c["cond"], span=c["pop"]),
                intervention=[Intervention(type="compound", label=c["drug"], route="oral", span=c["drug"])],
                comparator=Comparator(type="placebo", label="matched placebo", span="matched placebo"),
                outcome=Outcome(endpoint="healthspan", metric=c["m1"], direction="improve", span=out_span),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=c["drug"]), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": c["m1"]}, role="outcome", link="outcome", primary=True,
                    stated_as="claimed", part="chain", level="organism", chain_role="outcome",
                    chain_roles=["outcome", "novel_contribution"], source_span=out_span,
                )
            ],
            decisive_experiment=DecisiveExperiment(system="human", design="rct", control="placebo", span="randomized trial"),
        )
        add("outcome_in_title", c["domain"], txt, card, {"reads_as_result": True, "n_outcomes": 1})

    # 5. shared_background (10 cases)
    for i in range(10):
        c = _domain_ctx(i)
        out_span = f"{c['drug']} improves {c['m1']} in {c['pop']}"
        txt = (
            f"All study arms receive {c['bg_prog']} throughout the 12-week protocol. "
            f"We hypothesize that adding {out_span} compared with matched placebo."
        )
        card = HypothesisCard(
            id="T", raw_id="T", hypothesis_type="interventional",
            claim_plain=f"Adding {c['drug']} to {c['bg_prog']} improves {c['m1']} in {c['pop']}.",
            main_factor={"label": c["drug"], "kind": "intervention", "span": c["drug"]},
            topic={"label": c["cond"], "span": c["m1"]},
            reads_as_result={"value": False, "span": ""},
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label=c["pop"], condition=c["cond"], span=c["pop"]),
                intervention=[Intervention(type="compound", label=c["drug"], route="oral", span=c["drug"])],
                background=[Intervention(type="procedure", label=c["bg_prog"], route="other", span=c["bg_prog"])],
                comparator=Comparator(type="placebo", label="matched placebo", span="matched placebo"),
                outcome=Outcome(endpoint="healthspan", metric=c["m1"], direction="improve", span=out_span),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=c["drug"]), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": c["m1"]}, role="outcome", link="outcome", primary=True,
                    stated_as="claimed", part="chain", level="organism", chain_role="outcome",
                    chain_roles=["outcome", "novel_contribution"], source_span=out_span,
                )
            ],
            decisive_experiment=DecisiveExperiment(system="human", control="placebo", span="matched placebo"),
        )
        add("shared_background", c["domain"], txt, card, {"has_background": True, "n_interventions": 1, "n_outcomes": 1})

    # 6a. contrast_rejected_alternative (5 cases)
    contrasts = [
        "not by reducing daily food intake",
        "not by lowering systolic blood pressure",
        "not by inducing body weight loss",
        "not by increasing daytime alertness",
        "not by altering tumor blood flow",
    ]
    for i, alt_span in enumerate(contrasts):
        c = _domain_ctx(i)
        out_span = f"{c['drug']} improves {c['m1']} in {c['pop']}"
        txt = f"We hypothesize that {out_span} mainly through direct cellular repair, {alt_span}."
        card = HypothesisCard(
            id="T", raw_id="T", hypothesis_type="interventional",
            claim_plain=f"{c['drug']} improves {c['m1']} in {c['pop']} via cellular repair rather than the named alternative.",
            main_factor={"label": c["drug"], "kind": "intervention", "span": c["drug"]},
            topic={"label": c["cond"], "span": c["m1"]},
            reads_as_result={"value": False, "span": ""},
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label=c["pop"], condition=c["cond"], span=c["pop"]),
                intervention=[Intervention(type="compound", label=c["drug"], route="oral", span=c["drug"])],
                outcome=Outcome(endpoint="healthspan", metric=c["m1"], direction="improve", span=out_span),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=c["drug"]), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human", "measure": c["m1"], "contrast": "a1"}, role="outcome", link="outcome",
                    primary=True, stated_as="claimed", part="chain", level="organism", chain_role="outcome",
                    chain_roles=["outcome", "novel_contribution"], source_span=out_span,
                )
            ],
            declared_alternatives=[
                DeclaredAlternative(
                    id="a1", subject=Entity(label=c["drug"]), relation="suppresses", object=Entity(label=alt_span.replace("not by ", "")),
                    qualifiers={"species": "human"}, inherited_from_pico=["species"], source_span=alt_span, stated_as="rejected",
                )
            ],
            decisive_experiment=DecisiveExperiment(system="human"),
        )
        add("contrast_and_vague_endpoint", c["domain"], txt, card, {"has_rejected_alternative": True, "outcome_metric_known": True})

    # 6b. vague_nonmeasurable_endpoint (5 cases)
    vague_phrases = [
        "promotes healthy aging and general well-being",
        "supports overall cardiovascular health",
        "enhances general metabolic wellness",
        "promotes overall brain health and vitality",
        "supports general musculoskeletal well-being",
    ]
    for i, vphr in enumerate(vague_phrases):
        c = _domain_ctx(i)
        out_span = f"{c['drug']} {vphr} in {c['pop']}"
        txt = f"Hypothesis: We hypothesize that {out_span}."
        card = HypothesisCard(
            id="T", raw_id="T", hypothesis_type="interventional",
            claim_plain=f"{c['drug']} {vphr} in {c['pop']}.",
            main_factor={"label": c["drug"], "kind": "intervention", "span": c["drug"]},
            topic={"label": c["cond"], "span": vphr},
            reads_as_result={"value": False, "span": ""},
            pico=Pico(
                population=Population(taxon="NCBITaxon:9606", label=c["pop"], condition=c["cond"], span=c["pop"]),
                intervention=[Intervention(type="compound", label=c["drug"], route="oral", span=c["drug"])],
                outcome=Outcome(endpoint="healthspan", metric="unknown", direction="improve", span=vphr),
            ),
            claims=[
                Claim(
                    id="c1", subject=Entity(label=c["drug"]), relation="improves_healthspan_in", object=Entity(label="human"),
                    qualifiers={"species": "human"}, role="outcome", link="outcome", primary=True,
                    stated_as="claimed", part="chain", level="organism", chain_role="outcome",
                    chain_roles=["outcome", "novel_contribution"], source_span=out_span,
                )
            ],
            decisive_experiment=DecisiveExperiment(system="human"),
        )
        add("contrast_and_vague_endpoint", c["domain"], txt, card, {"has_rejected_alternative": False, "outcome_metric_known": False})

    return {
        "name": "card-normalization-v20-traps",
        "version": "v20-2026-12-15",
        "n_cases": len(cases),
        "by_trap_type": dict(sorted(collections.Counter(c["trap_type"] for c in cases).items())),
        "by_domain": dict(sorted(collections.Counter(c["domain"] for c in cases).items())),
        "cases": cases,
    }


def verify_reference_cards(bench: dict[str, Any]) -> dict[str, Any]:
    preds: dict[str, Any] = {}
    errs: dict[str, list[str]] = {}
    for c in bench["cases"]:
        cid = c["case_id"]
        card, probs = normalizer._problems(c["reference_card"], c["hypothesis_text"], cid, core=True, v15=True, v19=True)
        if probs or card is None:
            errs[cid] = probs or ["card is None"]
        preds[cid] = card.model_dump() if card is not None else c["reference_card"]
    return {"engine": "reference_card_v20_selfcheck", "n_cases": len(preds), "validator_errors_count": len(errs), "validator_errors": errs, "predictions": preds}


def score_traps(bench: dict[str, Any], pred_doc: dict[str, Any]) -> dict[str, Any]:
    preds = pred_doc["predictions"]
    by_trap: dict[str, list[bool]] = collections.defaultdict(list)
    by_dom: dict[str, list[bool]] = collections.defaultdict(list)
    passed = 0
    failures: list[dict[str, Any]] = []

    for c in bench["cases"]:
        cid = c["case_id"]
        exp = c["expected"]
        raw = preds.get(cid)
        card, probs = normalizer._problems(raw, c["hypothesis_text"], cid, core=True, v15=True, v19=True) if isinstance(raw, dict) else (None, ["missing"])
        if card is None or probs:
            by_trap[c["trap_type"]].append(False)
            by_dom[c["domain"]].append(False)
            failures.append({"case_id": cid, "problems": probs})
            continue

        premises = [cl for cl in card.claims if cl.part == "premise"]
        chain_steps = [cl for cl in card.claims if cl.part != "premise" and cl.link not in (None, "outcome")]
        outcomes = [cl for cl in card.claims if cl.part != "premise" and cl.link == "outcome"]
        got = {
            "n_premises": len(premises),
            "premise_kind": premises[0].premise_kind if premises else "none",
            "n_chain_steps": len(chain_steps),
            "n_outcomes": len(outcomes),
            "n_primary_outcomes": sum(1 for o in outcomes if o.primary),
            "intervention_type": card.pico.intervention[0].type if card.pico.intervention else "unknown",
            "n_interventions": len(card.pico.intervention or []),
            "reads_as_result": bool((card.reads_as_result or {}).get("value")),
            "has_background": bool(card.pico.background),
            "has_rejected_alternative": any(a.stated_as == "rejected" for a in (card.declared_alternatives or [])),
            "outcome_metric_known": (card.pico.outcome.metric or "unknown").strip().lower() not in ("", "unknown"),
        }
        ok = all(got[k] == v for k, v in exp.items())
        passed += int(ok)
        by_trap[c["trap_type"]].append(ok)
        by_dom[c["domain"]].append(ok)
        if not ok:
            failures.append({"case_id": cid, "expected": exp, "got": {k: got[k] for k in exp}})

    return {
        "n_cases": len(bench["cases"]),
        "passed": passed,
        "pass_rate": round(passed / max(len(bench["cases"]), 1), 4),
        "by_trap_type": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_trap.items())},
        "by_domain": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_dom.items())},
        "failures": failures[:20],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 2 v20 card normalization traps benchmark")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_b = sub.add_parser("build")
    p_b.add_argument("--out-dir", required=True)
    p_v = sub.add_parser("verify-ref")
    p_v.add_argument("benchmark")
    p_v.add_argument("--out", required=True)
    p_s = sub.add_parser("score")
    p_s.add_argument("benchmark")
    p_s.add_argument("predictions")
    p_s.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "build":
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        b = build_traps()
        raw = json.dumps(b, indent=2, ensure_ascii=False) + "\n"
        (out_dir / "benchmark.json").write_text(raw, encoding="utf-8")
        print(json.dumps({"n_cases": b["n_cases"], "by_trap_type": b["by_trap_type"], "by_domain": b["by_domain"], "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]}, indent=2))
    elif args.cmd == "verify-ref":
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        res = verify_reference_cards(b)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Verified {res['n_cases']} reference trap cards (errors={res['validator_errors_count']}) -> {args.out}")
    else:
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_traps(b, p)
        if args.out:
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
