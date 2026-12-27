"""Synthetic evidence-synthesis grid for Stage 5 (`rules_v5` / `rules_v32`): answers known by construction.

Tests deterministic evidence weighting, GRADE monotonicity, proximity & relation-to-claim gating,
independence folding, secondary-review deduplication, retracted-record exclusion, and Risk-of-Bias
scaling across 292 synthetic evidence sets using an invented compound ("velutrin") on a human
clinical outcome claim:

  1. Core factorial grid (216 sets):
       design        rct | observational | animal | cells
       n_total       16 | 80 | 300
       effect_size   small (d=0.15) | medium (d=0.50) | large (d=0.90)
       direction     support | against
       proximity     exact | related_prior | irrelevant
     Under Method v5 (`rules_v4._filter_records_v4` + `rules_v32.context_v34`):
       - `exact`: direct_support / direct_contradiction -> context weight 1.0
       - `related_prior`: verified `related` prior (different population/class) -> 0.5x for intact-organism
         support (`rct`, `observational`, `animal`), 0.0x for `cells` on a human clinical outcome, and
         0.0x for `against` (adjacent priors never directly refute an exact claim)
       - `irrelevant`: unrelated intervention -> 0.0x everywhere

  2. Deduplication, independence, review-dedup, and retraction sub-grid (48 sets):
       duplicate     dup_same_trial | dup_same_cohort | independent_two | review_plus_primary |
                     retracted | retracted_pubmed  (x4 designs x2 directions = 48)

  3. Mixed conflict sub-grid (12 sets):
       balanced support + against conflict (x4 designs x3 n = 12)

  4. Risk-of-Bias GRADE scaling sub-grid (12 sets):
       rob           low (1.0) | some_concerns (0.75) | high (0.5) (x4 designs x3 = 12)

  5. Legacy un-gated class-weight check (4 sets):
       `relation_to_claim=None` with `intervention_match="class"` verifying `CLASS_WEIGHT = 0.75`
       sits strictly between `exact (1.0)` and `adjacent (0.5)` across all 4 designs.

Usage:
    python -m scripts.validation.evidence_grid build --out grid.json
    python -m scripts.validation.evidence_grid evaluate grid.json --out baseline_v5.json
    python -m scripts.validation.evidence_grid score grid.json baseline_v5.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import itertools
import json
import math
from pathlib import Path
from typing import Any

from hyparena.card.models import (
    Claim,
    ClaimVerification,
    DecisiveExperiment,
    Entity,
    EvidenceRecord,
    HypothesisCard,
    Intervention,
    Outcome,
    Pico,
    Population,
)
from hyparena.scoring import rules_v5
from hyparena.tools import compounds

DRUG = "velutrin"

DESIGNS = ("rct", "observational", "animal", "cells")
SAMPLE_SIZES = (16, 80, 300)
EFFECT_SIZES = ("small", "medium", "large")
DIRECTIONS = ("support", "against")
PROXIMITIES = ("exact", "related_prior", "irrelevant")
DUP_MODES = (
    "dup_same_trial",
    "dup_same_cohort",
    "independent_two",
    "review_plus_primary",
    "retracted",
    "retracted_pubmed",
)
ROB_LEVELS = ("low", "some_concerns", "high")

_EFFECT_SPEC = {
    "small": ("d = 0.15", 0.15, "small"),
    "medium": ("d = 0.50", 0.50, "medium"),
    "large": ("d = 0.90", 0.90, "large"),
}

_SPECIES_FOR_DESIGN = {
    "rct": "human",
    "observational": "human",
    "animal": "mouse",
    "cells": "cells",
}


def make_base_card() -> HypothesisCard:
    """Fixed human clinical outcome card for an invented compound (offline, zero leakage)."""
    return HypothesisCard(
        id="EVGRID-BASE",
        raw_id="EVGRID-BASE",
        hypothesis_type="interventional",
        claim_plain=f"{DRUG} improves walking speed in older adults.",
        pico=Pico(
            population=Population(
                taxon="NCBITaxon:9606",
                label="older adults",
                condition="mobility limitation",
                age_at_start="65 years or older",
                span="older adults",
            ),
            intervention=[
                Intervention(
                    type="compound",
                    label=DRUG,
                    regimen="100 mg daily",
                    route="oral",
                    span=DRUG,
                )
            ],
            outcome=Outcome(
                endpoint="healthspan",
                metric="walking speed",
                direction="increase",
                span="improves walking speed",
            ),
        ),
        claims=[
            Claim(
                id="c1",
                subject=Entity(label=DRUG),
                relation="improves_healthspan_in",
                object=Entity(label="human"),
                qualifiers={"species": "human", "measure": "walking speed"},
                role="outcome",
                link="outcome",
                primary=True,
                stated_as="claimed",
                part="chain",
                level="organism",
                chain_role="outcome",
                chain_roles=["outcome", "novel_contribution"],
                source_span=f"{DRUG} improves walking speed in older adults",
            )
        ],
        decisive_experiment=DecisiveExperiment(
            system="human",
            endpoint="healthspan",
            design="rct",
            control="placebo",
            duration_class="months",
            duration="12 months",
            n_planned=120,
            primary_outcome="walking speed",
            primary_outcomes=["walking speed at 12 months"],
            blinding="double_blind",
            randomization="randomized",
            tested_scope="direct",
            span="Randomized double-blind placebo-controlled 12-month trial (n=120) measuring walking speed.",
        ),
    )


def _make_record(
    record_id: str,
    *,
    design: str,
    n_total: int,
    effect_size: str,
    direction: str,
    proximity: str,
    lab_or_cohort: str = "",
    reports_trial: str = "",
    primary_record: str = "",
    cohort_or_trial_id: str = "",
    flags: list[str] | None = None,
    worst_domain_risk: str | None = None,
    relation_override: str | None = "AUTO",
) -> dict[str, Any]:
    eff_phrase, eff_d, eff_cls = _EFFECT_SPEC[effect_size]
    if proximity == "exact":
        qm = {"intervention_match": "exact", "species_match": "yes", "population_match": "yes"}
        rel: str | None = "direct_support" if direction == "support" else "direct_contradiction"
    elif proximity == "related_prior":
        qm = {"intervention_match": "exact", "species_match": "yes", "population_match": "no"}
        rel = "related"
    elif proximity == "legacy_class":
        qm = {"intervention_match": "class", "species_match": "yes", "population_match": "yes"}
        rel = None
    else:  # irrelevant
        qm = {"intervention_match": "different", "species_match": "yes", "population_match": "yes"}
        rel = "irrelevant"

    if relation_override != "AUTO":
        rel = relation_override

    rec = EvidenceRecord(
        source="PubMed",
        record_id=record_id,
        epistemic_type="A_text",
        lab_or_cohort=lab_or_cohort or record_id,
        reports_trial=reports_trial,
        primary_record=primary_record,
        cohort_or_trial_id=cohort_or_trial_id,
        species=_SPECIES_FOR_DESIGN.get(design, "human"),
        quote=f"Synthetic {design} study (n={n_total}) of {DRUG} improved walking speed ({eff_phrase}).",
        quote_role="finding",
        endpoint="healthspan",
        effect="increase" if direction == "support" else "no_effect",
        qualifiers_match=qm,
        design=design,
        n_total=n_total,
        comparison="between_groups",
        effect_reported=eff_phrase,
        effect_class=eff_cls,
        effect_d=eff_d,
        effect_d_kind="smd",
        outcome_match="same",
        relation_to_claim=rel,
        flags=list(flags or []),
        worst_domain_risk=worst_domain_risk,
    )
    return rec.model_dump()


def _expected_weight(
    *,
    design: str,
    n_total: int,
    effect_size: str,
    against: bool,
    proximity: str,
    retracted: bool = False,
    worst_domain_risk: str | None = None,
) -> float:
    """Closed-form Method v5 weight matching `rules_v4._filter_records_v4` + `rules_v32.record_weight_v36`."""
    if retracted or proximity == "irrelevant":
        return 0.0
    if proximity == "related_prior":
        if design == "cells":
            return 0.0
        ctx = 0.5
    elif proximity == "legacy_class":
        ctx = 0.75
    else:
        ctx = 1.0

    dw = {"rct": 1.0, "meta_analysis": 1.0, "non_randomised": 0.5, "observational": 0.5}.get(design, 0.25)
    if against:
        z = 0.4 * math.sqrt(n_total / 4.0) - 1.96
        prec = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
        eff = 1.0
    else:
        prec = max(0.25, min(1.0, math.log(n_total) / math.log(300.0)))
        eff = 1.0 if effect_size in ("medium", "large") else 0.5
    rob = {"low": 1.0, "some_concerns": 0.75, "high": 0.5}.get(worst_domain_risk or "", 1.0)
    return dw * prec * eff * ctx * rob


def _expected_chain_state(F: float, A: float) -> float:
    """Closed-form signed chain_state = 2*S - 1 under v3.6 log-LR link_point."""
    if F == 0.0 and A == 0.0:
        return 0.0
    s = 1.0 / (1.0 + math.exp(-math.log(5.0) * (F - A)))
    return round(2.0 * s - 1.0, 4)


def build_grid() -> dict[str, Any]:
    """Deterministically build all 292 synthetic evidence-synthesis cases."""
    cases: list[dict[str, Any]] = []
    idx = 0

    def add_case(
        *,
        subgrid: str,
        factors: dict[str, Any],
        evidence: list[dict[str, Any]],
        counterevidence: list[dict[str, Any]],
        expected_F: float,
        expected_A: float,
        expected_reviews_dedup: int = 0,
        expected_gate: str = "pass",
    ) -> None:
        nonlocal idx
        idx += 1
        cid = f"EVG-{idx:03d}"
        sign = "positive" if expected_F > expected_A + 1e-9 else ("negative" if expected_A > expected_F + 1e-9 else "zero")
        cases.append(
            {
                "case_id": cid,
                "subgrid": subgrid,
                "factors": factors,
                "verification": {
                    "id": "c1",
                    "evidence": evidence,
                    "counterevidence": counterevidence,
                },
                "expected": {
                    "F": round(expected_F, 3),
                    "A": round(expected_A, 3),
                    "chain_state": _expected_chain_state(expected_F, expected_A),
                    "reviews_deduplicated": expected_reviews_dedup,
                    "gate": expected_gate,
                    "sign": sign,
                },
            }
        )

    # 1. Core factorial grid: 4 designs x 3 n x 3 effect x 2 direction x 3 proximity = 216
    for design, n_total, eff, direction, prox in itertools.product(
        DESIGNS, SAMPLE_SIZES, EFFECT_SIZES, DIRECTIONS, PROXIMITIES
    ):
        rec = _make_record(
            f"PMID:950{idx + 1:04d}",
            design=design,
            n_total=n_total,
            effect_size=eff,
            direction=direction,
            proximity=prox,
        )
        w = _expected_weight(
            design=design,
            n_total=n_total,
            effect_size=eff,
            against=(direction == "against"),
            proximity=prox,
        )
        # Method v6: null RCTs require power >= 0.50 at d=0.4 (N >= 97 between-groups) to fire hard gate
        gate = (
            "filtered"
            if (direction == "against" and prox == "exact" and design == "rct" and n_total >= 97)
            else "pass"
        )
        add_case(
            subgrid="core",
            factors={
                "design": design,
                "n_total": n_total,
                "effect_size": eff,
                "direction": direction,
                "proximity": prox,
                "duplicate": "none",
                "rob": "unspecified",
            },
            evidence=[rec] if direction == "support" else [],
            counterevidence=[rec] if direction == "against" else [],
            expected_F=w if direction == "support" else 0.0,
            expected_A=w if direction == "against" else 0.0,
            expected_gate=gate,
        )

    # 2. Deduplication, independence, review-dedup, and retraction sub-grid: 4 x 6 x 2 = 48
    for design, dup_mode, direction in itertools.product(DESIGNS, DUP_MODES, DIRECTIONS):
        n_total, eff, prox = 80, "medium", "exact"
        w1 = _expected_weight(
            design=design,
            n_total=n_total,
            effect_size=eff,
            against=(direction == "against"),
            proximity=prox,
        )
        recs: list[dict[str, Any]] = []
        exp_rev = 0
        is_ret = dup_mode in ("retracted", "retracted_pubmed")
        if dup_mode == "dup_same_trial":
            r1 = _make_record(
                f"PMID:960{idx + 1:04d}",
                design=design,
                n_total=n_total,
                effect_size=eff,
                direction=direction,
                proximity=prox,
                reports_trial="NCT09990001",
                primary_record=f"PMID:960{idx + 1:04d}",
            )
            r2 = _make_record(
                f"PMID:961{idx + 1:04d}",
                design=design,
                n_total=16,
                effect_size="small",
                direction=direction,
                proximity=prox,
                reports_trial="NCT09990001",
                primary_record=f"PMID:961{idx + 1:04d}",
            )
            recs = [r1, r2]
            exp_w = w1
        elif dup_mode == "dup_same_cohort":
            r1 = _make_record(
                f"PMID:962{idx + 1:04d}",
                design=design,
                n_total=n_total,
                effect_size=eff,
                direction=direction,
                proximity=prox,
                cohort_or_trial_id="VELUTRIN-COHORT-A",
            )
            r2 = _make_record(
                f"PMID:963{idx + 1:04d}",
                design=design,
                n_total=n_total,
                effect_size=eff,
                direction=direction,
                proximity=prox,
                cohort_or_trial_id="velutrin-cohort-a",
            )
            recs = [r1, r2]
            exp_w = w1
        elif dup_mode == "independent_two":
            r1 = _make_record(
                f"PMID:964{idx + 1:04d}",
                design=design,
                n_total=n_total,
                effect_size=eff,
                direction=direction,
                proximity=prox,
                lab_or_cohort="LAB-ALPHA",
            )
            r2 = _make_record(
                f"PMID:965{idx + 1:04d}",
                design=design,
                n_total=n_total,
                effect_size=eff,
                direction=direction,
                proximity=prox,
                lab_or_cohort="LAB-BETA",
            )
            recs = [r1, r2]
            exp_w = 2.0 * w1
        elif dup_mode == "review_plus_primary":
            r1 = _make_record(
                f"PMID:966{idx + 1:04d}",
                design=design,
                n_total=n_total,
                effect_size=eff,
                direction=direction,
                proximity=prox,
                lab_or_cohort="PRIMARY-1",
            )
            r2 = _make_record(
                f"PMID:967{idx + 1:04d}",
                design="review",
                n_total=300,
                effect_size="large",
                direction=direction,
                proximity=prox,
                lab_or_cohort="REVIEW-1",
            )
            recs = [r1, r2]
            exp_w = w1
            exp_rev = 1
        else:  # retracted or retracted_pubmed
            r1 = _make_record(
                f"PMID:968{idx + 1:04d}",
                design=design,
                n_total=n_total,
                effect_size=eff,
                direction=direction,
                proximity=prox,
                flags=[dup_mode],
            )
            recs = [r1]
            exp_w = 0.0

        # Method v6: single n=80 null RCT has power=0.432 < 0.50 -> pass; two independent n=80 RCTs pool to N=160 (power=0.716 >= 0.50) -> filtered
        pooled_n = (2 * n_total) if dup_mode == "independent_two" else n_total
        gate = "filtered" if (direction == "against" and design == "rct" and not is_ret and pooled_n >= 97) else "pass"
        add_case(
            subgrid="dedup_independence",
            factors={
                "design": design,
                "n_total": n_total,
                "effect_size": eff,
                "direction": direction,
                "proximity": prox,
                "duplicate": dup_mode,
                "rob": "unspecified",
            },
            evidence=recs if direction == "support" else [],
            counterevidence=recs if direction == "against" else [],
            expected_F=exp_w if direction == "support" else 0.0,
            expected_A=exp_w if direction == "against" else 0.0,
            expected_reviews_dedup=exp_rev,
            expected_gate=gate,
        )

    # 3. Mixed conflict sub-grid: 4 designs x 3 n = 12
    for design, n_total in itertools.product(DESIGNS, SAMPLE_SIZES):
        r_for = _make_record(
            f"PMID:970{idx + 1:04d}",
            design=design,
            n_total=n_total,
            effect_size="medium",
            direction="support",
            proximity="exact",
            lab_or_cohort="MIXED-FOR",
        )
        r_against = _make_record(
            f"PMID:971{idx + 1:04d}",
            design=design,
            n_total=n_total,
            effect_size="medium",
            direction="against",
            proximity="exact",
            lab_or_cohort="MIXED-AGAINST",
        )
        wf = _expected_weight(design=design, n_total=n_total, effect_size="medium", against=False, proximity="exact")
        wa = _expected_weight(design=design, n_total=n_total, effect_size="medium", against=True, proximity="exact")
        add_case(
            subgrid="mixed_conflict",
            factors={
                "design": design,
                "n_total": n_total,
                "effect_size": "medium",
                "direction": "mixed",
                "proximity": "exact",
                "duplicate": "none",
                "rob": "unspecified",
            },
            evidence=[r_for],
            counterevidence=[r_against],
            expected_F=wf,
            expected_A=wa,
            expected_gate="pass",  # counterbalanced by top-design support
        )

    # 4. Risk-of-Bias GRADE scaling sub-grid: 4 designs x 3 RoB = 12
    for design, rob in itertools.product(DESIGNS, ROB_LEVELS):
        rec = _make_record(
            f"PMID:980{idx + 1:04d}",
            design=design,
            n_total=300,
            effect_size="medium",
            direction="support",
            proximity="exact",
            worst_domain_risk=rob,
        )
        w = _expected_weight(
            design=design,
            n_total=300,
            effect_size="medium",
            against=False,
            proximity="exact",
            worst_domain_risk=rob,
        )
        add_case(
            subgrid="rob_scaling",
            factors={
                "design": design,
                "n_total": 300,
                "effect_size": "medium",
                "direction": "support",
                "proximity": "exact",
                "duplicate": "none",
                "rob": rob,
            },
            evidence=[rec],
            counterevidence=[],
            expected_F=w,
            expected_A=0.0,
            expected_gate="pass",
        )

    # 5. Legacy un-gated class-weight check: 4 designs x 1 = 4
    for design in DESIGNS:
        rec = _make_record(
            f"PMID:985{idx + 1:04d}",
            design=design,
            n_total=300,
            effect_size="medium",
            direction="support",
            proximity="legacy_class",
        )
        w = _expected_weight(
            design=design,
            n_total=300,
            effect_size="medium",
            against=False,
            proximity="legacy_class",
        )
        add_case(
            subgrid="legacy_class",
            factors={
                "design": design,
                "n_total": 300,
                "effect_size": "medium",
                "direction": "support",
                "proximity": "legacy_class",
                "duplicate": "none",
                "rob": "unspecified",
            },
            evidence=[rec],
            counterevidence=[],
            expected_F=w,
            expected_A=0.0,
            expected_gate="pass",
        )

    return {
        "name": "evidence-synthesis-grid",
        "version": "v5-2026-12-15",
        "n_cases": len(cases),
        "base_card": make_base_card().model_dump(),
        "cases": cases,
    }


def evaluate_grid(grid: dict[str, Any]) -> dict[str, Any]:
    """Run Method v5 (`rules_v5.evaluate`) offline across all cases in `grid`."""
    orig_lookup = compounds.lookup
    compounds.lookup = lambda *a, **kw: None
    try:
        card = HypothesisCard.model_validate(grid["base_card"])
        preds: dict[str, dict[str, Any]] = {}
        for case in grid["cases"]:
            cv = ClaimVerification.model_validate(case["verification"])
            res = rules_v5.evaluate(card, [cv])
            link_vec = res.links.get("c1", [0.5, 0.0, 1.0, 0.0, 0.0])
            preds[case["case_id"]] = {
                "gate": res.gate,
                "P": res.P,
                "chain_state": res.chain_state,
                "support_share": res.support_share,
                "F": link_vec[3],
                "A": link_vec[4],
                "reviews_deduplicated": res.reviews_deduplicated,
            }
        return {"engine": "rules_v5", "n_cases": len(preds), "predictions": preds}
    finally:
        compounds.lookup = orig_lookup


def score_grid(grid: dict[str, Any], pred_doc: dict[str, Any], tol: float = 1e-3) -> dict[str, Any]:
    """Score exact formula match AND pairwise monotonicity / invariance across every factor."""
    preds = pred_doc["predictions"]
    cases = grid["cases"]

    exact_ok = 0
    exact_failures: list[dict[str, Any]] = []
    by_factor: dict[str, dict[str, list[bool]]] = collections.defaultdict(lambda: collections.defaultdict(list))

    for c in cases:
        cid = c["case_id"]
        exp = c["expected"]
        got = preds[cid]
        ok = (
            abs(got["F"] - exp["F"]) <= tol
            and abs(got["A"] - exp["A"]) <= tol
            and abs(got["chain_state"] - exp["chain_state"]) <= tol
            and got["reviews_deduplicated"] == exp["reviews_deduplicated"]
            and got["gate"] == exp["gate"]
        )
        if ok:
            exact_ok += 1
        else:
            exact_failures.append({"case_id": cid, "factors": c["factors"], "expected": exp, "got": got})
        for fk, fv in c["factors"].items():
            by_factor[fk][str(fv)].append(ok)

    core_idx = {
        (c["factors"]["design"], c["factors"]["n_total"], c["factors"]["effect_size"], c["factors"]["direction"], c["factors"]["proximity"]): c["case_id"]
        for c in cases
        if c["subgrid"] == "core"
    }
    dedup_idx = {
        (c["factors"]["design"], c["factors"]["duplicate"], c["factors"]["direction"]): c["case_id"]
        for c in cases
        if c["subgrid"] == "dedup_independence"
    }
    mixed_idx = {
        (c["factors"]["design"], c["factors"]["n_total"]): c["case_id"]
        for c in cases
        if c["subgrid"] == "mixed_conflict"
    }
    rob_idx = {
        (c["factors"]["design"], c["factors"]["rob"]): c["case_id"]
        for c in cases
        if c["subgrid"] == "rob_scaling"
    }
    cls_idx = {
        c["factors"]["design"]: c["case_id"]
        for c in cases
        if c["subgrid"] == "legacy_class"
    }

    checks: dict[str, list[bool]] = collections.defaultdict(list)
    pair_failures: list[str] = []

    def check(group: str, cond: bool, msg: str) -> None:
        checks[group].append(bool(cond))
        if not cond:
            pair_failures.append(f"[{group}] {msg}")

    # 1. Design order on exact: rct > observational > animal == cells
    for n, eff, d in itertools.product(SAMPLE_SIZES, EFFECT_SIZES, DIRECTIONS):
        cs = {des: preds[core_idx[(des, n, eff, d, "exact")]]["chain_state"] for des in DESIGNS}
        sgn = 1.0 if d == "support" else -1.0
        check(
            "design_order",
            sgn * cs["rct"] > sgn * cs["observational"] > sgn * cs["animal"]
            and abs(cs["animal"] - cs["cells"]) <= tol,
            f"n={n} eff={eff} dir={d}: {cs}",
        )

    # 2. Sample-size monotonicity on exact: 300 > 80 > 16
    for des, eff, d in itertools.product(DESIGNS, EFFECT_SIZES, DIRECTIONS):
        cs = {n: preds[core_idx[(des, n, eff, d, "exact")]]["chain_state"] for n in SAMPLE_SIZES}
        sgn = 1.0 if d == "support" else -1.0
        check(
            "sample_size_monotone",
            sgn * cs[300] > sgn * cs[80] > sgn * cs[16],
            f"des={des} eff={eff} dir={d}: {cs}",
        )

    # 3. Effect-size rule on exact: support large == medium > small; against large == medium == small
    for des, n, d in itertools.product(DESIGNS, SAMPLE_SIZES, DIRECTIONS):
        cs = {eff: preds[core_idx[(des, n, eff, d, "exact")]]["chain_state"] for eff in EFFECT_SIZES}
        if d == "support":
            check(
                "effect_size_rule",
                abs(cs["large"] - cs["medium"]) <= tol and cs["medium"] > cs["small"],
                f"support des={des} n={n}: {cs}",
            )
        else:
            check(
                "effect_size_rule",
                abs(cs["large"] - cs["medium"]) <= tol and abs(cs["medium"] - cs["small"]) <= tol,
                f"against des={des} n={n}: {cs}",
            )

    # 4. Proximity & v5 gating rules
    for des, n, eff in itertools.product(DESIGNS, SAMPLE_SIZES, EFFECT_SIZES):
        cs_ex = preds[core_idx[(des, n, eff, "support", "exact")]]["chain_state"]
        cs_rel = preds[core_idx[(des, n, eff, "support", "related_prior")]]["chain_state"]
        cs_irr = preds[core_idx[(des, n, eff, "support", "irrelevant")]]["chain_state"]
        if des == "cells":
            check(
                "proximity_cells_prior_excluded",
                cs_ex > 0.0 and abs(cs_rel) <= tol and abs(cs_irr) <= tol,
                f"cells n={n} eff={eff}: exact={cs_ex} rel={cs_rel} irr={cs_irr}",
            )
        else:
            check(
                "proximity_order_support",
                cs_ex > cs_rel > 0.0 and abs(cs_irr) <= tol,
                f"des={des} n={n} eff={eff}: exact={cs_ex} rel={cs_rel} irr={cs_irr}",
            )
        # Against (Method v6.1 symmetric): intact-organism related_prior counts at 0.5x (never firing hard gate);
        # cells related_prior and irrelevant remain zero.
        ag_ex = preds[core_idx[(des, n, eff, "against", "exact")]]["chain_state"]
        ag_rel = preds[core_idx[(des, n, eff, "against", "related_prior")]]["chain_state"]
        ag_rel_gate = preds[core_idx[(des, n, eff, "against", "related_prior")]]["gate"]
        ag_irr = preds[core_idx[(des, n, eff, "against", "irrelevant")]]["chain_state"]
        if des == "cells":
            check(
                "proximity_against_gating",
                ag_ex < 0.0 and abs(ag_rel) <= tol and abs(ag_irr) <= tol and ag_rel_gate == "pass",
                f"against cells n={n} eff={eff}: exact={ag_ex} rel={ag_rel} irr={ag_irr} gate={ag_rel_gate}",
            )
        else:
            check(
                "proximity_against_gating",
                ag_ex < ag_rel < 0.0 and abs(ag_irr) <= tol and ag_rel_gate == "pass",
                f"against des={des} n={n} eff={eff}: exact={ag_ex} rel={ag_rel} irr={ag_irr} gate={ag_rel_gate}",
            )

    # 5. Legacy class weight sits between exact (1.0) and related_prior (0.5) for intact organisms
    for des in ("rct", "observational", "animal"):
        cs_ex = preds[core_idx[(des, 300, "medium", "support", "exact")]]["chain_state"]
        cs_cls = preds[cls_idx[des]]["chain_state"]
        cs_rel = preds[core_idx[(des, 300, "medium", "support", "related_prior")]]["chain_state"]
        check(
            "legacy_class_weight",
            cs_ex > cs_cls > cs_rel,
            f"des={des}: exact={cs_ex} class={cs_cls} rel={cs_rel}",
        )

    # 6. Direction & mixed conflict ordering: against < mixed < support, and RCT support prevents refutation gate
    for des, n in itertools.product(DESIGNS, SAMPLE_SIZES):
        cs_sup = preds[core_idx[(des, n, "medium", "support", "exact")]]["chain_state"]
        cs_ag = preds[core_idx[(des, n, "medium", "against", "exact")]]["chain_state"]
        mix = preds[mixed_idx[(des, n)]]
        check(
            "direction_mixed",
            cs_ag < mix["chain_state"] < cs_sup and cs_sup > 0.0 and cs_ag < 0.0 and mix["gate"] == "pass",
            f"des={des} n={n}: against={cs_ag}, mixed={mix['chain_state']} (gate={mix['gate']}), support={cs_sup}",
        )

    # 7. Deduplication, independence, review-dedup, and retraction
    for des, d in itertools.product(DESIGNS, DIRECTIONS):
        base_cs = preds[core_idx[(des, 80, "medium", d, "exact")]]["chain_state"]
        sgn = 1.0 if d == "support" else -1.0
        for dup_eq in ("dup_same_trial", "dup_same_cohort", "review_plus_primary"):
            got = preds[dedup_idx[(des, dup_eq, d)]]
            rev_ok = (got["reviews_deduplicated"] == 1) if dup_eq == "review_plus_primary" else True
            check(
                f"dedup_{dup_eq}",
                abs(got["chain_state"] - base_cs) <= tol and rev_ok,
                f"des={des} dir={d} mode={dup_eq}: got={got['chain_state']} base={base_cs} rev={got['reviews_deduplicated']}",
            )
        ind_cs = preds[dedup_idx[(des, "independent_two", d)]]["chain_state"]
        check(
            "independent_two_grows",
            sgn * ind_cs > sgn * base_cs,
            f"des={des} dir={d}: ind={ind_cs} base={base_cs}",
        )
        for ret_mode in ("retracted", "retracted_pubmed"):
            got = preds[dedup_idx[(des, ret_mode, d)]]
            check(
                f"retracted_{ret_mode}",
                abs(got["chain_state"]) <= tol and got["gate"] == "pass",
                f"des={des} dir={d} mode={ret_mode}: got={got}",
            )

    # 8. Risk-of-Bias scaling: low > some_concerns > high
    for des in DESIGNS:
        cs = {rob: preds[rob_idx[(des, rob)]]["chain_state"] for rob in ROB_LEVELS}
        check(
            "rob_order",
            cs["low"] > cs["some_concerns"] > cs["high"],
            f"des={des}: {cs}",
        )

    factor_summary = {
        fk: {fv: {"n": len(vs), "exact_rate": round(sum(vs) / len(vs), 4)} for fv, vs in sorted(levels.items())}
        for fk, levels in sorted(by_factor.items())
    }
    check_summary = {
        gk: {"n": len(vs), "passed": sum(vs), "rate": round(sum(vs) / len(vs), 4)}
        for gk, vs in sorted(checks.items())
    }
    total_checks = sum(len(vs) for vs in checks.values())
    passed_checks = sum(sum(vs) for vs in checks.values())

    return {
        "n_cases": len(cases),
        "exact_match": exact_ok,
        "exact_rate": round(exact_ok / len(cases), 4),
        "pairwise_checks_passed": passed_checks,
        "pairwise_checks_total": total_checks,
        "pairwise_pass_rate": round(passed_checks / max(total_checks, 1), 4),
        "by_factor": factor_summary,
        "by_property": check_summary,
        "exact_failures": exact_failures[:20],
        "pair_failures": pair_failures[:20],
    }


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 5 synthetic evidence-synthesis grid")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--out", required=True)
    p_eval = sub.add_parser("evaluate")
    p_eval.add_argument("grid")
    p_eval.add_argument("--out", required=True)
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
    elif args.cmd == "evaluate":
        g = json.loads(Path(args.grid).read_text(encoding="utf-8"))
        res = evaluate_grid(g)
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_cases']} cases -> {args.out}")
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
