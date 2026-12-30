"""Unified opt-in v6.2 candidate pipeline (`v62_candidate`): Layer 1 + Layer 2.

Strictly isolated from production `rules_v5.evaluate` (`legacy`, `identity_only`,
`participants`, `v62a`). Combines:
  - Layer 1 (structural topology, fields, strict exclusion gate):
    `record_topology.view`, `combined.assemble`, `field_state`, `exclusion.evaluate`.
    Preserves multi-registration records as one unit linked to all their studies,
    exact pairwise group relations (`overlap` / `disjoint` / `unknown`), explicit
    field states (`known` / `technical` / `unconfirmed` / `no_information` / `clue`
    / `conflict`), and strict refutation gating (explicit CI + margin or `unsafe_protocol`).
  - Layer 2 (smooth monotone axes & native interval ASPID):
    `smooth_v62` + `aspid.aggregate` with `(lo, hi)` intervals.
    Converts pairwise `unknown` overlap into exact independent-set / clique weight
    bounds `[lo, hi]` (preserving confirmed `disjoint(A, C)` even through an
    unknown bridge `B`), propagates `Vote.gaps` and unrecovered field states into
    `u_inputs` and interval widths, and outputs `(mu, [lo, hi], 4 sources of u)`.
"""
from __future__ import annotations

import copy
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard
from hyparena.normalization.group_topology import Statement
from hyparena.reading import implementation as impl_mod
from hyparena.scoring import combined, exclusion, field_state
from hyparena.scoring import aspid, rules_v3 as r3, rules_v32 as r32, rules_v4, smooth_v62, v3_extra
from hyparena.scoring.smooth_v62 import AxisEstimate, SmoothConfig, _clamp

POLICY = "v62_candidate"
VERSION = "v6.2-candidate"

_EXACT_CLIQUE_LIMIT = 24


@dataclass
class CandidateResult:
    """Unified output of the opt-in Layer 1 + Layer 2 v6.2 candidate pipeline."""
    policy_id: str = POLICY
    method_version: str = VERSION
    gate: str = "pass"
    gate_reason: str = ""
    warnings: list[str] = field(default_factory=list)
    chain_state: float = 0.0
    chain_state_covered: Optional[float] = None
    coverage: float = 0.0
    I: float = 0.0
    adequacy_score: float = 0.0
    adequacy_label: str = "direct"
    feasibility: float = 0.0
    scope_score: float = 0.0
    novelty_score: Optional[float] = None
    axes: dict[str, AxisEstimate] = field(default_factory=dict)
    uncertainty_summary: dict[str, float] = field(default_factory=dict)
    links: dict[str, dict[str, Any]] = field(default_factory=dict)
    layer1_summary: dict[str, Any] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _max_weight_clique(
    nodes: list[str],
    weights: Mapping[str, float],
    adj: Mapping[str, frozenset[str]],
) -> tuple[float, tuple[str, ...]]:
    """Exact maximum-weight clique via branch-and-bound (fast for typical n <= 24).

    Falls back to weight-ordered greedy clique only for unusually large dense graphs
    (n > _EXACT_CLIQUE_LIMIT).
    """
    active = [u for u in nodes if weights.get(u, 0.0) > 0.0]
    if not active:
        return 0.0, ()
    active.sort(key=lambda u: (-weights[u], u))

    if len(active) > _EXACT_CLIQUE_LIMIT:
        chosen: list[str] = []
        total = 0.0
        for u in active:
            if all(v in adj[u] for v in chosen):
                chosen.append(u)
                total += weights[u]
        return total, tuple(sorted(chosen))

    best_w = 0.0
    best_set: tuple[str, ...] = ()

    def _search(candidates: list[str], current_w: float, current: list[str]) -> None:
        nonlocal best_w, best_set
        if current_w > best_w + 1e-12:
            best_w = current_w
            best_set = tuple(sorted(current))
        if not candidates:
            return
        rem_sum = sum(weights[u] for u in candidates)
        if current_w + rem_sum <= best_w + 1e-12:
            return
        for idx, u in enumerate(candidates):
            if current_w + rem_sum <= best_w + 1e-12:
                break
            rem_sum -= weights[u]
            nxt = [v for v in candidates[idx + 1:] if v in adj[u]]
            current.append(u)
            _search(nxt, current_w + weights[u], current)
            current.pop()

    _search(active, 0.0, [])
    return best_w, best_set


