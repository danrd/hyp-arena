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
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from hyparena.alternatives import alternatives_v3
from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard
from hyparena.normalization import record_links
from hyparena.normalization.group_topology import Statement
from hyparena.reading import effect_class, implementation as impl_mod
from hyparena.scoring import combined, exclusion, field_state
from hyparena.scoring import aspid, participants, rules_v3 as r3, rules_v32 as r32, rules_v4, smooth_v62, v3_extra
from hyparena.scoring.smooth_v62 import AxisEstimate, SmoothConfig, _clamp

POLICY = "v62_candidate"
VERSION = "v6.2-candidate"

_EXACT_CLIQUE_LIMIT = 24
_RATIO_SCALES = frozenset({"or", "hr", "rr", "ratio"})
_CHINN_FACTOR = math.pi / math.sqrt(3.0)          # Chinn (2000): ln(OR) = d * pi / sqrt(3); d=0.35 -> OR=1.89
_GRADE_RATIO_SLOPE = math.log(1.33) / 0.35        # GRADE appreciable RR/HR=1.33 anchored at d=0.35 (effect_class.RISK_RATIO)
_SEM_RE = re.compile(r"\b(?:SEM|S\.E\.M\.|standard\s+errors?)\b", re.I)
_SD_RE = re.compile(r"\b(?:SD|S\.D\.|standard\s+deviations?)\b", re.I)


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
    sensitivity: dict[str, Any] = field(default_factory=dict)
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
    *,
    indirect_cap: Optional[float] = None,
) -> dict[str, Any]:
    """Compute exact conservative (`disjoint`-only) and optimistic (non-`overlap`) weight bounds.

    - `lo`: maximum-weight clique on confirmed `disjoint` edges using per-unit `lo` weights.
      Guarantees confirmed `disjoint(A, C)` are BOTH kept even when bridged by unknown `B`
      (`G.2` / `K1`).
    - `hi`: maximum-weight clique on non-`overlap` (`disjoint` or `unknown`) edges using
      per-unit `hi` weights. Confirmed `overlap` pairs are NEVER summed.
    - `mu`: midpoint `(c_mu + o_mu) / 2` between conservative and optimistic totals on
      per-unit `mu` weights (`lo <= mu <= hi` always holds).
    - `indirect_cap` (`S9`): caps incremental weight contributed by indirect (`related`/D6)
      units above direct units on one side of a claim.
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
            indirect_capped=False,
            conservative_units=(),
            optimistic_units=(),
        )

    def _raw_bounds(sub_units: list[str]) -> tuple[float, float, float, float, tuple[str, ...], tuple[str, ...]]:
        if not sub_units:
            return 0.0, 0.0, 0.0, 0.0, (), ()
        disjoint_adj: dict[str, frozenset[str]] = {}
        non_overlap_adj: dict[str, frozenset[str]] = {}
        for u in sub_units:
            d_nbrs = set()
            no_nbrs = set()
            for v in sub_units:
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

        w_lo = {u: float(unit_weights[u]["lo"]) for u in sub_units}
        w_mu = {u: float(unit_weights[u]["mu"]) for u in sub_units}
        w_hi = {u: float(unit_weights[u]["hi"]) for u in sub_units}

        s_lo, _ = _max_weight_clique(sub_units, w_lo, disjoint_adj)
        c_m, c_u = _max_weight_clique(sub_units, w_mu, disjoint_adj)
        o_m, o_u = _max_weight_clique(sub_units, w_mu, non_overlap_adj)
        s_hi, _ = _max_weight_clique(sub_units, w_hi, non_overlap_adj)
        return s_lo, c_m, o_m, s_hi, c_u, o_u

    sum_lo, c_mu, o_mu, sum_hi, c_units, o_units = _raw_bounds(units)
    indirect_capped = False
    if indirect_cap is not None and any(unit_weights[u].get("is_indirect") for u in units):
        cap = max(0.0, float(indirect_cap))
        direct_units = [u for u in units if not unit_weights[u].get("is_indirect")]
        d_lo, d_c_mu, d_o_mu, d_hi, _, _ = _raw_bounds(direct_units)
        inc_lo = max(0.0, sum_lo - d_lo)
        inc_c = max(0.0, c_mu - d_c_mu)
        inc_o = max(0.0, o_mu - d_o_mu)
        inc_hi = max(0.0, sum_hi - d_hi)
        if inc_hi > cap + 1e-9 or inc_o > cap + 1e-9:
            indirect_capped = True
        sum_lo = d_lo + min(inc_lo, cap)
        c_mu = d_c_mu + min(inc_c, cap)
        o_mu = d_o_mu + min(inc_o, cap)
        sum_hi = d_hi + min(inc_hi, cap)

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
        indirect_capped=indirect_capped,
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

    is_indirect = bool(is_d6_copy or "related_adjacent" in reasons)
    return dict(
        mu=mu,
        lo=lo,
        hi=hi,
        direct_exact=direct_exact,
        is_indirect=is_indirect,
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
    *,
    is_alternative: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[EvidenceRecord], list[EvidenceRecord]]:
    """Collect deduplicated per-unit smooth weights on `claim` (or alternative) from Layer 1 `assembly`.

    Respects every Layer 1 semantic refusal (`other_outcome`, `transfer_not_verified`,
    `sign_conflict`, `stage_filter`, `extraction_conflict`, `confirmed_overlap`,
    `lower_priority`, `unclear_overlap`, `reference`/`no_information`).
    Retains admitted votes, selection-stage `undecided` units (so pairwise bounds
    propagate to ASPID instead of stopping), and applicability-stage unrecovered
    rows (`technical`/`undecided`) with explicit `u_inputs` widening.
    """
    alt_prefix = f"alternatives[{claim.id}]."
    if is_alternative:
        claim_votes = {v.path: v for v in assembly.votes if v.path.startswith(alt_prefix)}
    else:
        claim_votes = {v.path: v for v in assembly.votes if not v.place.startswith("alternatives[") and (
            v.path.endswith(f" -> {claim.id}") or _decision_claim_id(assembly, v.path) == claim.id
        )}

    # Collect eligible candidate readings per (side, unit)
    per_side: dict[str, dict[str, list[tuple[int, dict[str, Any], EvidenceRecord]]]] = {
        "evidence": defaultdict(list),
        "counterevidence": defaultdict(list),
    }

    for dec in assembly.decisions:
        if is_alternative:
            if not dec.path.startswith(alt_prefix):
                continue
        else:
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


def _resolve_candidate_claim_exclusion(
    cr: exclusion.ClaimResult,
    claim_findings: list[exclusion.Finding],
    cfg: SmoothConfig,
) -> tuple[str, bool, list[str]]:
    """Apply Daniil's 31.12 gate policy on top of `exclusion.ClaimResult` without mutating `exclusion.py`:

    - 3a (no null pooling): multiple non-excluding nulls never pool to exclude (`not_excluded`).
    - 3c (asymmetric `gap_role`): a direct positive with a confirmed non-essential gap CAN block
      exclusion; a direct negative with a gap NEVER excludes.
    - 3b (`multiple_study_ids`): conservative default (`allow_multi_study_in_gate=False`) does
      not exclude on a multi-NCT record alone; can be flipped if explicitly enabled.
    Returns `(resolved_outcome, blocked_flag, extra_warnings)`.
    """
    extra: list[str] = []
    qset = set(cr.questions)
    plus_direct = [f for f in claim_findings if f.direct and f.side == "evidence"]
    minus_excludes = [f for f in claim_findings if f.direct and f.side == "counterevidence" and f.precision == "excludes"]

    # 3b/3c: a direct positive with only non-essential `gap_role` (or allowed `multiple_study_ids`) blocks exclusion
    allowed_plus_q = {"gap_role"} | ({"multiple_study_ids"} if cfg.allow_multi_study_in_gate else set())
    clean_plus = [f for f in plus_direct if not f.questions or (cfg.allow_multi_study_in_gate and set(f.questions) == {"multiple_study_ids"})]
    gap_blocking_plus = [f for f in plus_direct if f.gaps and set(f.questions) <= allowed_plus_q]
    if clean_plus or gap_blocking_plus:
        has_refuting = bool(minus_excludes)
        if gap_blocking_plus and not clean_plus and has_refuting:
            extra.append(f"blocked_by_direct_plus_with_gap:{cr.claim_id}")
        return "not_excluded", bool(cr.blocked_by_direct_plus or (has_refuting and (bool(clean_plus) or bool(gap_blocking_plus)))), extra

    # 3a: never pool weak nulls to exclude
    if cr.outcome == "undecided" and qset == {"null_pooling"}:
        extra.append(f"null_pooling_disabled:{cr.claim_id}")
        return "not_excluded", False, extra

    # 3c: a direct negative with a non-essential gap cannot exclude
    if cr.outcome == "undecided" and qset <= {"gap_role", "null_pooling"}:
        if any(f.gaps for f in minus_excludes):
            extra.append(f"refutation_with_gap_not_excluded:{cr.claim_id}")
        return "not_excluded", False, extra

    # 3b: multi-study record (`multiple_study_ids`)
    if cr.outcome == "undecided" and qset == {"multiple_study_ids"}:
        if cfg.allow_multi_study_in_gate and any(set(f.questions) == {"multiple_study_ids"} for f in minus_excludes):
            extra.append(f"multi_study_excluded:{cr.claim_id}")
            return "excluded", False, extra
        extra.append(f"multi_study_not_excluded:{cr.claim_id}")
        return "not_excluded", False, extra

    return cr.outcome, cr.blocked_by_direct_plus, extra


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

    f_bounds = pairwise_weight_bounds(f_units, relations, indirect_cap=cfg.indirect_side_cap)
    a_bounds = pairwise_weight_bounds(a_units, relations, indirect_cap=cfg.indirect_side_cap)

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
            indirect_cap=cfg.indirect_side_cap,
        )
        a_no_cross = pairwise_weight_bounds(
            {v: w for v, w in a_units.items() if v not in cross_overlap_a},
            relations,
            indirect_cap=cfg.indirect_side_cap,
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


def _candidate_informativeness(
    card: HypothesisCard,
    assembly: combined.Assembly,
    fields_by_path: Mapping[str, tuple[field_state.FieldState, ...]],
    relations: Mapping[frozenset[str], str],
    alt_verifications: Optional[dict[str, ClaimVerification]],
    impl_eff: Optional[dict],
    cfg: SmoothConfig,
) -> AxisEstimate:
    """Layer 1 + Layer 2 trial informativeness `I` using `assembly` topology and `field_state`."""
    sys_name = str(card.decisive_experiment.system or "unknown").lower()
    mech_ctx = sys_name not in ("human", "unknown") or v3_extra.is_human_ex_vivo(card, impl_eff)
    raw_alts = [
        alt for alt in (card.proposed_alternatives or [])
        if not alternatives_v3.is_methodological(alt)
    ]
    if not raw_alts:
        return AxisEstimate(mu=0.5, lo=0.0, hi=1.0, u_search=1.0, reasons=("no_alternatives_proposed",))

    groups = alternatives_v3.deduplicate_alternatives(
        raw_alts,
        alt_verifications,
        dedup=True,
        exclude_methodological=False,
        mechanistic_context=mech_ctx,
    )
    if not groups:
        return AxisEstimate(mu=0.5, lo=0.0, hi=1.0, u_search=1.0, reasons=("no_alternatives_proposed",))

    n_supported = 0
    active = []
    u_crit = 0.0
    u_in = 0.0
    u_disp = 0.0
    reasons: list[str] = []

    for g in groups:
        a_mu = a_lo = a_hi = 0.0
        for aid in g.get("ids") or [g["id"]]:
            if not alt_verifications or aid not in alt_verifications:
                continue
            alt_obj = next((x for x in raw_alts if x.id == aid), None)
            if alt_obj is None:
                continue
            a_claim = Claim(
                id=aid,
                subject=alt_obj.subject,
                relation=alt_obj.relation,
                object=alt_obj.object,
                qualifiers=alt_obj.qualifiers,
                role="premise",
                source_span="",
            )
            f_u, a_u, _, _ = _extract_claim_units(
                a_claim, assembly, fields_by_path, set(), cfg, is_alternative=True
            )
            if not (f_u or a_u):
                continue
            b = _claim_state_bounds(f_u, a_u, relations, cfg)
            a_mu = max(a_mu, max(0.0, b["s_mu"]))
            a_lo = max(a_lo, max(0.0, b["s_lo"]))
            a_hi = max(a_hi, max(0.0, b["s_hi"]))
            u_crit = max(u_crit, *(w["u_criterion"] for w in (*f_u.values(), *a_u.values())))
            u_in = max(u_in, *(w["u_inputs"] for w in (*f_u.values(), *a_u.values())))
            u_disp = max(u_disp, b["u_disp"])
            if b["f_bounds"]["u_overlap"] > 0.0 or b["a_bounds"]["u_overlap"] > 0.0:
                reasons.append(f"alt_overlap_uncertainty:{aid}")
            for w in (*f_u.values(), *a_u.values()):
                reasons.extend(w["reasons"])

        if a_hi > 0.0:
            n_supported += 1
        active.append({
            **g,
            "a": max(a_mu, cfg.alt_prior_a),
            "a_lo": max(a_lo, cfg.alt_prior_a),
            "a_hi": max(a_hi, cfg.alt_prior_a),
        })

    closed_or_weak = sorted(
        [g for g in active if g["d"] > 0.0],
        key=lambda g: (-g["a"], g["d"], g["id"]),
    )[:alternatives_v3.I_TRIAL_TOP_K]
    fully_open = sorted(
        [g for g in active if g["d"] == 0.0],
        key=lambda g: (-g["a"], g["id"]),
    )
    used = [*closed_or_weak, *fully_open]

    def _i_of(key: str) -> float:
        tot = sum(g[key] for g in used)
        disc = sum(g[key] * g["d"] for g in used)
        denom = tot + alternatives_v3.I_TRIAL_A_REF
        return disc / denom if denom > 0.0 else 0.0

    i_mu = _i_of("a")
    if n_supported == 0:
        mu = round(min(i_mu, cfg.alt_fallback_cap), 4)
        lo = 0.0
        hi = round(min(cfg.alt_fallback_cap, 2.0 * mu), 4)
        return AxisEstimate(mu=mu, lo=lo, hi=hi, u_search=0.70, reasons=("proposed_prior_fallback",))

    # Conservative/optimistic I across admissible alternative-support bounds
    i_candidates = [i_mu, _i_of("a_lo"), _i_of("a_hi")]
    # Also evaluate extremes where discriminated alternatives are high and open ones are low (and vice versa)
    tot_hi_disc = sum((g["a_hi"] if g["d"] > 0 else g["a_lo"]) for g in used)
    disc_hi = sum(g["a_hi"] * g["d"] for g in used if g["d"] > 0)
    tot_lo_disc = sum((g["a_lo"] if g["d"] > 0 else g["a_hi"]) for g in used)
    disc_lo = sum(g["a_lo"] * g["d"] for g in used if g["d"] > 0)
    if tot_hi_disc + alternatives_v3.I_TRIAL_A_REF > 0:
        i_candidates.append(disc_hi / (tot_hi_disc + alternatives_v3.I_TRIAL_A_REF))
    if tot_lo_disc + alternatives_v3.I_TRIAL_A_REF > 0:
        i_candidates.append(disc_lo / (tot_lo_disc + alternatives_v3.I_TRIAL_A_REF))

    return AxisEstimate(
        mu=round(i_mu, 4),
        lo=round(min(i_candidates), 4),
        hi=round(max(i_candidates), 4),
        u_criterion=round(u_crit, 4),
        u_search=0.0,
        u_inputs=round(u_in, 4),
        u_dispersion=round(u_disp, 4),
        reasons=tuple(dict.fromkeys(("literature_supported", *reasons))),
    )


def ordered_verifications(
    claims: list[ClaimVerification], alternatives: dict[str, ClaimVerification],
) -> tuple[list[ClaimVerification], dict[str, ClaimVerification], dict[str, str]]:
    """Give pipeline rows stable paths and retain each original position, including repeats.

    Called after reading and before scoring. The card's causal chain, input objects,
    evidence side, and ordering of hypotheses in the pool are never changed.
    """
    positions: dict[str, str] = {}

    def key(pair: tuple[int, EvidenceRecord]) -> tuple[str, str]:
        record = pair[1]
        return (participants.reference(record),
                json.dumps(record.model_dump(mode="json"), sort_keys=True, ensure_ascii=False))

    def ordered(cv: ClaimVerification, target: str, source: str) -> ClaimVerification:
        positions[target] = source
        updates = {}
        for side in ("evidence", "counterevidence", "no_stance"):
            rows = sorted(enumerate(getattr(cv, side)), key=key)
            updates[side] = [record for _, record in rows]
            for i, (j, _) in enumerate(rows):
                positions[f"{target}.{side}[{i}]"] = f"{source}.{side}[{j}]"
        return cv.model_copy(update=updates)

    by_id = sorted(enumerate(claims), key=lambda item: item[1].id)
    canonical = [ordered(cv, f"claims[{i}]", f"claims[{j}]") for i, (j, cv) in enumerate(by_id)]
    alts = {name: ordered(cv, f"alternatives[{name}]", f"alternatives[{name}]")
            for name, cv in sorted(alternatives.items())}
    return canonical, alts, positions


def _decision_trace(assembly: combined.Assembly) -> dict[str, Any]:
    """Reconcile original paths and actual D6 copies independently of the decision counts."""
    sources = {place.path: place.reference for place in assembly.view.places}
    copies = {f"{r.path} -> {r.claim_id}": r.path for r in assembly.routes if r.reason == "routed"}
    expected = Counter(place.path for place in assembly.view.places)
    expected.update(f"{r.path} -> {r.claim_id}" for r in assembly.routes if r.reason == "routed")
    observed = Counter(d.path for d in assembly.decisions)
    rows = []
    for d in assembly.decisions:
        parent = copies.get(d.path)
        rows.append({**asdict(d), "parent_path": parent, "reference": sources.get(parent or d.path)})
    return {
        "n_inputs": len(assembly.view.places),
        "n_copies": expected.total() - len(assembly.view.places),
        "counts": dict(sorted(Counter(d.outcome for d in assembly.decisions).items())),
        "balanced": observed == expected and all(n == 1 for n in observed.values()),
        "missing": sorted((expected - observed).elements()),
        "extra": sorted((observed - expected).elements()),
        "rows": rows,
        "routes": [asdict(r) for r in assembly.routes],
    }


def _parse_num(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip().replace("−", "-").replace("–", "-").rstrip("% ")
    if not s:
        return None
    try:
        val = float(s)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def _is_p_non_significant(raw_p: Any) -> bool:
    if raw_p is None:
        return False
    s = str(raw_p).strip().lower()
    if not s:
        return False
    if s in ("ns", "n.s.", "not significant"):
        return True
    if s.startswith(("<", "≤")):
        return False
    cleaned = s.lstrip(">=≥ ").strip()
    val = _parse_num(cleaned)
    return val is not None and val >= 0.05


def default_ratio_margin(scale: str, cfg: SmoothConfig) -> tuple[Optional[float], str]:
    """Return `(ratio_margin, source_ref)` (> 1.0) for ratio scales (`or`, `hr`, `rr`, `ratio`).

    Explicit `cfg.default_margin_or` / `cfg.default_margin_ratio` take precedence.
    Otherwise, when `cfg.default_margin_smd` is set:
      - `or` uses exact Chinn (2000) equivalence: `exp(d * pi / sqrt(3))` (`d=0.35 -> 1.887`);
      - `hr`/`rr`/`ratio` uses GRADE appreciable effect anchored at `d=0.35 -> 1.33`
        (`exp(d * ln(1.33) / 0.35)`, consistent with `effect_class.RISK_RATIO`).
    """
    s = (scale or "").strip().lower()
    if s == "or":
        if cfg.default_margin_or is not None and cfg.default_margin_or > 1.0:
            return round(float(cfg.default_margin_or), 4), "config:default_margin_or"
        if cfg.default_margin_smd is not None and cfg.default_margin_smd > 0.0:
            return round(math.exp(float(cfg.default_margin_smd) * _CHINN_FACTOR), 4), "config:default_margin_smd_chinn_or"
    elif s in ("hr", "rr", "ratio"):
        if cfg.default_margin_ratio is not None and cfg.default_margin_ratio > 1.0:
            return round(float(cfg.default_margin_ratio), 4), "config:default_margin_ratio"
        if cfg.default_margin_smd is not None and cfg.default_margin_smd > 0.0:
            return round(math.exp(float(cfg.default_margin_smd) * _GRADE_RATIO_SLOPE), 4), "config:default_margin_smd_grade_ratio"
    return None, ""


def calculated_smd_ci_from_mean_sd(
    rec: EvidenceRecord,
    ref: str,
    *,
    side: str = "",
) -> Optional[dict[str, str]]:
    """Tier-2 H3 fallback: compute Hedges' g 95% CI from verified verbatim `mean ± SD` + `n_total`.

    Requires between-groups comparison, `n_total >= 6`, finite positive `sd_intervention`/`sd_control`,
    no literal `ci_low`/`ci_high` already present, and no SEM-without-SD ambiguity.
    Uses conservative worst-case orientation (`+|g| ± h`) for null/non-significant findings so
    positive vs negative outcome framing (e.g. 'wound size' vs 'wound reduction %') can never
    cause a false sign-flip exclusion; uses `-|g| ± h` only for statistically significant
    opposite-direction `direct_contradiction` rows on the `counterevidence` side.
    """
    if rec.comparison != "between_groups" or not rec.n_total or rec.n_total < 6:
        return None
    nums = rec.effect_numbers or {}
    if nums.get("ci_low") is not None and nums.get("ci_high") is not None:
        return None
    m1 = _parse_num(nums.get("intervention"))
    m2 = _parse_num(nums.get("control"))
    s1 = _parse_num(nums.get("sd_intervention"))
    s2 = _parse_num(nums.get("sd_control"))
    if m1 is None or m2 is None or s1 is None or s2 is None or s1 <= 0.0 or s2 <= 0.0:
        return None
    txt = f"{rec.quote or ''} {rec.effect_reported or ''}"
    if _SEM_RE.search(txt) and not _SD_RE.search(txt):
        return None

    n = int(rec.n_total)
    df = n - 2
    sp = math.sqrt((s1 * s1 + s2 * s2) / 2.0)
    if sp <= 0.0:
        return None
    j_corr = 1.0 - 3.0 / (4.0 * df - 1.0)
    g_abs = j_corr * abs(m1 - m2) / sp
    se_g = math.sqrt(4.0 / n + (g_abs * g_abs) / (2.0 * n))
    h = effect_class._t975(df) * se_g

    p_ns = _is_p_non_significant(nums.get("p"))
    is_confirmed_opposite = (
        side == "counterevidence"
        and rec.relation_to_claim == "direct_contradiction"
        and rec.effect in ("increase", "decrease")
        and rec.effect_class != "none"
        and not p_ns
    )
    g_signed = -g_abs if is_confirmed_opposite else g_abs
    lo = g_signed - h
    hi = g_signed + h
    return {
        "lower": f"{lo:.6f}",
        "upper": f"{hi:.6f}",
        "orientation": "forward",
        "measure": "smd",
        "kind": "difference",
        "source_ref": f"record:{ref}:calculated_hedges_g_from_mean_sd",
    }


def extract_record_estimate(
    rec: EvidenceRecord,
    ref: str,
    *,
    side: str = "",
    allow_calculated_smd: bool = True,
) -> tuple[Optional[dict[str, str]], str]:
    """3-tier H3 interval extractor:
      1. `literal_ci`: verified 95% CI from `rec.effect_numbers` (`smd`, `or`, `hr`, `rr`, `ratio`, `difference`, `percent`).
      2. `calculated_smd_ci`: Hedges' g 95% CI from verified `mean ± SD` + `n_total` (when enabled).
      3. `null_no_ci_n_only`: null finding with `n_total > 0` lacking both literal and calculated CI.
    """
    nums = rec.effect_numbers or {}
    if all(nums.get(k) for k in ("ci_low", "ci_high", "ci_scale", "ci_orientation")):
        ci_level = str(nums.get("ci_level") or "").strip().lower()
        if ci_level in ("", "95%", "95"):
            scale = str(nums["ci_scale"]).strip().lower()
            orient = str(nums["ci_orientation"]).strip().lower()
            kind = "ratio" if scale in _RATIO_SCALES else "difference"
            lo_f = _parse_num(nums["ci_low"])
            hi_f = _parse_num(nums["ci_high"])
            if (
                lo_f is not None
                and hi_f is not None
                and lo_f <= hi_f
                and (kind != "ratio" or lo_f > 0.0)
                and orient in ("forward", "reverse")
            ):
                return {
                    "lower": str(lo_f),
                    "upper": str(hi_f),
                    "orientation": orient,
                    "measure": scale,
                    "kind": kind,
                    "source_ref": f"record:{ref}:effect_numbers",
                }, "literal_ci"

    if allow_calculated_smd:
        calc = calculated_smd_ci_from_mean_sd(rec, ref, side=side)
        if calc is not None:
            return calc, "calculated_smd_ci"

    if rec.effect == "no_effect" and (rec.n_total or 0) > 0:
        return None, "null_no_ci_n_only"
    return None, "none"


def _place_side(path: str) -> str:
    return path.rsplit(".", 1)[1].partition("[")[0] if "." in path else ""


def _build_default_margins_and_estimates(
    assembly: combined.Assembly,
    claims: list[Claim],
    *,
    caller_margins: Optional[dict],
    caller_estimates: Optional[dict],
    cfg: SmoothConfig,
) -> tuple[dict[str, Any], dict[str, Any], set[str], set[str], set[str], dict[str, Any]]:
    """Build effective `(estimates, margins)` respecting caller overrides, ratio margins, and H3 tiers."""
    caller_est_keys = set((caller_estimates or {}).keys())
    eff_estimates: dict[str, Any] = dict(caller_estimates or {})
    calculated_refs: set[str] = set()
    null_n_only_refs: set[str] = set()
    literal_refs: set[str] = set()
    by_scale: Counter[str] = Counter()

    # Group non-alternative places deterministically by reference
    non_alt_places = sorted(
        (p for p in assembly.view.places if not p.path.startswith("alternatives[")),
        key=lambda p: (p.reference, p.path),
    )
    sides_by_ref: dict[str, set[str]] = defaultdict(set)
    for p in non_alt_places:
        sides_by_ref[p.reference].add(_place_side(p.path))

    seen_refs: set[str] = set()
    for p in non_alt_places:
        if p.reference in seen_refs:
            continue
        seen_refs.add(p.reference)
        if p.reference in eff_estimates:
            est_c = eff_estimates[p.reference]
            m_c = str(est_c.get("measure") if isinstance(est_c, dict) else getattr(est_c, "measure", "")).lower()
            if m_c:
                by_scale[m_c] += 1
            continue
        rec = assembly.row(p.path)
        ref_sides = sides_by_ref[p.reference]
        unambiguous_side = next(iter(ref_sides)) if len(ref_sides) == 1 else ""
        est, tier = extract_record_estimate(
            rec,
            p.reference,
            side=unambiguous_side,
            allow_calculated_smd=cfg.allow_calculated_smd_ci,
        )
        if est is not None:
            eff_estimates[p.reference] = est
            by_scale[est["measure"]] += 1
            if tier == "literal_ci":
                literal_refs.add(p.reference)
            elif tier == "calculated_smd_ci":
                calculated_refs.add(p.reference)
        elif tier == "null_no_ci_n_only":
            null_n_only_refs.add(p.reference)

    eff_margins: dict[str, Any] = dict(caller_margins or {})
    default_margin_claims: set[str] = set()
    has_any_default = any(
        x is not None
        for x in (cfg.default_margin_smd, cfg.default_margin_or, cfg.default_margin_ratio)
    )

    def _margin_for_scale(measure: str, kind: str) -> Optional[dict[str, str]]:
        if kind == "difference" and measure == "smd":
            if cfg.default_margin_smd is not None and cfg.default_margin_smd > 0.0:
                return {
                    "operator": ">=",
                    "value": str(cfg.default_margin_smd),
                    "measure": "smd",
                    "kind": "difference",
                    "source_ref": "config:default_margin_smd",
                }
            return None
        if kind == "ratio" and measure in _RATIO_SCALES:
            r_val, r_src = default_ratio_margin(measure, cfg)
            if r_val is not None:
                return {
                    "operator": ">=",
                    "value": str(r_val),
                    "measure": measure,
                    "kind": "ratio",
                    "source_ref": r_src,
                }
        return None

    if has_any_default and eff_estimates:
        # Collect per-claim references (prioritizing counterevidence)
        ce_refs_by_claim: dict[str, list[str]] = defaultdict(list)
        all_refs_by_claim: dict[str, list[str]] = defaultdict(list)
        for p in non_alt_places:
            if p.reference in eff_estimates:
                all_refs_by_claim[p.claim_id].append(p.reference)
                if _place_side(p.path) == "counterevidence":
                    ce_refs_by_claim[p.claim_id].append(p.reference)

        mixed_ratio_refs: dict[str, float] = {}  # ref -> d_ref target for monotonic margin-preserving mapping
        for cl in sorted(claims, key=lambda c: c.id):
            if cl.id in eff_margins:
                continue
            cand_refs = ce_refs_by_claim.get(cl.id) or all_refs_by_claim.get(cl.id) or []
            supported_scales: list[tuple[str, str]] = []
            seen_s: set[tuple[str, str]] = set()
            for ref in cand_refs:
                e_obj = eff_estimates[ref]
                m = str(e_obj.get("measure") if isinstance(e_obj, dict) else getattr(e_obj, "measure", "")).lower()
                k = str(e_obj.get("kind") if isinstance(e_obj, dict) else getattr(e_obj, "kind", "difference")).lower()
                if (m, k) not in seen_s and _margin_for_scale(m, k) is not None:
                    seen_s.add((m, k))
                    supported_scales.append((m, k))

            if len(supported_scales) == 1:
                m, k = supported_scales[0]
                eff_margins[cl.id] = _margin_for_scale(m, k)
                default_margin_claims.add(cl.id)
            elif len(supported_scales) >= 2:
                # Mixed supported scales on one claim (e.g. SMD + HR): align onto canonical SMD margin
                d_ref = float(cfg.default_margin_smd) if (cfg.default_margin_smd is not None and cfg.default_margin_smd > 0.0) else 0.35
                eff_margins[cl.id] = {
                    "operator": ">=",
                    "value": str(d_ref),
                    "measure": "smd",
                    "kind": "difference",
                    "source_ref": "config:default_margin_smd" if cfg.default_margin_smd is not None else "config:default_margin_mixed_canonical",
                }
                default_margin_claims.add(cl.id)
                for ref in cand_refs:
                    if ref in caller_est_keys:
                        continue
                    e_obj = eff_estimates[ref]
                    if isinstance(e_obj, dict) and e_obj.get("kind") == "ratio":
                        mixed_ratio_refs[ref] = d_ref
            elif cfg.default_margin_smd is not None and cfg.default_margin_smd > 0.0:
                eff_margins[cl.id] = _margin_for_scale("smd", "difference")
                default_margin_claims.add(cl.id)

        # Apply exact monotonic margin-preserving mapping ONLY for ratio refs on mixed-measure claims:
        # d(r) = d_ref * ln(r) / ln(margin_r), so r < margin_r <=> d(r) < d_ref (exact Chinn for OR).
        for ref, d_ref in sorted(mixed_ratio_refs.items()):
            e_obj = eff_estimates[ref]
            scale = str(e_obj["measure"]).lower()
            r_margin, _ = default_ratio_margin(scale, cfg)
            if r_margin is None or r_margin <= 1.0:
                continue
            lo_r = float(e_obj["lower"])
            hi_r = float(e_obj["upper"])
            if lo_r <= 0.0 or hi_r <= 0.0:
                continue
            scale_factor = d_ref / math.log(r_margin)
            eff_estimates[ref] = {
                "lower": f"{math.log(lo_r) * scale_factor:.6f}",
                "upper": f"{math.log(hi_r) * scale_factor:.6f}",
                "orientation": e_obj["orientation"],
                "measure": "smd",
                "kind": "difference",
                "source_ref": f"{e_obj['source_ref']}:margin_mapped_from_{scale}",
            }

    audit_info = {
        "n_literal_ci": len(literal_refs),
        "n_calculated_smd_ci": len(calculated_refs),
        "n_null_no_ci_n_only": len(null_n_only_refs),
        "by_scale": dict(sorted(by_scale.items())),
        "calculated_refs": sorted(calculated_refs),
        "null_n_only_refs": sorted(null_n_only_refs),
    }
    return eff_estimates, eff_margins, default_margin_claims, calculated_refs, null_n_only_refs, audit_info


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
    include_sensitivity: bool = False,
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
    unit_to_chain_claims: dict[str, set[str]] = defaultdict(set)
    pub_to_chain_claims: dict[str, set[str]] = defaultdict(set)
    unit_by_key = {u.key: u for u in assembly.view.topology.index.units}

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
        if f_b.get("indirect_capped") or a_b.get("indirect_capped"):
            rsn_cl.append(f"indirect_side_capped:{cl.id}")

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
            indirect_capped=bool(f_b.get("indirect_capped") or a_b.get("indirect_capped")),
            n_units_plus=f_b["n_units"],
            n_units_minus=a_b["n_units"],
        )

        if not is_bg:
            for u_key in (*f_units.keys(), *a_units.keys()):
                unit_to_chain_claims[u_key].add(cl.id)
                u_obj = unit_by_key.get(u_key)
                if u_obj is not None:
                    for rid in u_obj.record_ids:
                        pub = record_links.publication(rid)
                        if pub:
                            pub_to_chain_claims[pub].add(cl.id)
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

    # S2: flag units and publications reused across multiple chain claims (weight stays unchanged; surfaced via flag + sensitivity)
    shared_units_across_links = {
        u_key: sorted(cids)
        for u_key, cids in sorted(unit_to_chain_claims.items())
        if len(cids) >= 2
    }
    for u_key in shared_units_across_links:
        warnings.append(f"shared_unit_across_links:{u_key[:12]}")
    shared_publications_across_links = {
        pub: sorted(cids)
        for pub, cids in sorted(pub_to_chain_claims.items())
        if len(cids) >= 2
    }
    for pub in shared_publications_across_links:
        warnings.append(f"shared_publication_across_links:{pub}")

    # 4. Layer 1 strict exclusion evaluation (margins + estimates + necessity + balance warnings)
    # Auto-read verified v25 CI intervals (`effect_numbers`), H3 Tier-2 calculated Hedges' g CIs,
    # ratio-scale margins (`or`/`hr`/`rr`/`ratio`), and v21 card `premise_necessity` when not overridden.
    (
        eff_estimates,
        eff_margins,
        default_margin_claims,
        calculated_refs,
        null_n_only_refs,
        interval_audit,
    ) = _build_default_margins_and_estimates(
        assembly,
        [*bg_claims, *chain_claims],
        caller_margins=margins,
        caller_estimates=estimates,
        cfg=cfg,
    )

    eff_necessity = dict(necessity or {})
    for cl in bg_claims:
        if cl.id in eff_necessity:
            continue
        pn = str((cl.qualifiers or {}).get("premise_necessity") or "").strip().lower()
        pn_span = str((cl.qualifiers or {}).get("premise_necessity_span") or cl.source_span or "").strip()
        if pn in ("necessary", "not_necessary") and pn_span:
            eff_necessity[cl.id] = {
                "state": pn,
                "source_ref": f"card:{cl.id}:premise_necessity",
            }

    excl = exclusion.evaluate(
        c_copy,
        assembly,
        margins=eff_margins or None,
        estimates=eff_estimates or None,
        necessity=eff_necessity or None,
        balance=balance_for_exclusion,
    )
    ref_by_path = {p.path: p.reference for p in assembly.view.places}
    findings_by_claim: dict[str, list[exclusion.Finding]] = defaultdict(list)
    for f in excl.findings:
        findings_by_claim[f.claim_id].append(f)

    resolved_excl_claims: list[dict[str, Any]] = []
    for cr in excl.claims:
        res_outcome, res_blocked, extra_w = _resolve_candidate_claim_exclusion(
            cr, findings_by_claim[cr.claim_id], cfg
        )
        for w_name in cr.warnings:
            warnings.append(f"{w_name}:{cr.claim_id}")
        warnings.extend(extra_w)
        if cr.claim_id in default_margin_claims and (cr.refuting or res_outcome == "excluded" or res_blocked):
            warnings.append(f"default_margin_used:{cr.claim_id}")
        if any(ref_by_path.get(path) in calculated_refs for path, _ in cr.refuting):
            warnings.append(f"calculated_ci_used:{cr.claim_id}")
        if any(
            f.direct
            and f.side == "counterevidence"
            and f.precision == "open"
            and f.detail == "null_precision"
            and ref_by_path.get(f.path) in null_n_only_refs
            for f in findings_by_claim[cr.claim_id]
        ):
            warnings.append(f"null_no_ci_n_only:{cr.claim_id}")
        if res_blocked:
            warnings.append(f"blocked_by_direct_plus:{cr.claim_id}")
            max_plus_n = max((n or 0 for _, n in cr.blocking), default=0)
            max_minus_n = max((n or 0 for _, n in cr.refuting), default=0)
            if max_minus_n > 0 and max_plus_n < cfg.weak_block_n_ratio * max_minus_n:
                warnings.append(f"weak_direct_plus_block:{cr.claim_id}")
                chain_u_disp = max(chain_u_disp, 0.80)
        if res_outcome == "excluded" and gate == "pass":
            gate = "filtered"
            gate_reason = "refuted_background" if cr.role == "background" else "refuted_chain"
        elif res_outcome == "undecided" and cr.questions:
            warnings.append(f"exclusion_undecided:{cr.claim_id}")
        resolved_excl_claims.append({
            "claim_id": cr.claim_id,
            "role": cr.role,
            "refutation": cr.refutation,
            "outcome": res_outcome,
            "layer1_outcome": cr.outcome,
            "questions": list(cr.questions),
            "blocked": res_blocked,
            "blocking": [{"path": path, "n_total": n} for path, n in cr.blocking],
            "refuting": [{"path": path, "n_total": n} for path, n in cr.refuting],
            "warnings": list(cr.warnings),
        })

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
        reasons=tuple(sorted(set(chain_reasons))),
    )
    scope_axis = AxisEstimate(
        mu=round(max(scope_candidates_mu, default=0.0), 4),
        lo=round(max(scope_candidates_lo, default=0.0), 4),
        hi=round(max(scope_candidates_hi, default=0.0), 4),
        u_search=chain_u_search,
    )
    i_axis = _candidate_informativeness(
        c_copy, assembly, fields_by_path, relations, alt_verifications, impl_eff, cfg
    )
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
        "shared_units_across_links": shared_units_across_links,
        "shared_publications_across_links": shared_publications_across_links,
        "interval_audit": interval_audit,
        "exclusion_claims": resolved_excl_claims,
        "decision_trace": _decision_trace(assembly),
    }

    sensitivity_out: dict[str, Any] = {}
    if include_sensitivity:
        sensitivity_out = _leave_one_unit_out_from_assembly(
            assembly,
            c_copy,
            ver_list,
            alt_verifications,
            base_chain=chain_axis.mu,
            base_i=i_axis.mu,
            base_cov=coverage,
            base_gate=gate,
            eval_kwargs=dict(
                implementation=implementation,
                as_of=as_of,
                experiment_text=experiment_text,
                novelty_estimate=novelty_estimate,
                participant_plan=participant_plan,
                statements=tuple(statements),
                precision=precision,
                readings=readings,
                criticality=criticality,
                margins=margins,
                estimates=estimates,
                necessity=necessity,
                cfg=cfg,
            ),
        )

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
        sensitivity=sensitivity_out,
        config=asdict(cfg),
    )


def _filter_paths(
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]],
    drop_paths: frozenset[str],
) -> tuple[list[ClaimVerification], Optional[dict[str, ClaimVerification]]]:
    """Return copies of `ver_claims` and `alt_verifications` with every path in `drop_paths` removed."""
    new_claims: list[ClaimVerification] = []
    for i, cv in enumerate(ver_claims):
        updates = {}
        for side in ("evidence", "counterevidence", "no_stance"):
            kept = [
                rec for j, rec in enumerate(getattr(cv, side))
                if f"claims[{i}].{side}[{j}]" not in drop_paths
            ]
            updates[side] = kept
        new_claims.append(cv.model_copy(update=updates))

    new_alts: Optional[dict[str, ClaimVerification]] = None
    if alt_verifications is not None:
        new_alts = {}
        for name in sorted(alt_verifications.keys()):
            cv = alt_verifications[name]
            updates = {}
            for side in ("evidence", "counterevidence", "no_stance"):
                kept = [
                    rec for j, rec in enumerate(getattr(cv, side))
                    if f"alternatives[{name}].{side}[{j}]" not in drop_paths
                ]
                updates[side] = kept
            new_alts[name] = cv.model_copy(update=updates)
    return new_claims, new_alts


def _leave_one_unit_out_from_assembly(
    assembly: combined.Assembly,
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]],
    *,
    base_chain: float,
    base_i: float,
    base_cov: float,
    base_gate: str,
    eval_kwargs: dict[str, Any],
) -> dict[str, Any]:
    """Remove each observation unit across ALL claims and alternatives simultaneously (`T15` / `S2`)."""
    places_by_path = {p.path: p for p in assembly.view.places}
    by_unit: list[dict[str, Any]] = []
    for unit in assembly.view.topology.index.units:
        drop = frozenset(unit.parents)
        if not drop:
            continue
        f_claims, f_alts = _filter_paths(ver_claims, alt_verifications, drop)
        res = evaluate_candidate(card, f_claims, f_alts, include_sensitivity=False, **eval_kwargs)
        d_cs = round(res.chain_state - base_chain, 4)
        d_i = round(res.I - base_i, 4)
        d_cov = round(res.coverage - base_cov, 4)
        gate_changed = res.gate != base_gate
        refs = sorted({places_by_path[p].reference for p in unit.parents if p in places_by_path})
        claim_ids = sorted({places_by_path[p].claim_id for p in unit.parents if p in places_by_path})
        by_unit.append({
            "unit": unit.key,
            "references": refs,
            "claim_ids": claim_ids,
            "n_paths_removed": len(drop),
            "delta_chain_state": d_cs,
            "delta_I": d_i,
            "delta_coverage": d_cov,
            "gate_changed": gate_changed,
            "chain_state_after": res.chain_state,
            "I_after": res.I,
            "coverage_after": res.coverage,
        })

    by_unit.sort(key=lambda x: (-max(abs(x["delta_chain_state"]), abs(x["delta_I"])), x["unit"]))
    max_d_cs = max((abs(x["delta_chain_state"]) for x in by_unit), default=0.0)
    max_d_i = max((abs(x["delta_I"]) for x in by_unit), default=0.0)
    any_gate = any(x["gate_changed"] for x in by_unit)
    single_dep = any(
        (base_cov > 0.0 and x["coverage_after"] == 0.0)
        or abs(x["delta_chain_state"]) >= 0.20
        or x["gate_changed"]
        for x in by_unit
    )
    return {
        "n_units_tested": len(by_unit),
        "max_abs_delta_chain_state": round(max_d_cs, 4),
        "max_abs_delta_I": round(max_d_i, 4),
        "any_gate_flip": any_gate,
        "single_unit_dependent": single_dep,
        "critical_unit": by_unit[0]["unit"] if by_unit else None,
        "by_unit": by_unit,
    }


def leave_one_unit_out_sensitivity(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    **eval_kwargs: Any,
) -> dict[str, Any]:
    """Run full single-unit removal across every claim and alternative path (`T15` / `S2`)."""
    res = evaluate_candidate(
        card,
        ver_claims,
        alt_verifications,
        include_sensitivity=True,
        **eval_kwargs,
    )
    return res.sensitivity


def candidate_profiles() -> dict[str, aspid.Profile]:
    """Expose the exact ranking tiers for run metadata and prespec checks."""
    return {
        name: aspid.Profile(name=f"candidate_{name}", version=VERSION, tiers=copy.deepcopy(tiers))
        for name, tiers in smooth_v62._SMOOTH_PROFILE_TIERS.items()
    }


def candidate_indicators() -> list[aspid.IndicatorSpec]:
    return list(smooth_v62._SMOOTH_SPECS.values())


def rank_candidate(
    results: Mapping[str, CandidateResult],
    profile: str,
    *,
    K: int = 2000,
    seed: int = 0,
    k_top: int = 5,
) -> Optional[aspid.AggregationResult]:
    """Rank `CandidateResult` objects using native `(lo, hi)` interval sampling in `aspid.aggregate`."""
    prof = candidate_profiles()[profile]
    ids = [ind for tier in prof.tiers for ind in tier]
    vals: dict[str, dict[str, object]] = {}
    for unit, res in results.items():
        if res.gate != "pass":
            continue
        vals[unit] = {ind: res.axes[ind].as_interval() for ind in ids}
    if not vals:
        return None
    return aspid.aggregate(vals, [smooth_v62._SMOOTH_SPECS[ind] for ind in ids], prof, K=K, seed=seed, k_top=k_top)
