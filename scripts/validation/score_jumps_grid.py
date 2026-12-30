"""Offline J-P0..J-P3 score-jump benchmark comparing v6.1 legacy vs opt-in smooth_v62_proto.

python -m scripts.validation.score_jumps_grid --out /tmp/v62-score-jumps.json
Uses only the frozen synthetic card and 7 synthetic anchors (zero network, zero real cards).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

from hyparena import prespec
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
    ProposedAlternative,
)
from hyparena.novelty.novelty_v52 import project_v52
from hyparena.scoring import aspid_v3, rules_v5, smooth_v62, v3_extra
from hyparena.tools import compounds

SPEC = Path("specs/scoring/v62-score-jumps-2026-12-30.yaml")


def make_claim(cid: str, role: str, link: str | None, **kw) -> Claim:
    d = dict(
        id=cid,
        subject=Entity(label="compound Q"),
        relation=kw.pop("relation", "improves_healthspan_in"),
        object=Entity(label=kw.pop("obj", "grip score"), hallmark=kw.pop("hallmark", None)),
        qualifiers={"species": "human"},
        role=role,
        link=link,
        part="chain",
        source_span="compound Q",
    )
    d.update(kw)
    return Claim(**d)


def make_card(claims: list[Claim] | None = None, alts: list[ProposedAlternative] | None = None, **exp) -> HypothesisCard:
    e = dict(
        system="human",
        endpoint="healthspan",
        design="rct",
        control="placebo",
        duration_class="months",
        duration="12 weeks",
        n_planned=120,
        primary_outcome="grip score",
        primary_outcomes=["grip score at 12 weeks"],
        blinding="double_blind",
        randomization="randomized",
        tested_scope="direct",
        precision_status="stated_for_contrast",
        precision_basis="n=120, 80% power",
        span="Randomized double-blind placebo-controlled RCT (n=120) measuring grip score at 12 weeks.",
    )
    e.update(exp)
    cls = claims or [make_claim("c1", "outcome", "outcome", primary=True, chain_role="outcome", chain_roles=["outcome"])]
    return HypothesisCard(
        id="JGRID-X",
        raw_id="JGRID-X",
        hypothesis_type="interventional",
        claim_plain="Compound Q improves grip score in older adults.",
        pico=Pico(
            population=Population(taxon="NCBITaxon:9606", label="older adults", span="older adults"),
            intervention=[Intervention(type="compound", label="compound Q", route="oral", span="compound Q")],
            outcome=Outcome(endpoint="healthspan", metric="grip score", direction="increase", span="grip score"),
        ),
        claims=cls,
        proposed_alternatives=list(alts or []),
        decisive_experiment=DecisiveExperiment(**e),
    )


def make_record(idx: int, sign: str, n: int | None = 200, **kw) -> EvidenceRecord:
    pos = sign == "+"
    qm_override = kw.pop("qm", None)
    qm = {"species": "yes", "population": "yes", "intervention_match": "exact"}
    if qm_override is not None:
        qm = qm_override
    d = dict(
        record_id=f"PMID:99{idx:06d}",
        source="PubMed",
        species="human",
        design="rct",
        study_type="rct",
        comparison="between_groups",
        n_total=n,
        quote="Compound Q was compared with placebo for grip score (invented).",
        quote_role="finding",
        effect="increase" if pos else "no_effect",
        effect_class="medium" if pos else "none",
        relation_to_claim="direct_support" if pos else "direct_contradiction",
        actual_contrast="compound Q versus placebo",
        actual_outcome="grip score",
        outcome_match="same",
        qualifiers_match=qm,
        worst_domain_risk="low",
    )
    d.update(kw)
    return EvidenceRecord(**d)


def make_alt(aid: str, obj: str, pos: str = "eliminated", neg: str = "unchanged") -> ProposedAlternative:
    return ProposedAlternative(
        id=aid,
        subject=Entity(label=f"invented {obj}"),
        relation="other",
        object=Entity(label=obj),
        on_positive=pos,
        on_negative=neg,
    )


def _anchor_smooth(spec_row: dict[str, Any]) -> smooth_v62.SmoothResult:
    axes = {
        "chain_state": smooth_v62.AxisEstimate(spec_row["cs"], spec_row["cs"], spec_row["cs"]),
        "feasibility": smooth_v62.AxisEstimate(spec_row["feas"], spec_row["feas"], spec_row["feas"]),
        "I": smooth_v62.AxisEstimate(spec_row["I"], spec_row["I"], spec_row["I"]),
        "adequacy": smooth_v62.AxisEstimate(spec_row["adq"], spec_row["adq"], spec_row["adq"]),
        "W": smooth_v62.AxisEstimate(spec_row["W"], spec_row["W"], spec_row["W"]),
        "N": smooth_v62.AxisEstimate(spec_row["N"], spec_row["N"], spec_row["N"]),
    }
    return smooth_v62.SmoothResult(
        gate="pass",
        chain_state=spec_row["cs"],
        feasibility=spec_row["feas"],
        I=spec_row["I"],
        adequacy_score=spec_row["adq"],
        scope_score=spec_row["W"],
        novelty_score=spec_row["N"],
        axes=axes,
    )


def _anchor_legacy(spec_row: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    adq_lbl = (
        "direct_rigorous" if spec_row["adq"] >= 0.85 else
        "direct_partial" if spec_row["adq"] >= 0.70 else
        "indirect_human_proxy" if spec_row["adq"] >= 0.45 else
        "indirect_animal" if spec_row["adq"] >= 0.20 else "flawed"
    )
    w_lbl = "hallmark" if spec_row["W"] >= 0.75 else ("organ" if spec_row["W"] >= 0.40 else "local")
    return (
        {"gate": "pass", "P": 0.5 + 0.4 * spec_row["cs"], "scope": w_lbl, "I": spec_row["I"], "headroom_I": spec_row["I"], "adequacy": adq_lbl},
        {"chain_state": spec_row["cs"], "feasibility": spec_row["feas"], "N_score": spec_row["N"], "hype_momentum": 0.0,
         "ai_role": "none", "best_design_outcome": "rct" if spec_row["cs"] > 0.3 else "observational",
         "independent_outcome": 2.0 if spec_row["cs"] > 0.3 else 1.0, "endpoint_clinical": "function"},
    )


def _score_aspid_smooth(res: smooth_v62.SmoothResult, anchors: dict[str, smooth_v62.SmoothResult], K: int, seed: int) -> dict[str, dict[str, Any]]:
    pool = {**anchors, "X": res}
    out = {}
    for prof in ("evidence", "funding", "frontier"):
        agg = smooth_v62.rank_smooth(pool, prof, K=K, seed=seed, k_top=5)
        if agg is None or "X" not in agg.expected:
            out[prof] = {"gate": "filtered", "expected": None, "std": None, "rank": None}
        else:
            rank = 1 + sum(1 for v in agg.expected.values() if v > agg.expected["X"])
            out[prof] = {
                "gate": "pass",
                "expected": round(float(agg.expected["X"]), 4),
                "std": round(float(agg.std["X"]), 4),
                "rank": rank,
            }
    return out


def _score_aspid_legacy(res: rules_v5.V5Result, n_score: float | None, anchors: dict[str, tuple[dict, dict]], K: int, seed: int) -> dict[str, dict[str, Any]]:
    extra = {
        "chain_state": res.chain_state, "feasibility": res.feasibility, "N_score": n_score,
        "hype_momentum": 0.0, "ai_role": "none", "best_design_outcome": "rct",
        "independent_outcome": 1.0, "endpoint_clinical": "function",
    }
    pool = {**anchors, "X": (res.as_dict(), extra)}
    out = {}
    for prof in ("evidence", "funding", "frontier"):
        agg = aspid_v3.rank_v5(pool, prof, K=K, seed=seed, k_top=5)
        if agg is None or "X" not in agg.expected:
            out[prof] = {"gate": "filtered", "expected": None, "std": None, "rank": None}
        else:
            rank = 1 + sum(1 for v in agg.expected.values() if v > agg.expected["X"])
            out[prof] = {
                "gate": "pass",
                "expected": round(float(agg.expected["X"]), 4),
                "std": round(float(agg.std["X"]), 4),
                "rank": rank,
            }
    return out


def run(spec: dict[str, Any]) -> dict[str, Any]:
    K = int(spec["execution"]["K"])
    seed = int(spec["execution"]["seed"])
    cfg = smooth_v62.SmoothConfig(
        d_half=spec["open_parameters"]["d_half"],
        n_half=spec["open_parameters"]["n_half"],
        n_unknown_lo=spec["open_parameters"]["n_unknown_bounds"][0],
        n_unknown_hi=spec["open_parameters"]["n_unknown_bounds"][1],
        alt_prior_a=spec["open_parameters"]["alt_prior_a"],
        alt_fallback_cap=spec["open_parameters"]["alt_fallback_cap"],
        mde_half=spec["open_parameters"]["mde_half"],
        novelty_rct_tau=spec["open_parameters"]["novelty_rct_tau"],
        novelty_xy_tau=spec["open_parameters"]["novelty_xy_tau"],
        novelty_animal_tau=spec["open_parameters"]["novelty_animal_tau"],
        slot_prior=spec["open_parameters"]["slot_prior"],
    )
    anc_smooth = {a["id"]: _anchor_smooth(a) for a in spec["anchors"]}
    anc_legacy = {a["id"]: _anchor_legacy(a) for a in spec["anchors"]}

    base_card = make_card()
    fixed_nov = smooth_v62.AxisEstimate(0.50, 0.50, 0.50)

    def eval_pair(
        cd: HypothesisCard,
        cvs: list[ClaimVerification],
        alts: dict[str, ClaimVerification] | None = None,
        *,
        readiness: float | None = 1.0,
        nov_est: smooth_v62.AxisEstimate | None = fixed_nov,
        leg_n_score: float | None = 0.50,
        cfg_override: smooth_v62.SmoothConfig | None = None,
        impl: dict | None = None,
    ) -> dict[str, Any]:
        with (
            patch.object(compounds, "lookup", return_value=None),
            patch.object(v3_extra, "readiness_assessment", return_value=(readiness, "invented")),
        ):
            leg = rules_v5.evaluate(cd, cvs, alts or {}, implementation=impl)
            sm = smooth_v62.evaluate_smooth(
                cd, cvs, alts or {}, implementation=impl, novelty_estimate=nov_est, cfg=cfg_override or cfg
            )
        return {
            "legacy": {
                "gate": leg.gate, "gate_reason": leg.gate_reason, "cs": leg.chain_state, "I": leg.I,
                "adq": leg.adequacy, "feas": leg.feasibility, "scope": leg.scope,
                "aspid": _score_aspid_legacy(leg, leg_n_score, anc_legacy, K, seed),
            },
            "smooth": {
                "gate": sm.gate, "gate_reason": sm.gate_reason, "cs": sm.chain_state, "I": sm.I,
                "adq": sm.adequacy_score, "adq_label": sm.adequacy_label, "feas": sm.feasibility,
                "scope": sm.scope_score, "u": sm.uncertainty_summary,
                "aspid": _score_aspid_smooth(sm, anc_smooth, K, seed),
            },
        }

    transitions: dict[str, dict[str, Any]] = {}
    # J1: meta + weak RCT
    m_pos = make_record(1, "+", 2000, design="meta_analysis", study_type="meta_analysis", certainty="high")
    r_weak = make_record(2, "+", 10, effect_class="small")
    transitions["J1_meta_plus_rct"] = {
        "before": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[m_pos])]),
        "after": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[m_pos, r_weak])]),
    }
    # J2: uncovered slot + weak/strong positive
    slot_card = make_card([
        make_claim("m1", "mechanism", "pathway", chain_role="mechanism", chain_roles=["mechanism"], obj="muscle protein", relation="other"),
        make_claim("m2", "mechanism", "pathway", chain_role="mechanism", chain_roles=["mechanism"], obj="muscle mass", relation="other"),
        make_claim("c1", "outcome", "outcome", primary=True, chain_role="outcome", chain_roles=["outcome"]),
    ])
    out_r = make_record(3, "+", 300)
    m1_weak = make_record(4, "+", 20, design="cells", study_type="other", effect_class="small", comparison="within_group")
    transitions["J2_slots_add_positive"] = {
        "before": eval_pair(slot_card, [ClaimVerification(id="c1", evidence=[out_r])]),
        "after": eval_pair(slot_card, [ClaimVerification(id="m1", evidence=[m1_weak]), ClaimVerification(id="c1", evidence=[out_r])]),
    }
    # J3: 3 alts fallback -> + weak cells support on a0
    alts3 = [make_alt("a0", "sleep"), make_alt("a1", "appetite"), make_alt("a2", "pain")]
    alt_card = make_card(alts=alts3)
    transitions["J3_alt_fallback_to_weak_lit"] = {
        "before": eval_pair(alt_card, [ClaimVerification(id="c1", evidence=[out_r])]),
        "after": eval_pair(alt_card, [ClaimVerification(id="c1", evidence=[out_r])], {"a0": ClaimVerification(id="a0", evidence=[m1_weak])}),
    }
    # J4: system human -> unknown
    transitions["J4_system_human_to_unknown"] = {
        "before": eval_pair(make_card(system="human"), [ClaimVerification(id="c1", evidence=[out_r])]),
        "after": eval_pair(make_card(system="unknown"), [ClaimVerification(id="c1", evidence=[out_r])]),
    }
    # J5: readiness 1.0 -> None
    transitions["J5_readiness_known_to_none"] = {
        "before": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[out_r])], readiness=1.0),
        "after": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[out_r])], readiness=None),
    }
    # J6/J13: readiness 0.0 -> 0.25
    transitions["J6_readiness_0_to_025"] = {
        "before": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[out_r])], readiness=0.0),
        "after": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[out_r])], readiness=0.25),
    }
    # J7: SMD 0.349 -> 0.350
    transitions["J7_effect_smd_step"] = {
        "before": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[make_record(5, "+", 300, effect_reported="SMD 0.349", effect_class="unclear")])]),
        "after": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[make_record(6, "+", 300, effect_reported="SMD 0.350", effect_class="unclear")])]),
    }
    # J8: null N=96 -> 97 (without explicit CI)
    transitions["J8_gate_null_n96_n97"] = {
        "before": eval_pair(base_card, [ClaimVerification(id="c1", counterevidence=[make_record(7, "-", 96)])]),
        "after": eval_pair(base_card, [ClaimVerification(id="c1", counterevidence=[make_record(8, "-", 97)])]),
    }
    # J9: n_planned 74 -> 76
    span_no_n = "Randomized double-blind placebo-controlled RCT measuring grip score at 12 weeks."
    transitions["J9_adequacy_n74_n76"] = {
        "before": eval_pair(make_card(n_planned=74, span=span_no_n), [ClaimVerification(id="c1", evidence=[out_r])]),
        "after": eval_pair(make_card(n_planned=76, span=span_no_n), [ClaimVerification(id="c1", evidence=[out_r])]),
    }
    # J10: novelty n_xy_rct 4 -> 5
    leg_n4 = project_v52("human_in_vivo", "human_in_vivo", "same_condition", "exact_or_partial", "early_same_level", n_xy_rct=4)["novelty_score"]
    leg_n5 = project_v52("human_in_vivo", "human_in_vivo", "same_condition", "exact_or_partial", "early_same_level", n_xy_rct=5)["novelty_score"]
    sm_n4 = smooth_v62.project_v52_smooth("human_in_vivo", "human_in_vivo", "same_condition", "exact_or_partial", "early_same_level", n_xy_rct=4, cfg=cfg)
    sm_n5 = smooth_v62.project_v52_smooth("human_in_vivo", "human_in_vivo", "same_condition", "exact_or_partial", "early_same_level", n_xy_rct=5, cfg=cfg)
    transitions["J10_novelty_rct_4_to_5"] = {
        "before": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[out_r])], nov_est=sm_n4, leg_n_score=leg_n4),
        "after": eval_pair(base_card, [ClaimVerification(id="c1", evidence=[out_r])], nov_est=sm_n5, leg_n_score=leg_n5),
    }
    # J11: hallmark scope N=99 -> 100
    hm_card = make_card([
        make_claim("m1", "mechanism", "pathway", chain_role="mechanism", chain_roles=["mechanism"], obj="senescence", hallmark="cellular_senescence", relation="other"),
        make_claim("c1", "outcome", "outcome", primary=True, chain_role="outcome", chain_roles=["outcome"]),
    ])
    transitions["J11_scope_n99_n100"] = {
        "before": eval_pair(hm_card, [ClaimVerification(id="m1", evidence=[make_record(9, "+", 99, design="animal", study_type="primary_experiment", effect_class="large")]), ClaimVerification(id="c1", evidence=[out_r])]),
        "after": eval_pair(hm_card, [ClaimVerification(id="m1", evidence=[make_record(10, "+", 100, design="animal", study_type="primary_experiment", effect_class="large")]), ClaimVerification(id="c1", evidence=[out_r])]),
    }

    payload = json.dumps(transitions, sort_keys=True).encode()
    return {
        "input_sha256": hashlib.sha256(payload).hexdigest(),
        "transitions": transitions,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    stamp = prespec.begin(SPEC.as_posix(), {"stage": "scoring"})
    spec = prespec.load(SPEC)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    report = run(spec)
    report["meta"] = {
        "spec": stamp,
        "code_commit": commit,
        "policy_id": smooth_v62.POLICY,
        "emitted_version": smooth_v62.VERSION,
    }
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for name, pair in report["transitions"].items():
        parts = []
        for prof in ("evidence", "funding", "frontier"):
            lb, la = pair["before"]["legacy"]["aspid"][prof], pair["after"]["legacy"]["aspid"][prof]
            sb, sa = pair["before"]["smooth"]["aspid"][prof], pair["after"]["smooth"]["aspid"][prof]
            dl = "FILTER" if (lb["expected"] is None or la["expected"] is None) else f"{la['expected'] - lb['expected']:+.4f}"
            ds = "FILTER" if (sb["expected"] is None or sa["expected"] is None) else f"{sa['expected'] - sb['expected']:+.4f}"
            parts.append(f"{prof[:4]}:{dl}->{ds}")
        print(f"{name:30s} " + " | ".join(parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