def pairwise_weight_bounds(
    unit_weights: Mapping[str, dict[str, Any]],
    relations: Mapping[frozenset[str], str],
) -> dict[str, Any]:
    """Compute exact conservative (`disjoint`-only) and optimistic (non-`overlap`) weight bounds.

    - `lo`: maximum-weight clique on confirmed `disjoint` edges using per-unit `lo` weights.
      Guarantees confirmed `disjoint(A, C)` are BOTH kept even when bridged by unknown `B`
      (`G.2` / `K1`).
    - `hi`: maximum-weight clique on non-`overlap` (`disjoint` or `unknown`) edges using
      per-unit `hi` weights. Confirmed `overlap` pairs are NEVER summed.
    - `mu`: midpoint `(c_mu + o_mu) / 2` between conservative and optimistic totals on
      per-unit `mu` weights (`lo <= mu <= hi` always holds).
    - `u_overlap`: normalized overlap spread in `[0, 1]` driven by `unknown` pairs.
    """
    units = sorted(unit_weights.keys())
    if not units:
        return dict(
            mu=0.0,
            lo=0.0,
            hi=0.0,
            c_mu=0.0,
            o_mu=0.0,
            n_units=0,
            n_disjoint_max=0,
            u_overlap=0.0,
            conservative_units=(),
            optimistic_units=(),
        )

    disjoint_adj: dict[str, frozenset[str]] = {}
    non_overlap_adj: dict[str, frozenset[str]] = {}
    for u in units:
        d_nbrs = set()
        no_nbrs = set()
        for v in units:
            if u == v:
                continue
            rel = relations.get(frozenset((u, v)), "unknown")
            if rel == "disjoint":
                d_nbrs.add(v)
                no_nbrs.add(v)
            elif rel != "overlap":
                no_nbrs.add(v)
        disjoint_adj[u] = frozenset(d_nbrs)
        non_overlap_adj[u] = frozenset(no_nbrs)

    w_lo = {u: float(unit_weights[u]["lo"]) for u in units}
    w_mu = {u: float(unit_weights[u]["mu"]) for u in units}
    w_hi = {u: float(unit_weights[u]["hi"]) for u in units}

    sum_lo, lo_units = _max_weight_clique(units, w_lo, disjoint_adj)
    c_mu, c_units = _max_weight_clique(units, w_mu, disjoint_adj)
    o_mu, o_units = _max_weight_clique(units, w_mu, non_overlap_adj)
    sum_hi, hi_units = _max_weight_clique(units, w_hi, non_overlap_adj)

    sum_mu = (c_mu + o_mu) / 2.0
    sum_lo = min(sum_lo, sum_mu)
    sum_hi = max(sum_hi, sum_mu)
    u_overlap = ((o_mu - c_mu) / o_mu) if o_mu > 1e-12 else 0.0

    return dict(
        mu=sum_mu,
        lo=sum_lo,
        hi=sum_hi,
        c_mu=c_mu,
        o_mu=o_mu,
        n_units=len(units),
        n_disjoint_max=len(c_units),
        u_overlap=_clamp(u_overlap),
        conservative_units=c_units,
        optimistic_units=o_units,
    )


