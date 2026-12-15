"""Synthetic card-normalization grid for Stage 2 (`normalize_card/v20`): answers known by construction.

Builds 160 synthetic hypothesis texts about invented compounds ("velutrin", "bravoxin", "calmidol",
"trelavin") with ground-truth `v20` `HypothesisCard` objects verified against `normalizer._problems`
(`core=True, v15=True, v19=True`):

  1. Sub-grid A — PICO Completeness x Outcome-in-Title (64 cases):
       system                mouse | human
       has_population        true | false  (when false -> population must stay "unknown")
       has_intervention_means true (compound) | false (goal-only -> type="unspecified")
       has_comparator        true (placebo/vehicle) | false ("unknown")
       has_measurable_outcome true (lifespan / walking speed) | false ("general well-being" -> metric="unknown")
       outcome_in_title      false (hypothesis framing) | true (declarative result title -> reads_as_result=true)

  2. Sub-grid B — Mechanism Chain Length (1..4) x Premise Kind x Structure Variant (96 cases):
       chain_links           1 (outcome only) | 2 (1 step + outcome) | 3 (2 steps + outcome) | 4 (3 steps + outcome)
       premise_kind          none | population_state | problem_mechanism
       structure_variant     single_outcome | parallel_outcomes | contrast_alternative | shared_background
       system                mouse | human

Usage:
    python -m scripts.validation.card_grid build --out grid.json
    python -m scripts.validation.card_grid verify-ref grid.json --out ref_check.json
    python -m scripts.validation.card_grid score grid.json predictions.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import itertools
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

DRUGS = {"mouse": "velutrin", "human": "bravoxin"}
UNSPEC_GOALS = {"mouse": "nuclear lamina restoration", "human": "vascular elastin restoration"}


def _build_pico_case(
    idx: int,
    *,
    system: str,
    has_pop: bool,
    has_means: bool,
    has_comp: bool,
    has_meas: bool,
    outcome_in_title: bool,
) -> dict[str, Any]:
    cid = f"CRDG-{idx:03d}"
    drug = DRUGS[system]
    iv_label = drug if has_means else UNSPEC_GOALS[system]
    iv_type = "compound" if has_means else "unspecified"
    iv_route = ("diet" if system == "mouse" else "oral") if has_means else "unknown"
    iv_regimen = ("50 ppm in chow" if system == "mouse" else "100 mg daily") if has_means else "unknown"

    if system == "mouse":
        pop_phrase = "aged mice (18 months old)"
        pop_label, pop_taxon, pop_age, pop_cond = "mouse", "NCBITaxon:10090", "18 months old", "unknown"
        meas_metric, meas_ep, meas_rel, meas_verb = "median lifespan", "lifespan", "extends_lifespan_in", "extends median lifespan"
        comp_phrase, comp_type, comp_label = "vehicle-matched control diet", "placebo", "vehicle-matched control diet"
    else:
        pop_phrase = "older adults aged 65-80 years"
        pop_label, pop_taxon, pop_age, pop_cond = "older adults", "NCBITaxon:9606", "65-80 years", "unknown"
        meas_metric, meas_ep, meas_rel, meas_verb = "walking speed", "healthspan", "improves_healthspan_in", "improves walking speed"
        comp_phrase, comp_type, comp_label = "matched placebo", "placebo", "matched placebo"

    out_phrase = meas_verb if has_meas else "improves general well-being"
    out_metric = meas_metric if has_meas else "unknown"
    out_ep = meas_ep if has_meas else "healthspan"
    out_rel = meas_rel if has_meas else "improves_healthspan_in"

    who_clause = f" in {pop_phrase}" if has_pop else ""
    means_clause = f"{drug} ({iv_regimen})" if has_means else iv_label
    comp_clause = f" compared with {comp_phrase}" if has_comp else ""

    if outcome_in_title:
        title = f"{iv_label.capitalize()} {out_phrase.capitalize()}{who_clause}"
        body = f"Title: {title}. In this proposed study, {means_clause} {out_phrase}{who_clause}{comp_clause}."
        rar_span = title
    else:
        body = f"Hypothesis: We hypothesize that {means_clause} {out_phrase}{who_clause}{comp_clause}."
        rar_span = ""

    claim_span = f"{means_clause} {out_phrase}{who_clause}"
    obj_label = ("mouse" if system == "mouse" else "human") if has_pop else "organism"
    quals: dict[str, str] = {}
    if has_pop:
        quals["species"] = "mouse" if system == "mouse" else "human"
    if has_meas and system == "human":
        quals["measure"] = meas_metric

    card = HypothesisCard(
        id=cid,
        raw_id=cid,
        hypothesis_type="interventional",
        claim_plain=f"{iv_label} {out_phrase}{who_clause}.",
        main_factor={"label": iv_label, "kind": "intervention", "span": iv_label},
        topic={"label": "ageing", "span": out_phrase},
        reads_as_result={"value": outcome_in_title, "span": rar_span},
        pico=Pico(
            population=(
                Population(taxon=pop_taxon, label=pop_label, condition=pop_cond, age_at_start=pop_age, span=pop_phrase)
                if has_pop
                else Population()
            ),
            intervention=[
                Intervention(type=iv_type, label=iv_label, regimen=iv_regimen, route=iv_route, span=iv_label)
            ],
            comparator=(Comparator(type=comp_type, label=comp_label, span=comp_phrase) if has_comp else Comparator()),
            outcome=Outcome(endpoint=out_ep, metric=out_metric, direction="increase", span=out_phrase),
        ),
        claims=[
            Claim(
                id="c1",
                subject=Entity(label=iv_label),
                relation=out_rel,
                object=Entity(label=obj_label),
                qualifiers=quals,
                role="outcome",
                link="outcome",
                primary=True,
                stated_as="claimed",
                part="chain",
                level="organism",
                chain_role="outcome",
                chain_roles=["outcome", "novel_contribution"],
                source_span=claim_span,
            )
        ],
        decisive_experiment=DecisiveExperiment(
            system=system if has_pop else "unknown",
            control="placebo" if has_comp else "unknown",
            span=comp_phrase if has_comp else "",
        ),
    )

    return {
        "case_id": cid,
        "subgrid": "pico_completeness",
        "factors": {
            "system": system,
            "has_population": str(has_pop).lower(),
            "has_intervention_means": str(has_means).lower(),
            "has_comparator": str(has_comp).lower(),
            "has_measurable_outcome": str(has_meas).lower(),
            "outcome_in_title": str(outcome_in_title).lower(),
            "chain_links": 1,
            "premise_kind": "none",
            "structure_variant": "single_outcome",
        },
        "hypothesis_text": body,
        "reference_card": card.model_dump(),
        "expected": {
            "population_known": has_pop,
            "intervention_type": iv_type,
            "comparator_known": has_comp,
            "outcome_metric_known": has_meas,
            "reads_as_result": outcome_in_title,
            "has_background": False,
            "n_chain_links": 1,
            "n_steps": 0,
            "n_outcomes": 1,
            "n_premises": 0,
            "premise_kind": "none",
            "has_rejected_alternative": False,
        },
    }


def _build_chain_case(
    idx: int,
    *,
    system: str,
    chain_links: int,
    premise_kind: str,
    variant: str,
) -> dict[str, Any]:
    cid = f"CRDG-{idx:03d}"
    drug = "calmidol" if system == "mouse" else "trelavin"
    is_mouse = system == "mouse"
    pop_phrase = "aged mice (20 months old)" if is_mouse else "older adults aged 65-80 years"
    pop_label = "mouse" if is_mouse else "older adults"
    pop_taxon = "NCBITaxon:10090" if is_mouse else "NCBITaxon:9606"
    pop_age = "20 months old" if is_mouse else "65-80 years"
    sp = "mouse" if is_mouse else "human"
    primary_meas = "median lifespan" if is_mouse else "walking speed"
    secondary_meas = "grip strength" if is_mouse else "chair-stand time"
    comp_phrase = "matched vehicle control" if is_mouse else "matched placebo"
    bg_phrase = "standard treadmill training" if is_mouse else "supervised resistance exercise"

    parts: list[str] = []
    claims: list[Claim] = []
    c_num = 0

    def next_id() -> str:
        nonlocal c_num
        c_num += 1
        return f"c{c_num}"

    # Optional premise
    if premise_kind == "population_state":
        prem_span = (
            "Age-related frailty affects 22% of 20-month-old mice"
            if is_mouse
            else "Mobility limitation affects 18% of older adults aged 65-80 years"
        )
        parts.append(prem_span + ".")
        claims.append(
            Claim(
                id=next_id(),
                subject=Entity(label="age-related frailty" if is_mouse else "mobility limitation"),
                relation="associated_with",
                object=Entity(label=sp),
                role="premise",
                link=None,
                primary=False,
                stated_as="known",
                part="premise",
                premise_kind="population_state",
                level="organism",
                chain_role="background",
                chain_roles=["background"],
                source_span=prem_span,
            )
        )
    elif premise_kind == "problem_mechanism":
        prem_span = "Declining mitochondrial quality control drives age-related loss of tissue function"
        parts.append(prem_span + ".")
        claims.append(
            Claim(
                id=next_id(),
                subject=Entity(label="declining mitochondrial quality control"),
                relation="promotes",
                object=Entity(label="loss of tissue function", hallmark="mitochondrial_dysfunction"),
                role="premise",
                link=None,
                primary=False,
                stated_as="known",
                part="premise",
                premise_kind="problem_mechanism",
                level="cell",
                chain_role="background",
                chain_roles=["background"],
                source_span=prem_span,
            )
        )

    # Step clauses (0 to 3 intermediate steps -> total chain_links 1..4)
    n_steps = chain_links - 1
    step_defs = [
        (drug, "activates", "KLR-4 receptor", "molecule", None, f"{drug} activates the KLR-4 receptor"),
        ("KLR-4 receptor", "promotes", "mitochondrial autophagy", "cell", "disabled_macroautophagy",
         "KLR-4 receptor activation promotes mitochondrial autophagy"),
        ("mitochondrial autophagy", "suppresses", "chronic tissue inflammation", "tissue", "chronic_inflammation",
         "mitochondrial autophagy suppresses chronic tissue inflammation"),
    ]
    for s_i in range(n_steps):
        subj, rel, obj, lvl, hm, span = step_defs[s_i]
        parts.append(f"Mechanistically, {span}.")
        claims.append(
            Claim(
                id=next_id(),
                subject=Entity(label=subj),
                relation=rel,
                object=Entity(label=obj, hallmark=hm),
                role="mechanism",
                link="step",
                primary=False,
                stated_as="claimed",
                part="chain",
                level=lvl,
                chain_role="mechanism",
                chain_roles=["mechanism"],
                source_span=span,
            )
        )

    # Outcome + variant clauses
    declared_alts: list[DeclaredAlternative] = []
    bg_interventions: list[Intervention] = []
    out_quals: dict[str, str] = {"species": sp}
    if not is_mouse:
        out_quals["measure"] = primary_meas

    if variant == "single_outcome":
        out_span = f"{drug} improves {primary_meas} in {pop_phrase}" if not is_mouse else f"{drug} extends {primary_meas} in {pop_phrase}"
        parts.append(f"We hypothesize that {out_span} compared with {comp_phrase}.")
    elif variant == "parallel_outcomes":
        out_span = f"{drug} improves {primary_meas} in {pop_phrase}" if not is_mouse else f"{drug} extends {primary_meas} in {pop_phrase}"
        sec_span = f"and separately improves {secondary_meas} in {pop_phrase}"
        parts.append(f"We hypothesize that {out_span} (primary outcome) {sec_span} compared with {comp_phrase}.")
    elif variant == "contrast_alternative":
        out_span = f"{drug} improves {primary_meas} in {pop_phrase}" if not is_mouse else f"{drug} extends {primary_meas} in {pop_phrase}"
        alt_span = "not by lowering daily food intake"
        parts.append(f"We hypothesize that {out_span} compared with {comp_phrase}, mainly via direct cellular repair, {alt_span}.")
        out_quals["contrast"] = "a1"
        declared_alts.append(
            DeclaredAlternative(
                id="a1",
                subject=Entity(label=drug),
                relation="suppresses",
                object=Entity(label="daily food intake"),
                qualifiers={"species": sp},
                inherited_from_pico=["species"],
                source_span=alt_span,
                stated_as="rejected",
            )
        )
    else:  # shared_background
        out_span = f"{drug} improves {primary_meas} in {pop_phrase}" if not is_mouse else f"{drug} extends {primary_meas} in {pop_phrase}"
        parts.append(
            f"All groups receive {bg_phrase} as background. We hypothesize that adding {out_span} compared with {comp_phrase}."
        )
        bg_interventions.append(
            Intervention(type="exercise", label=bg_phrase, regimen="3 times weekly", route="other", span=bg_phrase)
        )

    claims.append(
        Claim(
            id=next_id(),
            subject=Entity(label=drug),
            relation="extends_lifespan_in" if is_mouse else "improves_healthspan_in",
            object=Entity(label=sp),
            qualifiers=out_quals,
            role="outcome",
            link="outcome",
            primary=True,
            stated_as="claimed",
            part="chain",
            level="organism",
            chain_role="outcome",
            chain_roles=["outcome", "novel_contribution"],
            source_span=out_span,
        )
    )
    if variant == "parallel_outcomes":
        claims.append(
            Claim(
                id=next_id(),
                subject=Entity(label=drug),
                relation="improves_healthspan_in",
                object=Entity(label=sp),
                qualifiers={"species": sp, "measure": secondary_meas},
                role="outcome",
                link="outcome",
                primary=False,
                stated_as="claimed",
                part="chain",
                level="organism",
                chain_role="outcome",
                chain_roles=["outcome"],
                source_span=f"and separately improves {secondary_meas} in {pop_phrase}",
            )
        )

    body = " ".join(parts)
    n_outcomes = 2 if variant == "parallel_outcomes" else 1
    n_premises = 0 if premise_kind == "none" else 1

    card = HypothesisCard(
        id=cid,
        raw_id=cid,
        hypothesis_type="interventional",
        claim_plain=f"{drug} improves {primary_meas} in {pop_label}.",
        main_factor={"label": drug, "kind": "intervention", "span": drug},
        topic={"label": "ageing", "span": primary_meas},
        reads_as_result={"value": False, "span": ""},
        pico=Pico(
            population=Population(taxon=pop_taxon, label=pop_label, age_at_start=pop_age, span=pop_phrase),
            intervention=[
                Intervention(
                    type="compound",
                    label=drug,
                    regimen="50 ppm" if is_mouse else "100 mg daily",
                    route="diet" if is_mouse else "oral",
                    span=drug,
                )
            ],
            background=bg_interventions,
            comparator=Comparator(type="placebo", label=comp_phrase, span=comp_phrase),
            outcome=Outcome(
                endpoint="lifespan" if is_mouse else "healthspan",
                metric=primary_meas,
                direction="increase",
                span=out_span,
            ),
        ),
        claims=claims,
        declared_alternatives=declared_alts,
        decisive_experiment=DecisiveExperiment(
            system=system,
            control="placebo",
            primary_outcome=primary_meas,
            primary_outcomes=[primary_meas],
            span=comp_phrase,
        ),
    )

    return {
        "case_id": cid,
        "subgrid": "mechanism_and_structure",
        "factors": {
            "system": system,
            "has_population": "true",
            "has_intervention_means": "true",
            "has_comparator": "true",
            "has_measurable_outcome": "true",
            "outcome_in_title": "false",
            "chain_links": chain_links,
            "premise_kind": premise_kind,
            "structure_variant": variant,
        },
        "hypothesis_text": body,
        "reference_card": card.model_dump(),
        "expected": {
            "population_known": True,
            "intervention_type": "compound",
            "comparator_known": True,
            "outcome_metric_known": True,
            "reads_as_result": False,
            "has_background": (variant == "shared_background"),
            "n_chain_links": n_steps + n_outcomes,
            "n_steps": n_steps,
            "n_outcomes": n_outcomes,
            "n_premises": n_premises,
            "premise_kind": premise_kind,
            "has_rejected_alternative": (variant == "contrast_alternative"),
        },
    }


def build_grid() -> dict[str, Any]:
    """Deterministically build all 160 synthetic v20 card-normalization cases."""
    cases: list[dict[str, Any]] = []
    idx = 0

    # Sub-grid A: 2 x 2 x 2 x 2 x 2 x 2 = 64
    for system, has_pop, has_means, has_comp, has_meas, oit in itertools.product(
        ("mouse", "human"), (True, False), (True, False), (True, False), (True, False), (False, True)
    ):
        idx += 1
        cases.append(
            _build_pico_case(
                idx,
                system=system,
                has_pop=has_pop,
                has_means=has_means,
                has_comp=has_comp,
                has_meas=has_meas,
                outcome_in_title=oit,
            )
        )

    # Sub-grid B: 4 chain lengths x 3 premise kinds x 4 variants x 2 systems = 96
    for chain_links, prem_kind, variant, system in itertools.product(
        (1, 2, 3, 4),
        ("none", "population_state", "problem_mechanism"),
        ("single_outcome", "parallel_outcomes", "contrast_alternative", "shared_background"),
        ("mouse", "human"),
    ):
        idx += 1
        cases.append(
            _build_chain_case(
                idx,
                system=system,
                chain_links=chain_links,
                premise_kind=prem_kind,
                variant=variant,
            )
        )

    return {
        "name": "card-normalization-v20-grid",
        "version": "v20-2026-12-15",
        "n_cases": len(cases),
        "cases": cases,
    }


def verify_reference_cards(grid: dict[str, Any]) -> dict[str, Any]:
    """Validate every ground-truth reference card through `normalizer._problems(..., core=True, v15=True, v19=True)`."""
    preds: dict[str, Any] = {}
    val_errors: dict[str, list[str]] = {}
    for c in grid["cases"]:
        cid = c["case_id"]
        card, problems = normalizer._problems(c["reference_card"], c["hypothesis_text"], cid, core=True, v15=True, v19=True)
        if problems or card is None:
            val_errors[cid] = problems or ["card is None"]
        preds[cid] = card.model_dump() if card is not None else c["reference_card"]
    return {
        "engine": "reference_card_v20_selfcheck",
        "n_cases": len(preds),
        "validator_errors_count": len(val_errors),
        "validator_errors": val_errors,
        "predictions": preds,
    }


def _extract_card_summary(card: HypothesisCard) -> dict[str, Any]:
    pop_known = (card.pico.population.label or "unknown").strip().lower() not in ("", "unknown")
    iv_types = [i.type for i in (card.pico.intervention or [])]
    iv_type = iv_types[0] if iv_types else "unknown"
    comp_known = (card.pico.comparator.type or "unknown").strip().lower() not in ("", "unknown")
    out_known = (card.pico.outcome.metric or "unknown").strip().lower() not in ("", "unknown")
    rar = bool((card.reads_as_result or {}).get("value"))
    has_bg = bool(card.pico.background)
    chain_claims = [c for c in card.claims if c.part != "premise" and c.link in ("step", "outcome", "delivery", "engagement", "pathway", "effect")]
    steps = [c for c in chain_claims if c.link != "outcome"]
    outcomes = [c for c in chain_claims if c.link == "outcome"]
    premises = [c for c in card.claims if c.part == "premise"]
    prem_kind = premises[0].premise_kind if premises else "none"
    has_rej = any(a.stated_as == "rejected" for a in (card.declared_alternatives or []))
    return {
        "population_known": pop_known,
        "intervention_type": iv_type,
        "comparator_known": comp_known,
        "outcome_metric_known": out_known,
        "reads_as_result": rar,
        "has_background": has_bg,
        "n_chain_links": len(chain_claims),
        "n_steps": len(steps),
        "n_outcomes": len(outcomes),
        "n_premises": len(premises),
        "premise_kind": prem_kind or "none",
        "has_rejected_alternative": has_rej,
    }


def score_grid(grid: dict[str, Any], pred_doc: dict[str, Any]) -> dict[str, Any]:
    """Score predicted `v20` cards against schema/verbatim-span rules and every expected `v20` property."""
    preds = pred_doc["predictions"]
    exact_ok = 0
    valid_ok = 0
    by_dim: dict[str, list[bool]] = collections.defaultdict(list)
    by_factor: dict[str, dict[str, list[bool]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    failures: list[dict[str, Any]] = []

    for c in grid["cases"]:
        cid = c["case_id"]
        exp = c["expected"]
        raw_pred = preds.get(cid)
        if not isinstance(raw_pred, dict):
            failures.append({"case_id": cid, "error": "missing prediction"})
            for fk, fv in c["factors"].items():
                by_factor[fk][str(fv)].append(False)
            continue

        card, problems = normalizer._problems(raw_pred, c["hypothesis_text"], cid, core=True, v15=True, v19=True)
        is_valid = card is not None and not problems
        valid_ok += int(is_valid)
        by_dim["schema_and_verbatim_spans"].append(is_valid)

        if card is None:
            failures.append({"case_id": cid, "problems": problems})
            for fk, fv in c["factors"].items():
                by_factor[fk][str(fv)].append(False)
            continue

        got = _extract_card_summary(card)
        dim_results = {k: (got[k] == exp[k]) for k in exp}
        for k, v in dim_results.items():
            by_dim[k].append(v)

        case_ok = is_valid and all(dim_results.values())
        exact_ok += int(case_ok)
        for fk, fv in c["factors"].items():
            by_factor[fk][str(fv)].append(case_ok)
        if not case_ok:
            failures.append({"case_id": cid, "problems": problems, "expected": exp, "got": got})

    return {
        "n_cases": len(grid["cases"]),
        "schema_valid": valid_ok,
        "schema_valid_rate": round(valid_ok / len(grid["cases"]), 4),
        "exact_match": exact_ok,
        "exact_rate": round(exact_ok / len(grid["cases"]), 4),
        "by_dimension": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_dim.items())},
        "by_factor": {
            fk: {fv: {"n": len(vs), "passed": sum(vs), "rate": round(sum(vs) / len(vs), 4)} for fv, vs in sorted(lvls.items())}
            for fk, lvls in sorted(by_factor.items())
        },
        "failures": failures[:20],
    }


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 2 synthetic card-normalization (v20) grid")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--out", required=True)
    p_ver = sub.add_parser("verify-ref")
    p_ver.add_argument("grid")
    p_ver.add_argument("--out", required=True)
    p_score = sub.add_parser("score")
    p_score.add_argument("grid")
    p_score.add_argument("predictions")
    p_score.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "build":
        g = build_grid()
        raw = json.dumps(g, indent=2, ensure_ascii=False) + "\n"
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(raw, encoding="utf-8")
        print(f"Built {g['n_cases']} cases -> {args.out} (sha256={_sha256_text(raw)[:12]})")
    elif args.cmd == "verify-ref":
        g = json.loads(Path(args.grid).read_text(encoding="utf-8"))
        res = verify_reference_cards(g)
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Verified {res['n_cases']} reference cards (errors={res['validator_errors_count']}) -> {args.out}")
    else:
        g = json.loads(Path(args.grid).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_grid(g, p)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
