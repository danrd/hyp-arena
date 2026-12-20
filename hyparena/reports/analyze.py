"""Analysis report of a hypothesis under Method v6.0 (or legacy v3/v3.1): why it got its scores and what would raise them.

    python -m hyparena.reports.analyze RUN.json [--unit ID] [--variant auto|v6|v5|v3|v3.1] [--out DIR]

RUN.json is a saved pipeline run (or a calibration run file {unit: run}). The report is built by code from the
card, the verification records and the scoring rules, with no model call, so it is free and reproducible; its sections follow
docs/method/manual.md, so that a report a model writes from the manual can be compared with it.
Reports on private hypotheses belong in a private repository (default: $KG_DIR/hypotheses/sources/analysis), never in this one.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Optional

from hyparena import METHOD_V5_VERSION
from hyparena.scoring import rules_v3 as r3
from hyparena.scoring import rules_v32 as r32
from hyparena.scoring import rules_v4 as r4
from hyparena.scoring import rules_v5 as r5
from hyparena.scoring import v3_levels as lv
from hyparena.card.models import ClaimVerification, HypothesisCard

SUPPORTED_VARIANTS = ("auto", "v6", "v5", *r3.VARIANTS)

LIMITATIONS = [
    "The verifier keeps about 60% of the relevant papers (precision about 0.84–0.90; extraction benchmarks): links supported "
    "mostly by interventions of the same kind are under-supported, so evidence balance can be biased down for programmes and "
    "behavioural interventions.",
    "Abstracts only, unless a row says full_text: per-dose, per-sex and per-statistic results in the full text are missed; "
    "unknown sample size takes the lowest precision band.",
    "Literature is cut at the date T; a later paper can change any link (the living arena re-scores).",
    "Alternatives are proposed by a model from the retrieved literature, not yet by the knowledge graph.",
    "Evidence balance and P are the axes calibrated against trial outcomes; adequacy, W, I and feasibility are structural "
    "properties of the mechanism and experiment, not predictions of trial success.",
]

ACTIONS = {
    "build_mechanism": "Name the mechanism: write the chain from the intervention to the outcome (delivery, engagement, "
                       "pathway, effect, outcome); without it only the outcome link is scored.",
    "name_supported_alternatives": "Name competing explanations that have support in the literature and say what the "
                                   "experiment does to each of them; unsupported alternatives weigh nothing (or only the "
                                   "small v6 proposed-alternative prior capped at 0.15).",
    "improve_experiment": "Strengthen the stated experiment so that it cuts off the supported alternatives it now leaves "
                          "standing (arm, control or measure that separates them): see the headroom.",
    "find_primary_report": "A review restates a trial: find the trial's own paper (design, n, effect decide the weight, and "
                           "may decide the gate).",
    "contested_link": "A link has records for and against of comparable weight: the decisive experiment should target it, "
                      "or the hypothesis should say why the records against do not apply.",
    "retracted_source_dropped": "A retracted paper was found among the records and given no weight; check that the argument "
                                "does not rest on it.",
}


def _claim_text(c) -> str:
    return f"{c.subject.label} — {c.relation} — {c.object.label}"


def _records(cv: Optional[ClaimVerification], claim, variant: str, top: int = 3) -> list[dict]:
    if cv is None:
        return []
    out = []
    use_v32 = variant in ("v5", "v6", "v6.0")
    for against, recs in ((False, cv.evidence), (True, cv.counterevidence)):
        for r in recs:
            w = r32.record_weight(r, claim, against) if use_v32 else r3.record_weight(r, claim, against, variant)
            if w <= 0:
                continue
            out.append({"pmid": r.record_id.replace("PMID:", ""), "side": "against" if against else "for", "weight": round(w, 3),
                        "design": r3.record_design(r), "n": r.n_total, "comparison": r.comparison,
                        "effect": r.effect_class, "effect_reported": r.effect_reported, "context": r3.context_level(r),
                        "quote": r.quote[:240]})
    return sorted(out, key=lambda x: -x["weight"])[:top]


def _build_v6(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alts: Optional[dict] = None,
    unit: str = "",
    meta: Optional[dict] = None,
    pool: Optional[dict[str, float]] = None,
    *,
    implementation: Optional[dict] = None,
    experiment_text: str = "",
    saved_v5: Optional[dict] = None,
    novelty_v52: Optional[dict] = None,
) -> dict:
    """Build a Method v6.0 (`rules_v5`) analysis report dict."""
    m = meta or {}
    as_of = str(m.get("as_of") or "")
    alt_map = alts or {}
    c4, cvs4, alt_ver4, _, _ = r4.prepare_for_v4(
        card, ver_claims, alt_map, experiment_text=experiment_text, use_precision_diagnostic_for_null=True
    )
    cvs4_dedup, _ = r5.deduplicate_reviews_with_primary(cvs4)
    res = (
        r5.V5Result(**saved_v5)
        if isinstance(saved_v5, dict)
        else r5.evaluate(
            card,
            ver_claims,
            alt_map,
            implementation=implementation,
            as_of=as_of,
            experiment_text=experiment_text,
        )
    )
    by_id = {cv.id: cv for cv in cvs4_dedup}
    chain_rows = []
    for c in r3.chain(c4):
        linfo = res.links.get(c.id)
        if isinstance(linfo, (list, tuple)) and len(linfo) >= 5:
            s_val, f_val, a_val = round(float(linfo[0]), 3), round(float(linfo[3]), 3), round(float(linfo[4]), 3)
            has_data = (f_val + a_val) > 0
            level = (
                "unverified" if not has_data else
                "strong" if s_val >= 0.833 else
                "moderate" if s_val >= 0.65 else
                "weak" if s_val > 0.5 else
                "refuted" if s_val < 0.35 else "contested"
            )
        else:
            s_val, f_val, a_val, level = 0.5, 0.0, 0.0, "unverified"
        chain_rows.append({
            "id": c.id,
            "link": c.link or c.role,
            "claim": _claim_text(c),
            "level": level,
            "S": s_val,
            "F": f_val,
            "A": a_val,
            "required_for_balance": bool(getattr(c, "required_for_balance", False)),
            "hallmark": c.object.hallmark or c.subject.hallmark or "",
            "records": _records(by_id.get(c.id), c, "v6"),
        })

    why = []
    if res.gate != "pass":
        why.append(f"Filtered by the gate: {res.gate_reason or res.gate}. V is 0 whatever the other links.")
    cov_counts = list(res.coverage_counts) if isinstance(res.coverage_counts, (list, tuple)) and len(res.coverage_counts) >= 2 else [0, len(chain_rows)]
    cov_n, cov_tot = cov_counts[0], cov_counts[1]
    weakest = next((r for r in chain_rows if r["id"] == res.weakest), None)
    why.append(
        f"Evidence balance (chain_state) = {res.chain_state:.3f} (coverage {cov_n}/{cov_tot} places; "
        f"reviews deduplicated: {res.reviews_deduplicated})."
        + (
            f" Weakest link: {weakest['id']} ({weakest['link']}, {weakest['level']}, S = {weakest['S']}, "
            f"F = {weakest['F']} for, A = {weakest['A']} against)."
            if weakest else ""
        )
    )
    why.append(
        f"Experimental adequacy = {res.adequacy}"
        + (f" ({'; '.join(res.adequacy_reasons)})" if res.adequacy_reasons else "")
        + f"; operational feasibility = {res.feasibility:.3f} (tier {res.resource_tier})."
    )
    ti = res.trial_informativeness or {}
    groups = ti.get("groups") or []
    i_basis = ti.get("i_basis") or ("unassessed" if res.i_unassessed else "supported_alternatives")
    why.append(
        f"Informativeness I = {res.I:.3f} (basis: {i_basis}; headroom I = {res.headroom_I:.3f}): "
        f"{len(groups)} deduplicated competing group(s)"
        + (f"; strongest open competitor: {ti.get('strongest_open_competitor')}" if ti.get("strongest_open_competitor") else "")
        + "."
    )
    why.append(f"Scope W = {res.scope} (from supported links only).")
    if novelty_v52:
        why.append(
            f"Novelty N = {novelty_v52.get('novelty_label')} (score {novelty_v52.get('novelty_score')}, "
            f"total_gap = {novelty_v52.get('total_gap')})."
        )

    alt_rows = []
    for g in groups:
        alt_rows.append({
            "id": g.get("group_id") or ",".join(g.get("ids") or []),
            "a": round(float(g.get("a") or 0.0), 3),
            "d": round(float(g.get("d") or 0.0), 3),
            "level": g.get("discrimination") or ("eliminated" if (g.get("d") or 0) >= 1 else "weakened" if (g.get("d") or 0) > 0 else "unchanged"),
            "label": g.get("label") or "",
        })

    ck = res.checklist or {}
    open_threats = [
        o for o in (ck.get("items") or ck.get("open") or [])
        if (o.get("status") in ("violated", "unreported", "unclear")) or (o.get("verdict") in ("unchanged", "weakened"))
    ]

    improve = []
    if weakest and weakest["level"] in ("refuted", "contested", "unverified", "weak") and res.gate == "pass":
        improve.append({
            "action": f"Strengthen or clarify link {weakest['id']} ({weakest['link']}): currently {weakest['level']} "
                      f"(S = {weakest['S']}, F = {weakest['F']} / A = {weakest['A']}).",
            "V_if_done": None,
        })
    if res.adequacy in ("flawed", "indirect_animal", "indirect_human_proxy", "direct_partial") and res.adequacy_reasons:
        improve.append({
            "action": f"Raise experimental adequacy from {res.adequacy}: address {'; '.join(res.adequacy_reasons)}.",
            "V_if_done": None,
        })
    if res.headroom_I > res.I + 1e-6:
        improve.append({
            "action": ACTIONS["improve_experiment"]
                      + (f" Strongest open competitor: {ti.get('strongest_open_competitor')}." if ti.get("strongest_open_competitor") else ""),
            "V_if_done": None,
        })
    elif res.i_unassessed:
        improve.append({"action": ACTIONS["name_supported_alternatives"], "V_if_done": None})
    if open_threats:
        names = ", ".join(str(o.get("threat") or o.get("name") or o.get("id") or "?") for o in open_threats[:5])
        improve.append({
            "action": f"Address open methodological threats (worst domain risk: {res.worst_domain_risk}): {names}.",
            "V_if_done": None,
        })
    if not any((c.link or c.role) in ("delivery", "engagement", "pathway", "step", "effect") for c in r3.chain(c4)):
        improve.append({"action": ACTIONS["build_mechanism"], "V_if_done": None})

    flags = []
    if not any((c.link or c.role) in ("delivery", "engagement", "pathway", "step", "effect") for c in r3.chain(c4)):
        flags.append("build_mechanism")
    if res.i_unassessed:
        flags.append("name_supported_alternatives")
    if res.headroom_I > res.I + 1e-6:
        flags.append("improve_experiment")
    if open_threats:
        flags.append("threats_open")

    rank = None
    if pool:
        key_val = res.chain_state if res.gate == "pass" else -2.0
        vals = sorted(pool.values(), reverse=True)
        rank = {"place": 1 + sum(v > key_val for v in vals), "of": len(vals)}

    summary = {
        "method_version": res.method_version or METHOD_V5_VERSION,
        "V": res.V,
        "P": res.P,
        "W": res.scope,
        "I": res.I,
        "i_unassessed": res.i_unassessed,
        "i_basis": i_basis,
        "headroom_I": res.headroom_I,
        "chain_state": res.chain_state,
        "coverage": res.coverage,
        "coverage_counts": cov_counts,
        "adequacy": res.adequacy,
        "adequacy_reasons": list(res.adequacy_reasons),
        "feasibility": res.feasibility,
        "resource_tier": res.resource_tier,
        "worst_domain_risk": res.worst_domain_risk,
        "gate": res.gate,
        "gate_reason": res.gate_reason,
        "headroom_V": round(res.P * res.headroom_I, 6) if res.gate == "pass" else 0.0,
        "rank": rank,
    }
    if novelty_v52:
        summary["N"] = novelty_v52.get("novelty_label")
        summary["N_score"] = novelty_v52.get("novelty_score")

    return {
        "unit": unit or card.id,
        "variant": res.method_version or METHOD_V5_VERSION,
        "hypothesis": card.claim_plain,
        "summary": summary,
        "chain": chain_rows,
        "alternatives": alt_rows,
        "checklist": ck,
        "why": why,
        "improve": improve,
        "flags": flags,
        "limitations": LIMITATIONS,
        "provenance": {
            "as_of": m.get("as_of"),
            "config": m.get("config"),
            "models": m.get("families") or m.get("models"),
            "calls": m.get("calls"),
            "created": m.get("created"),
            "rules": f"rules_v5 ({res.method_version or METHOD_V5_VERSION})",
        },
    }


def build(card: HypothesisCard, ver_claims: list[ClaimVerification], alts: Optional[dict] = None, variant: str = "v3",
          unit: str = "", meta: Optional[dict] = None, pool: Optional[dict[str, float]] = None, *,
          implementation: Optional[dict] = None, experiment_text: str = "", saved_v5: Optional[dict] = None,
          novelty_v52: Optional[dict] = None) -> dict:
    """The report as a dict (the JSON form); `pool` places the hypothesis among others.

    Supports legacy `v3`/`v3.1` (`rules_v3`) as well as current Method `v6` / `v5` (`rules_v5`, `v6.0`).
    """
    if variant in ("v5", "v6", "v6.0"):
        return _build_v6(
            card, ver_claims, alts, unit=unit, meta=meta, pool=pool,
            implementation=implementation, experiment_text=experiment_text,
            saved_v5=saved_v5, novelty_v52=novelty_v52,
        )
    res = r3.evaluate(card, ver_claims, alts or {}, variant=variant)
    by_id = {cv.id: cv for cv in ver_claims}
    links = r3.chain(card)
    lw = lambda level: r3._lw(level, variant)
    chain_rows = []
    for c in links:
        level = res.links.get(c.id, "unverified")
        F, A = res.weights.get(c.id, [0.0, 0.0])
        chain_rows.append({"id": c.id, "link": c.link or c.role, "claim": _claim_text(c), "level": level, "S": round(lw(level), 3),
                           "F": F, "A": A, "hallmark": c.object.hallmark or c.subject.hallmark or "",
                           "records": _records(by_id.get(c.id), c, variant)})
    why = []
    if res.gate == "filtered":
        why.append(f"Filtered by the gate: {res.gate_reason}. V is 0 whatever the other links.")
    weakest = next((r for r in chain_rows if r["id"] == res.weakest), None)
    if weakest:
        why.append(f"P = {res.P} is the product over the chain; the weakest link is {weakest['id']} ({weakest['link']}, "
                   f"{weakest['level']}, S = {weakest['S']}): F = {weakest['F']} for, A = {weakest['A']} against.")
    basis = [r["id"] for r in chain_rows if r["level"] in ("weak", "moderate", "strong")]
    why.append(f"W = {res.W} (scope {res.scope}), from the supported links {', '.join(basis) or 'none'}; a scope that is only "
               "claimed, not supported, counts as local.")
    alt_rows = [{"id": k, **v} for k, v in res.alternatives.items()]
    supported = [a for a in alt_rows if a["a"] > 0]
    why.append(f"I = {res.I}: {len(supported)} of {len(alt_rows)} proposed alternatives have support; the stated experiment "
               f"cuts off {sum(1 for a in supported if a['d'] == 1)} and weakens {sum(1 for a in supported if a['d'] == 0.5)}.")
    improve = []
    if weakest and weakest["level"] in ("refuted", "contested", "unverified", "weak") and res.gate == "pass" and weakest["S"] > 0:
        new_P = res.P / weakest["S"] * lw("moderate")
        new_W = lv.weight("scope", "hallmark") if weakest["hallmark"] else res.W
        preclinical = variant == "v3.1" and weakest["link"] in r3.PRECLINICAL_LINKS
        what = ("two or three between-group animal or cell studies with a stated n and a clear effect" if preclinical else
                "about one between-group trial of 100-299 participants with a medium effect, or several smaller studies")
        improve.append({"action": f"Support link {weakest['id']} to the moderate level ({what})"
                                  + ("; it names a hallmark, so the scope would rise too" if new_W > res.W else ""),
                        "V_if_done": round(new_P * new_W * res.I, 5)})
    if res.headroom_V > res.V:
        improve.append({"action": ACTIONS["improve_experiment"], "V_if_done": res.headroom_V})
    for f in res.flags:
        if f in ACTIONS and f != "improve_experiment":
            improve.append({"action": ACTIONS[f], "V_if_done": None})
        elif f.endswith("_established_by_approval"):
            improve.append({"action": f"Link {f.split('_')[0]} is taken as established by an approved drug's mechanism; "
                                      "cite a pharmacology source if the claim goes beyond the approved action.", "V_if_done": None})
    rank = None
    if pool:
        vals = sorted(pool.values(), reverse=True)
        rank = {"place": 1 + sum(v > res.V for v in vals), "of": len(vals)}
    m = meta or {}
    return {"unit": unit or card.id, "variant": variant, "hypothesis": card.claim_plain,
            "summary": {"V": res.V, "P": res.P, "W": res.W, "I": res.I, "gate": res.gate, "headroom_V": res.headroom_V,
                        "rank": rank},
            "chain": chain_rows, "alternatives": alt_rows, "why": why, "improve": improve, "flags": res.flags,
            "limitations": LIMITATIONS,
            "provenance": {"as_of": m.get("as_of"), "config": m.get("config"), "models": m.get("families") or m.get("models"),
                           "calls": m.get("calls"), "created": m.get("created"), "rules": f"rules_v3 variant {variant}"}}


def markdown(rep: dict) -> str:
    s, out = rep["summary"], []
    out.append(f"# Analysis: {rep['unit']} (method {rep['variant']})\n")
    out.append(f"> {rep['hypothesis']}\n")
    out.append("## 1. Summary\n")
    rank = f"; place {s['rank']['place']} of {s['rank']['of']}" if s.get("rank") else ""
    if "chain_state" in s and "adequacy" in s:
        cov = s.get("coverage_counts") or []
        cov_txt = f" ({cov[0]}/{cov[1]} places)" if len(cov) >= 2 else ""
        n_txt = f"; N = {s['N']}" if s.get("N") else ""
        out.append(
            f"Balance = **{s['chain_state']:.3f}**{cov_txt}; I = **{s['I']:.3f}** (headroom {s['headroom_I']:.3f}); "
            f"adequacy = **{s['adequacy']}**; feasibility = **{s['feasibility']:.3f}** ({s.get('resource_tier', '?')}); "
            f"W = {s['W']}{n_txt}; gate: {s['gate']}{rank}.\n"
        )
    else:
        out.append(f"V = **{s['V']}** (P {s['P']} × W {s['W']} × I {s['I']}); gate: {s['gate']}; headroom V = {s['headroom_V']}{rank}.\n")
    out.append("## 2. Mechanism chain\n")
    out.append("| Link | Type | Claim | Level (S) | For / against | Main records |\n|---|---|---|---|---|---|")
    for r in rep["chain"]:
        recs = "; ".join(f"PMID {x['pmid']} {x['side']} w={x['weight']} ({x['design']}, n={x['n'] or '?'}, {x['effect']})"
                         for x in r["records"]) or "none"
        out.append(f"| {r['id']} | {r['link']} | {r['claim']} | {r['level']} ({r['S']}) | {r['F']} / {r['A']} | {recs} |")
    out.append("\n## 3. Why this score\n")
    out += [f"- {w}" for w in rep["why"]]
    if rep["alternatives"]:
        out.append("\n| Alternative | Support a | Cut off by the experiment d | Level |\n|---|---|---|---|")
        out += [f"| {a['id']} | {a['a']} | {a['d']} | {a['level']} |" for a in rep["alternatives"]]
    out.append("\n## 4. What to improve\n")
    out += [f"- {x['action']}" + (f" (V would be {x['V_if_done']})" if x["V_if_done"] is not None else "") for x in rep["improve"]] \
        or ["- Nothing the rules can point at: the hypothesis is limited by the strength of its links as they are."]
    out.append("\n## 5. Limitations\n")
    out += [f"- {x}" for x in rep["limitations"]]
    out.append("\n## 6. Provenance\n")
    out += [f"- {k}: {v}" for k, v in rep["provenance"].items() if v is not None]
    return "\n".join(out) + "\n"


def from_run(run: dict, variant: str = "auto") -> list[dict]:
    """Reports for every scored item of a saved run (pipeline run or `{unit: run}` calibration file).

    With `variant="auto"`, uses Method v6.0 (`rules_v5`) whenever items contain `"v5"` or
    `meta.method_version` starts with `"v5"`/`"v6"`, otherwise falls back to legacy `"v3"`.
    """
    runs = run if "items" not in run else {"": run}
    items = []
    has_v5 = False
    for unit, r in runs.items():
        meta = r.get("meta", {})
        if str(meta.get("method_version") or meta.get("method") or "").startswith(("v5", "v6")):
            has_v5 = True
        for it in r.get("items", []):
            if it.get("card") and it.get("verification") and ("v5" in it or "v3" in it):
                if "v5" in it:
                    has_v5 = True
                items.append((unit or it.get("id", ""), it, meta))

    eff_variant = "v6" if (variant == "auto" and has_v5) else ("v3" if variant == "auto" else variant)
    pool = {}
    built = []
    for unit, it, meta in items:
        card = HypothesisCard.model_validate(it["card"])
        claims = [ClaimVerification.model_validate(c) for c in it["verification"]["claims"]]
        alts = {k: ClaimVerification.model_validate(v) for k, v in (it.get("v3_alternatives") or {}).items()}
        impl = it.get("implementation_readiness")
        exp_txt = it.get("scoring_experiment_text") or it.get("text") or ""
        saved_v5 = it.get("evaluation_v5") or it.get("v5")
        nv52 = it.get("novelty_v52")
        built.append((unit, card, claims, alts, meta, impl, exp_txt, saved_v5, nv52))
        if eff_variant in ("v5", "v6", "v6.0"):
            if isinstance(saved_v5, dict):
                pool[unit] = float(saved_v5.get("chain_state", 0.0)) if saved_v5.get("gate") == "pass" else -2.0
            else:
                ev = r5.evaluate(card, claims, alts, implementation=impl, as_of=str(meta.get("as_of") or ""), experiment_text=exp_txt)
                pool[unit] = ev.chain_state if ev.gate == "pass" else -2.0
        else:
            pool[unit] = r3.evaluate(card, claims, alts, variant=eff_variant).V

    return [
        build(
            card, claims, alts, eff_variant, unit, meta, pool,
            implementation=impl, experiment_text=exp_txt, saved_v5=saved_v5, novelty_v52=nv52,
        )
        for unit, card, claims, alts, meta, impl, exp_txt, saved_v5, nv52 in built
    ]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run")
    ap.add_argument("--unit", default="")
    ap.add_argument("--variant", default="auto", choices=list(SUPPORTED_VARIANTS))
    ap.add_argument("--out", default=os.path.join(os.environ.get("KG_DIR", "/home/user/longevity-kg"), "hypotheses", "sources", "analysis"))
    a = ap.parse_args()
    reps = [r for r in from_run(json.loads(Path(a.run).read_text(encoding="utf-8")), a.variant) if not a.unit or r["unit"] == a.unit]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for r in reps:
        stem = f"{r['unit'] or 'hypothesis'}_{r['variant']}"
        (out / f"{stem}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / f"{stem}.md").write_text(markdown(r), encoding="utf-8")
        print(out / f"{stem}.md")


if __name__ == "__main__":
    main()