def _apply_layer1_modifiers(
    weight: dict[str, Any],
    *,
    states: tuple[field_state.FieldState, ...],
    gaps: tuple[str, ...],
    insufficient_precision: bool,
    is_d6_copy: bool,
) -> dict[str, Any]:
    """Fold Layer 1 `field_state`, `Vote.gaps`, `insufficient` precision, and D6 into `(mu, lo, hi, u)`."""
    mu = float(weight["mu"])
    lo = float(weight["lo"])
    hi = float(weight["hi"])
    u_crit = float(weight["u_criterion"])
    u_in = float(weight["u_inputs"])
    reasons = list(weight["reasons"])
    direct_exact = bool(weight["direct_exact"])

    # Incorporate unresolved field states & explicit Vote.gaps without defaulting to exact
    gap_set = set(gaps)
    has_unresolved_field = False
    for st in states:
        if st.state == "no_information" or st.field in gap_set:
            has_unresolved_field = True
            u_in = max(u_in, 0.45)
            reasons.append(f"gap:{st.field}")
        elif st.state in ("technical", "unconfirmed", "clue", "conflict"):
            has_unresolved_field = True
            u_in = max(u_in, 0.50)
            reasons.append(f"field:{st.label}")
    if has_unresolved_field:
        direct_exact = False
        # Ensure unresolved context/core fields visibly widen the conservative lower bound
        lo = min(lo, 0.5 * hi)
        mu = min(mu, (lo + hi) / 2.0)

    if insufficient_precision:
        # Symmetric precision weakening for both signs (I.1)
        lo *= 0.5
        mu *= 0.5
        u_crit = max(u_crit, 0.50)
        direct_exact = False
        reasons.append("insufficient_precision_mark")

    if is_d6_copy:
        # D6 copy is indirect (0.5x if not already discounted as related)
        if "related_adjacent" not in reasons:
            mu *= 0.5
            lo *= 0.5
            hi *= 0.5
            reasons.append("d6_indirect_copy")
        direct_exact = False

    return dict(
        mu=mu,
        lo=lo,
        hi=hi,
        direct_exact=direct_exact,
        u_criterion=u_crit,
        u_inputs=u_in,
        reasons=tuple(dict.fromkeys(reasons)),
    )


def _extract_claim_units(
    claim: Claim,
    assembly: combined.Assembly,
    fields_by_path: Mapping[str, tuple[field_state.FieldState, ...]],
    upstream_pmids: set[str],
    cfg: SmoothConfig,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[EvidenceRecord], list[EvidenceRecord]]:
    """Collect deduplicated per-unit smooth weights on `claim` from Layer 1 `assembly`.

    Respects every Layer 1 semantic refusal (`other_outcome`, `transfer_not_verified`,
    `sign_conflict`, `stage_filter`, `extraction_conflict`, `confirmed_overlap`,
    `lower_priority`, `unclear_overlap`, `reference`/`no_information`).
    Retains admitted votes, selection-stage `undecided` units (so pairwise bounds
    propagate to ASPID instead of stopping), and applicability-stage unrecovered
    rows (`technical`/`undecided`) with explicit `u_inputs` widening.
    """
    claim_votes = {v.path: v for v in assembly.votes if not v.place.startswith("alternatives[") and (
        v.path.endswith(f" -> {claim.id}") or _decision_claim_id(assembly, v.path) == claim.id
    )}

    # Collect eligible candidate readings per (side, unit)
    per_side: dict[str, dict[str, list[tuple[int, dict[str, Any], EvidenceRecord]]]] = {
        "evidence": defaultdict(list),
        "counterevidence": defaultdict(list),
    }

    for dec in assembly.decisions:
        if dec.claim_id != claim.id or dec.path.startswith("alternatives["):
            continue
        if dec.outcome in ("refused", "repeat", "silent", "reference"):
            continue
        # Only `vote`, `selection/undecided`, or `applicability/(technical|undecided)` proceed
        if dec.outcome not in ("vote", "undecided", "technical"):
            continue

        is_d6 = " -> " in dec.path
        side = dec.side
        if not side:
            if is_d6:
                side = "counterevidence"
            else:
                side = dec.path.rsplit(".", 1)[1].partition("[")[0]
        if side not in ("evidence", "counterevidence"):
            continue

        vote = claim_votes.get(dec.path)
        if vote is not None:
            rec = vote.record
            gaps = vote.gaps
        else:
            base_path = dec.path.split(" -> ")[0]
            rec = assembly.row(base_path)
            states_raw = fields_by_path.get(dec.path, ())
            recovered = {s.field: s.value for s in states_raw if s.origin == "recovered"}
            if recovered:
                rec = field_state.fill(rec, recovered)
            gaps = tuple(s.field for s in states_raw if s.state == "no_information")

        states = fields_by_path.get(dec.path, ())
        against = side == "counterevidence"
        w = smooth_v62.record_weight_smooth(rec, claim, against, cfg, upstream_pmids=upstream_pmids)
        if w["hi"] <= 0.0:
            continue
        w = _apply_layer1_modifiers(
            w,
            states=states,
            gaps=gaps,
            insufficient_precision=(dec.unit in assembly.insufficient),
            is_d6_copy=is_d6,
        )
        # Prefer admitted votes (rank 0) over selection undecided (rank 1) over unrecovered applicability (rank 2)
        rank = 0 if dec.outcome == "vote" else 1 if dec.stage == "selection" else 2
        per_side[side][dec.unit].append((rank, w, rec))

    # Pick one canonical weight per unit per side (never double-count same unit)
    f_units: dict[str, dict[str, Any]] = {}
    a_units: dict[str, dict[str, Any]] = {}
    direct_plus: list[EvidenceRecord] = []
    direct_minus: list[EvidenceRecord] = []

    for side, target, direct_out in (
        ("evidence", f_units, direct_plus),
        ("counterevidence", a_units, direct_minus),
    ):
        for unit, rows in per_side[side].items():
            rows.sort(key=lambda item: (item[0], -item[1]["mu"]))
            _, best_w, best_rec = rows[0]
            target[unit] = best_w
            if best_w["direct_exact"]:
                direct_out.append(best_rec)

    return f_units, a_units, direct_plus, direct_minus


def _decision_claim_id(assembly: combined.Assembly, path: str) -> str:
    for d in assembly.decisions:
        if d.path == path:
            return d.claim_id
    return ""


def _claim_state_bounds(
    f_units: Mapping[str, dict[str, Any]],
    a_units: Mapping[str, dict[str, Any]],
    relations: Mapping[frozenset[str], str],
    cfg: SmoothConfig,
) -> dict[str, Any]:
    """Combine `F` and `A` pairwise bounds into `(s_mu, s_lo, s_hi, conflict, u_disp)`."""
    has_obs = bool(f_units or a_units)
    if not has_obs:
        return dict(
            covered=False,
            f_bounds=pairwise_weight_bounds({}, relations),
            a_bounds=pairwise_weight_bounds({}, relations),
            s_mu=cfg.slot_prior,
            s_lo=_clamp(cfg.slot_prior - cfg.uncovered_half_width, -1.0, 1.0),
            s_hi=_clamp(cfg.slot_prior + cfg.uncovered_half_width, -1.0, 1.0),
            conflict=0.0,
            u_disp=0.0,
            cross_side_overlap=False,
        )

    f_bounds = pairwise_weight_bounds(f_units, relations)
    a_bounds = pairwise_weight_bounds(a_units, relations)

    # Check cross-side confirmed overlap (e.g. equal-priority overlapping opposite-sign analyses)
    cross_overlap_f = {
        u for u in f_units
        if any(relations.get(frozenset((u, v))) == "overlap" or u == v for v in a_units)
    }
    cross_overlap_a = {
        v for v in a_units
        if any(relations.get(frozenset((u, v))) == "overlap" or u == v for u in f_units)
    }
    has_cross_overlap = bool(cross_overlap_f or cross_overlap_a)

    if has_cross_overlap:
        f_no_cross = pairwise_weight_bounds(
            {u: w for u, w in f_units.items() if u not in cross_overlap_f},
            relations,
        )
        a_no_cross = pairwise_weight_bounds(
            {v: w for v, w in a_units.items() if v not in cross_overlap_a},
            relations,
        )
        s_lo = 2.0 * r32.link_point(f_no_cross["lo"], a_bounds["hi"]) - 1.0
        s_hi = 2.0 * r32.link_point(f_bounds["hi"], a_no_cross["lo"]) - 1.0
    else:
        s_lo = 2.0 * r32.link_point(f_bounds["lo"], a_bounds["hi"]) - 1.0
        s_hi = 2.0 * r32.link_point(f_bounds["hi"], a_bounds["lo"]) - 1.0

    s_mu = 2.0 * r32.link_point(f_bounds["mu"], a_bounds["mu"]) - 1.0
    s_lo = min(s_lo, s_mu)
    s_hi = max(s_hi, s_mu)

    conflict = (
        2.0 * min(f_bounds["mu"], a_bounds["mu"]) / (f_bounds["mu"] + a_bounds["mu"])
        if (f_bounds["mu"] > 0.0 and a_bounds["mu"] > 0.0)
        else 0.0
    )
    if conflict > 0.0:
        s_lo = _clamp(s_lo - 0.25 * conflict, -1.0, 1.0)
        s_hi = _clamp(s_hi + 0.25 * conflict, -1.0, 1.0)

    u_disp = max(
        conflict,
        f_bounds["u_overlap"],
        a_bounds["u_overlap"],
        0.50 if has_cross_overlap else 0.0,
    )
    return dict(
        covered=True,
        f_bounds=f_bounds,
        a_bounds=a_bounds,
        s_mu=s_mu,
        s_lo=s_lo,
        s_hi=s_hi,
        conflict=conflict,
        u_disp=_clamp(u_disp),
        cross_side_overlap=has_cross_overlap,
    )


def evaluate_candidate(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    *,
    implementation: Optional[dict] = None,
    as_of: str = "",
    experiment_text: str = "",
    novelty_estimate: Optional[AxisEstimate] = None,
    participant_plan: Optional[dict] = None,
    statements: Iterable[Statement] = (),
    precision: Optional[dict] = None,
    readings: Optional[dict] = None,
    criticality: Optional[dict] = None,
    margins: Optional[dict] = None,
    estimates: Optional[dict] = None,
    necessity: Optional[dict] = None,
    cfg: SmoothConfig = SmoothConfig(),
) -> CandidateResult:
    """Evaluate one hypothesis under the unified opt-in Layer 1 + Layer 2 candidate."""
    c_copy = copy.deepcopy(card)
    exp_txt = experiment_text or c_copy.decisive_experiment.span or ""
    impl_eff = impl_mod.apply_pilot_placeholder_guard(implementation, exp_txt)
    ver_list = list(ver_claims)

    # 1. Layer 1 structural assembly (identity, pairwise group topology, field states, D6 routing)
    assembly = combined.assemble(
        c_copy,
        ver_list,
        alt_verifications,
        participant_plan=participant_plan,
        statements=statements,
        precision=precision,
        readings=readings,
        criticality=criticality,
    )
    relations = {frozenset((r.a, r.b)): r.state for r in assembly.view.topology.relations}
    fields_by_path = {f.path: f.states for f in assembly.fields}

    gate = "pass"
    gate_reason = ""
    warnings: list[str] = []

    # 2. Safety gate (Class C, J14 — independent of evidence exclusion)
    sys_name = str(c_copy.decisive_experiment.system or "").lower()
    ex_vivo = v3_extra.is_human_ex_vivo(c_copy, impl_eff)
    s_flags = v3_extra.collect_safety_flags(c_copy, impl_eff)
    if sys_name == "human" and not ex_vivo and "irreversible_no_ltfu" in s_flags:
        gate = "filtered"
        gate_reason = "unsafe_protocol"

    # 3. Layer 2 per-claim smooth evaluation fed by Layer 1 topology & field states
    chain_claims = [cl for cl in c_copy.claims if not rules_v4._is_pure_background(cl)]
    bg_claims = [cl for cl in c_copy.claims if rules_v4._is_pure_background(cl)]
    cv_by_id = {cv.id: cv for cv in ver_list}
    upstream_pmids = {
        r.record_id
        for cl in chain_claims
        if cl.role != "outcome" and cl.link != "outcome"
        for cv in [cv_by_id.get(cl.id)]
        if cv is not None
        for r in (cv.evidence + cv.counterevidence)
    }

    covered_mus: list[float] = []
    slot_mus: list[float] = []
    slot_los: list[float] = []
    slot_his: list[float] = []
    chain_u_crit = 0.0
    chain_u_in = 0.0
    chain_u_disp = 0.0
    chain_reasons: list[str] = []
    scope_candidates_mu: list[float] = []
    scope_candidates_lo: list[float] = []
    scope_candidates_hi: list[float] = []
    links_out: dict[str, dict[str, Any]] = {}
    balance_for_exclusion: dict[str, dict[str, str]] = {}
    direct_by_claim: dict[str, tuple[list[EvidenceRecord], list[EvidenceRecord]]] = {}

    for cl in [*bg_claims, *chain_claims]:
        is_bg = rules_v4._is_pure_background(cl)
        f_units, a_units, d_plus, d_minus = _extract_claim_units(
            cl, assembly, fields_by_path, upstream_pmids, cfg
        )
        direct_by_claim[cl.id] = (d_plus, d_minus)
        bounds = _claim_state_bounds(f_units, a_units, relations, cfg)
        f_b, a_b = bounds["f_bounds"], bounds["a_bounds"]
        balance_for_exclusion[cl.id] = {
            "plus": f"{f_b['mu']:.6f}",
            "minus": f"{a_b['mu']:.6f}",
            "source_ref": "v62_candidate:smooth_balance",
        }

        u_crit_cl = max((w["u_criterion"] for w in (*f_units.values(), *a_units.values())), default=0.0)
        u_in_cl = max((w["u_inputs"] for w in (*f_units.values(), *a_units.values())), default=0.0)
        rsn_cl: list[str] = []
        for w in (*f_units.values(), *a_units.values()):
            rsn_cl.extend(w["reasons"])
        if bounds["conflict"] > 0.0:
            rsn_cl.append(f"conflict:{cl.id}")
        if f_b["u_overlap"] > 0.0 or a_b["u_overlap"] > 0.0:
            rsn_cl.append(f"overlap_uncertainty:{cl.id}")
        if bounds["cross_side_overlap"]:
            rsn_cl.append(f"cross_side_overlap:{cl.id}")

        links_out[cl.id] = dict(
            is_background=is_bg,
            covered=bounds["covered"],
            F=round(f_b["mu"], 4),
            F_lo=round(f_b["lo"], 4),
            F_hi=round(f_b["hi"], 4),
            A=round(a_b["mu"], 4),
            A_lo=round(a_b["lo"], 4),
            A_hi=round(a_b["hi"], 4),
            state=round(bounds["s_mu"], 4),
            state_lo=round(bounds["s_lo"], 4),
            state_hi=round(bounds["s_hi"], 4),
            conflict=round(bounds["conflict"], 4),
            u_overlap=round(max(f_b["u_overlap"], a_b["u_overlap"]), 4),
            n_units_plus=f_b["n_units"],
            n_units_minus=a_b["n_units"],
        )

        if not is_bg:
            slot_mus.append(bounds["s_mu"])
            slot_los.append(bounds["s_lo"])
            slot_his.append(bounds["s_hi"])
            if bounds["covered"]:
                covered_mus.append(bounds["s_mu"])
            chain_u_crit = max(chain_u_crit, u_crit_cl)
            chain_u_in = max(chain_u_in, u_in_cl)
            chain_u_disp = max(chain_u_disp, bounds["u_disp"])
            chain_reasons.extend(rsn_cl)

            has_hallmark = bool(getattr(cl.object, "hallmark", None) or getattr(cl.subject, "hallmark", None))
            is_mech = (cl.link in r3.PRECLINICAL_LINKS) or (cl.role == "mechanism")
            if has_hallmark or is_mech:
                mult = 1.0 if has_hallmark else 0.5
                scope_candidates_mu.append(mult * max(0.0, bounds["s_mu"]))
                scope_candidates_lo.append(mult * max(0.0, bounds["s_lo"]))
                scope_candidates_hi.append(mult * max(0.0, bounds["s_hi"]))

    # 4. Layer 1 strict exclusion evaluation (margins + estimates + necessity + balance warnings)
    excl = exclusion.evaluate(
        c_copy,
        assembly,
        margins=margins,
        estimates=estimates,
        necessity=necessity,
        balance=balance_for_exclusion,
    )
    for cr in excl.claims:
        for w_name in cr.warnings:
            warnings.append(f"{w_name}:{cr.claim_id}")
        if cr.blocked_by_direct_plus:
            warnings.append(f"blocked_by_direct_plus:{cr.claim_id}")
            max_plus_n = max((n or 0 for _, n in cr.blocking), default=0)
            max_minus_n = max((n or 0 for _, n in cr.refuting), default=0)
            if max_minus_n > 0 and max_plus_n < cfg.weak_block_n_ratio * max_minus_n:
                warnings.append(f"weak_direct_plus_block:{cr.claim_id}")
                chain_u_disp = max(chain_u_disp, 0.80)
        if cr.outcome == "excluded" and gate == "pass":
            gate = "filtered"
            gate_reason = "refuted_background" if cr.role == "background" else "refuted_chain"
        elif cr.outcome == "undecided" and cr.questions:
            warnings.append(f"exclusion_undecided:{cr.claim_id}")

    # Optional fallback explicit CI + cfg.delta gate when external margins/estimates are not provided
    if gate == "pass" and cfg.delta is not None and not margins and not estimates:
        nec_map = necessity or {}
        for cl in [*bg_claims, *chain_claims]:
            is_bg = rules_v4._is_pure_background(cl)
            bg_ok = (not is_bg) or (
                cl.id in nec_map and getattr(nec_map[cl.id], "state", None) == "necessary"
                or (isinstance(nec_map.get(cl.id), dict) and nec_map[cl.id].get("state") == "necessary")
            )
            if not bg_ok:
                continue
            d_plus, d_minus = direct_by_claim[cl.id]
            refuting = [r for r in d_minus if smooth_v62._explicit_ci_refutes(r, cfg)]
            blocking = [
                r for r in d_plus
                if r3.record_design(r) in r3.TOP_DESIGNS and r.comparison == "between_groups"
            ]
            if refuting:
                if blocking:
                    warnings.append(f"blocked_by_direct_plus:{cl.id}")
                else:
                    gate = "filtered"
                    gate_reason = "refuted_background" if is_bg else "refuted_chain"
                    break

    # 5. Aggregate axes + 4 uncertainty sources
    coverage = round(len(covered_mus) / len(chain_claims), 4) if chain_claims else 0.0
    cs_mu = round(sum(slot_mus) / len(slot_mus), 4) if slot_mus else 0.0
    cs_lo = round(sum(slot_los) / len(slot_los), 4) if slot_los else -0.5
    cs_hi = round(sum(slot_his) / len(slot_his), 4) if slot_his else 0.5
    cs_cov = round(sum(covered_mus) / len(covered_mus), 4) if covered_mus else None
    chain_u_search = round(1.0 - coverage, 4)

    chain_axis = AxisEstimate(
        mu=cs_mu,
        lo=cs_lo,
        hi=cs_hi,
        u_criterion=round(chain_u_crit, 4),
        u_search=chain_u_search,
        u_inputs=round(chain_u_in, 4),
        u_dispersion=round(chain_u_disp, 4),
        reasons=tuple(dict.fromkeys(chain_reasons)),
    )
    scope_axis = AxisEstimate(
        mu=round(max(scope_candidates_mu, default=0.0), 4),
        lo=round(max(scope_candidates_lo, default=0.0), 4),
        hi=round(max(scope_candidates_hi, default=0.0), 4),
        u_search=chain_u_search,
    )
    i_axis = smooth_v62._smooth_informativeness(c_copy, alt_verifications, impl_eff, cfg)
    adq_axis, adq_label = smooth_v62._smooth_adequacy(c_copy, impl_eff, exp_txt, cfg)
    feas_axis = smooth_v62._smooth_feasibility(c_copy, as_of, impl_eff, exp_txt, cfg)
    nov_axis = novelty_estimate if novelty_estimate is not None else AxisEstimate(
        mu=0.5, lo=0.0, hi=1.0, u_search=1.0, reasons=("novelty_unknown",)
    )

    axes = {
        "chain_state": chain_axis,
        "I": i_axis,
        "adequacy": adq_axis,
        "feasibility": feas_axis,
        "W": scope_axis,
        "N": nov_axis,
    }
    uncertainty_summary = {
        "u_criterion": round(max(a.u_criterion for a in axes.values()), 4),
        "u_search": round(max(a.u_search for a in axes.values()), 4),
        "u_inputs": round(max(a.u_inputs for a in axes.values()), 4),
        "u_dispersion": round(max(a.u_dispersion for a in axes.values()), 4),
    }

    layer1_summary = {
        "n_units": len(assembly.view.topology.index.units),
        "n_votes": len(assembly.votes),
        "n_undecided": len(assembly.undecided),
        "n_technical": len(assembly.technical),
        "n_unattested": len(assembly.unattested),
        "n_multi_study_units": sum(1 for u in assembly.view.topology.index.units if len(u.study_ids) > 1),
        "exclusion_claims": [
            {
                "claim_id": c.claim_id,
                "role": c.role,
                "refutation": c.refutation,
                "outcome": c.outcome,
                "questions": list(c.questions),
                "blocked": c.blocked_by_direct_plus,
                "warnings": list(c.warnings),
            }
            for c in excl.claims
        ],
    }

    return CandidateResult(
        gate=gate,
        gate_reason=gate_reason,
        warnings=list(dict.fromkeys(warnings)),
        chain_state=chain_axis.mu,
        chain_state_covered=cs_cov,
        coverage=coverage,
        I=i_axis.mu,
        adequacy_score=adq_axis.mu,
        adequacy_label=adq_label,
        feasibility=feas_axis.mu,
        scope_score=scope_axis.mu,
        novelty_score=novelty_estimate.mu if novelty_estimate is not None else None,
        axes=axes,
        uncertainty_summary=uncertainty_summary,
        links=links_out,
        layer1_summary=layer1_summary,
        config=asdict(cfg),
    )


def rank_candidate(
    results: Mapping[str, CandidateResult],
    profile: str,
    *,
    K: int = 2000,
    seed: int = 0,
    k_top: int = 5,
) -> Optional[aspid.AggregationResult]:
    """Rank `CandidateResult` objects using native `(lo, hi)` interval sampling in `aspid.aggregate`."""
    tiers = smooth_v62._SMOOTH_PROFILE_TIERS[profile]
    ids = [ind for tier in tiers for ind in tier]
    prof = aspid.Profile(name=f"candidate_{profile}", version=VERSION, tiers=tiers)
    vals: dict[str, dict[str, object]] = {}
    for unit, res in results.items():
        if res.gate != "pass":
            continue
        vals[unit] = {ind: res.axes[ind].as_interval() for ind in ids}
    if not vals:
        return None
    return aspid.aggregate(vals, [smooth_v62._SMOOTH_SPECS[ind] for ind in ids], prof, K=K, seed=seed, k_top=k_top)
