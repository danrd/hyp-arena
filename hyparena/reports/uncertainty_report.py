"""JSON serialization and HTML rendering for v6.2 `(mu, [lo, hi], std, 4 sources of u)` outputs.

Works duck-typed on `CandidateResult` / `SmoothResult` instances or their serialized dicts,
together with `aspid.AggregationResult` (or dicts). Keeps legacy `v6.1` reports untouched.
"""
from __future__ import annotations

import html
from collections.abc import Mapping
from typing import Any, Optional

U_SOURCES: tuple[tuple[str, str, str], ...] = (
    ("u_criterion", "Критерий", "Criterion"),
    ("u_search", "Поиск / покрытие", "Search / coverage"),
    ("u_inputs", "Полнота входов", "Input completeness"),
    ("u_dispersion", "Разброс / перекрытия", "Dispersion / overlap"),
)

AXIS_LABELS: dict[str, tuple[str, str]] = {
    "chain_state": ("Баланс цепочки", "Chain balance"),
    "I": ("Информативность I", "Informativeness I"),
    "adequacy": ("Адекватность", "Adequacy"),
    "feasibility": ("Реализуемость", "Feasibility"),
    "W": ("Размах W", "Scope W"),
    "N": ("Новизна N", "Novelty N"),
}

PROFILE_LABELS: dict[str, tuple[str, str]] = {
    "evidence": ("Доказательность", "Evidence"),
    "funding": ("Финансирование", "Funding"),
    "frontier": ("Фронтир", "Frontier"),
}


def _esc(x: Any) -> str:
    return html.escape(str(x), quote=True)


def _bi(ru: str, en: str) -> str:
    return f'<span class="l-ru">{ru}</span><span class="l-en">{en}</span>'


def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, Mapping):
        return dict(obj)
    if hasattr(obj, "as_dict"):
        return obj.as_dict()
    raise TypeError(f"Unsupported result object: {type(obj).__name__}")


def _axis_payload(axis_obj: Any) -> dict[str, Any]:
    d = dict(axis_obj) if isinstance(axis_obj, Mapping) else vars(axis_obj)
    mu = float(d.get("mu", 0.0))
    lo = float(d.get("lo", mu))
    hi = float(d.get("hi", mu))
    return {
        "mu": round(mu, 4),
        "lo": round(lo, 4),
        "hi": round(hi, 4),
        "width": round(max(0.0, hi - lo), 4),
        "u_criterion": round(float(d.get("u_criterion", 0.0)), 4),
        "u_search": round(float(d.get("u_search", 0.0)), 4),
        "u_inputs": round(float(d.get("u_inputs", 0.0)), 4),
        "u_dispersion": round(float(d.get("u_dispersion", 0.0)), 4),
        "reasons": list(d.get("reasons") or ()),
    }


def _ranking_dict(agg: Any) -> dict[str, Any]:
    if agg is None:
        return {}
    if isinstance(agg, Mapping):
        return dict(agg)
    return {
        "order": list(agg.order),
        "expected": {k: round(float(v), 4) for k, v in agg.expected.items()},
        "std": {k: round(float(v), 4) for k, v in agg.std.items()},
        "quantiles": {k: [round(float(q), 4) for q in v] for k, v in agg.quantiles.items()},
        "p_topk": {k: round(float(v), 4) for k, v in agg.p_topk.items()},
        "p_best": {k: round(float(v), 4) for k, v in agg.p_best.items()},
        "confidence": {k: round(float(v), 4) for k, v in agg.confidence.items()},
        "meta": dict(agg.meta),
    }


def build_uncertainty_json(
    results: Mapping[str, Any],
    rankings: Optional[Mapping[str, Any]] = None,
    *,
    titles: Optional[Mapping[str, str]] = None,
    meta: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Build JSON-serializable report payload exposing `(mu, [lo, hi], ASPID std, 4 sources of u)`."""
    rankings_norm = {p: _ranking_dict(agg) for p, agg in (rankings or {}).items() if agg is not None}
    profiles = list(rankings_norm.keys())
    ranks_out = {p: list(r.get("order") or []) for p, r in rankings_norm.items()}

    hyps_out: dict[str, dict[str, Any]] = {}
    for hid, raw_res in results.items():
        d = _as_dict(raw_res)
        axes_raw = d.get("axes") or {}
        axes_out = {name: _axis_payload(ax) for name, ax in axes_raw.items()}
        u_sum = d.get("uncertainty_summary") or {}
        u_summary = {
            k: round(
                float(u_sum.get(k, max((ax[k] for ax in axes_out.values()), default=0.0))),
                4,
            )
            for k, _, _ in U_SOURCES
        }

        aspid_out: dict[str, dict[str, Any]] = {}
        for prof, r in rankings_norm.items():
            order = r.get("order") or []
            if hid in order:
                qs = (r.get("quantiles") or {}).get(hid) or [None, None, None]
                aspid_out[prof] = {
                    "rank": order.index(hid) + 1,
                    "expected": round(float(r["expected"][hid]), 4),
                    "std": round(float(r["std"][hid]), 4),
                    "quantiles": {
                        "p05": qs[0] if len(qs) > 0 else None,
                        "p50": qs[1] if len(qs) > 1 else None,
                        "p95": qs[2] if len(qs) > 2 else None,
                    },
                    "p_topk": round(float((r.get("p_topk") or {}).get(hid, 0.0)), 4),
                }

        hyps_out[hid] = {
            "id": hid,
            "title": (titles or {}).get(hid, hid),
            "policy_id": d.get("policy_id", ""),
            "method_version": d.get("method_version", ""),
            "gate": d.get("gate", "pass"),
            "gate_reason": d.get("gate_reason", ""),
            "warnings": list(d.get("warnings") or ()),
            "coverage": round(float(d.get("coverage", 0.0)), 4),
            "axes": axes_out,
            "uncertainty_summary": u_summary,
            "aspid": aspid_out,
            "links": d.get("links") or {},
            "layer1_summary": d.get("layer1_summary") or {},
            "sensitivity": d.get("sensitivity") or {},
        }

    return {
        "schema": "hyparena.v62_uncertainty.v1",
        "meta": dict(meta or {}),
        "profiles": profiles,
        "ranks": ranks_out,
        "hyps": hyps_out,
    }


def _sample_sizes(findings: list[dict]) -> str:
    return "<br>".join(
        f'<code>{_esc(row["path"])}</code> N={_esc(row["n_total"]) if row.get("n_total") is not None else "?"}'
        for row in findings
    ) or "—"


def _render_layer1(layer: Mapping[str, Any], links: Mapping[str, Any]) -> str:
    """Present stored gate evidence and row decisions without reconstructing scores."""
    parts = []
    claims = layer.get("exclusion_claims") or []
    if claims:
        parts.append(
            '<h4>' + _bi("Основания решения по тезисам", "Gate evidence by claim") + '</h4>'
            '<table class="tbl"><thead><tr>'
            f'<th>{_bi("Тезис", "Claim")}</th><th>F [lo, hi]</th><th>A [lo, hi]</th>'
            f'<th>{_bi("Решение", "Decision")}</th>'
            f'<th>{_bi("Прямой плюс", "Direct support")}</th>'
            f'<th>{_bi("Опровержение", "Refutation")}</th></tr></thead><tbody>'
        )
        for claim in claims:
            cid = claim["claim_id"]
            link = links.get(cid, {})
            bounds = []
            for side in ("F", "A"):
                lo, hi = link.get(side + "_lo"), link.get(side + "_hi")
                bounds.append(f"[{lo:.4f}, {hi:.4f}]" if lo is not None and hi is not None else "—")
            blocked = " · blocked_by_direct_plus" if claim.get("blocked") else ""
            parts.append(
                f'<tr><td>{_esc(cid)}</td><td>{bounds[0]}</td><td>{bounds[1]}</td>'
                f'<td>{_esc(claim.get("outcome", ""))}{blocked}</td>'
                f'<td>{_sample_sizes(claim.get("blocking") or [])}</td>'
                f'<td>{_sample_sizes(claim.get("refuting") or [])}</td></tr>'
            )
        parts.append('</tbody></table>')
    trace = layer.get("decision_trace")
    if trace:
        state = _bi("Учёт сходится", "Reconciled") if trace["balanced"] else _bi("Расхождение", "Mismatch")
        counts = " · ".join(f'{_esc(key)}={_esc(n)}' for key, n in trace["counts"].items())
        parts.append(
            f'<details data-section="decision-trace"><summary>{state} · '
            f'{_bi("Входы", "Inputs")}={_esc(trace["n_inputs"])} · D6={_esc(trace["n_copies"])} · {counts}</summary>'
            '<table class="tbl"><thead><tr>'
            f'<th>{_bi("Путь и источник", "Path and source")}</th>'
            f'<th>{_bi("Тезис", "Claim")}</th><th>{_bi("Этап", "Stage")}</th>'
            f'<th>{_bi("Решение", "Decision")}</th><th>{_bi("Причина и вопросы", "Reason and questions")}</th>'
            '</tr></thead><tbody>'
        )
        for row in trace["rows"]:
            reasons = [row["reason"], *row["details"], *row["questions"]]
            parts.append(
                f'<tr><td><code>{_esc(row["path"])}</code><br>{_esc(row["reference"] or "—")}</td>'
                f'<td>{_esc(row["claim_id"])}</td><td>{_esc(row["stage"])}</td>'
                f'<td>{_esc(row["outcome"])}</td><td>{_esc(", ".join(filter(None, reasons)) or "—")}</td></tr>'
            )
        parts.append('</tbody></table></details>')
    return "\n".join(parts)


def render_uncertainty_block(hyp_data: Mapping[str, Any], *, profiles: Optional[list[str]] = None) -> str:
    """Render a compact HTML card for one hypothesis showing `(mu, [lo, hi], ASPID std, 4 sources of u)`."""
    u_sum = hyp_data.get("uncertainty_summary") or {}
    axes = hyp_data.get("axes") or {}
    aspid_map = hyp_data.get("aspid") or {}
    prof_list = profiles if profiles is not None else list(aspid_map.keys())

    parts: list[str] = [
        '<div class="card v62-uncertainty" data-section="v62-uncertainty" style="margin-top:10px">',
        '<h4>' + _bi("Профиль значения μ и неопределённости u (v6.2)", "Value μ & Uncertainty Profile u (v6.2)") + '</h4>',
    ]

    if prof_list and any(p in aspid_map for p in prof_list):
        pills = []
        for p in prof_list:
            if p not in aspid_map:
                continue
            ap = aspid_map[p]
            p_ru, p_en = PROFILE_LABELS.get(p, (p, p))
            qs = ap.get("quantiles") or {}
            q_txt = (
                f' [{qs["p05"]:.3f}; {qs["p95"]:.3f}]'
                if qs.get("p05") is not None and qs.get("p95") is not None
                else ""
            )
            pills.append(
                f'<span class="chip" data-profile="{_esc(p)}">'
                f'{_bi(_esc(p_ru), _esc(p_en))}: '
                f'<b>#{ap["rank"]}</b> · μ={ap["expected"]:.3f} ± {ap["std"]:.3f}{q_txt}'
                f'</span>'
            )
        parts.append('<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px">' + "".join(pills) + '</div>')

    # 4 sources of uncertainty
    u_rows = []
    for key, ru, en in U_SOURCES:
        val = max(0.0, min(1.0, float(u_sum.get(key, 0.0))))
        pct = round(val * 100)
        u_rows.append(
            f'<div class="u-bar-row" data-u="{_esc(key)}" style="display:flex;align-items:center;gap:8px;margin:3px 0">'
            f'<span style="min-width:170px;font-size:.85rem">{_bi(_esc(ru), _esc(en))} <code class="mono">{_esc(key)}</code></span>'
            f'<span style="flex:1;height:8px;background:#e5e7eb;border-radius:4px;overflow:hidden">'
            f'<span style="display:block;height:100%;width:{pct}%;background:#6366f1"></span></span>'
            f'<span class="mono" style="min-width:44px;text-align:right;font-size:.85rem">{val:.2f}</span>'
            f'</div>'
        )
    parts.append('<div class="u-sources" style="margin-bottom:8px">' + "".join(u_rows) + '</div>')

    # Per-axis (mu, [lo, hi], 4u) table
    if axes:
        parts.append(
            '<table class="tbl" style="font-size:.84rem"><thead><tr>'
            f'<th>{_bi("Ось", "Axis")}</th>'
            '<th>μ</th><th>[lo; hi]</th>'
            '<th>u_crit</th><th>u_search</th><th>u_inputs</th><th>u_disp</th>'
            f'<th>{_bi("Причины", "Reasons")}</th>'
            '</tr></thead><tbody>'
        )
        for ax_name, ax in axes.items():
            a_ru, a_en = AXIS_LABELS.get(ax_name, (ax_name, ax_name))
            reasons = ", ".join(ax.get("reasons") or ()) or "—"
            parts.append(
                f'<tr data-axis="{_esc(ax_name)}">'
                f'<td>{_bi(_esc(a_ru), _esc(a_en))}</td>'
                f'<td class="n mono">{float(ax["mu"]):.3f}</td>'
                f'<td class="n mono">[{float(ax["lo"]):.3f}; {float(ax["hi"]):.3f}]</td>'
                f'<td class="n mono">{float(ax.get("u_criterion", 0.0)):.2f}</td>'
                f'<td class="n mono">{float(ax.get("u_search", 0.0)):.2f}</td>'
                f'<td class="n mono">{float(ax.get("u_inputs", 0.0)):.2f}</td>'
                f'<td class="n mono">{float(ax.get("u_dispersion", 0.0)):.2f}</td>'
                f'<td class="muted">{_esc(reasons)}</td>'
                '</tr>'
            )
        parts.append('</tbody></table>')

    l1 = hyp_data.get("layer1_summary") or {}
    if l1:
        parts.append(_render_layer1(l1, hyp_data.get("links") or {}))
    shared = l1.get("shared_units_across_links") or {}
    if shared:
        shared_txt = "; ".join(f'{_esc(u[:12])} ({", ".join(_esc(c) for c in cids)})' for u, cids in shared.items())
        parts.append(
            '<p class="muted" data-flag="shared-units" style="font-size:.82rem;margin-top:6px">'
            + _bi("Повторное использование одной записи на звеньях (S2): ", "Unit reused across chain links (S2): ")
            + f'<code>{shared_txt}</code></p>'
        )
    shared_pubs = l1.get("shared_publications_across_links") or {}
    if shared_pubs:
        pubs_txt = "; ".join(f'{_esc(p)} ({", ".join(_esc(c) for c in cids)})' for p, cids in shared_pubs.items())
        parts.append(
            '<p class="muted" data-flag="shared-publications" style="font-size:.82rem;margin-top:4px">'
            + _bi("Повторное использование одной публикации на звеньях (S2): ", "Publication reused across chain links (S2): ")
            + f'<code>{pubs_txt}</code></p>'
        )

    sens = hyp_data.get("sensitivity") or {}
    if sens.get("n_units_tested"):
        dep_badge = (
            ' · <b>' + _bi("зависит от одного наблюдения", "single-unit dependent") + '</b>'
            if sens.get("single_unit_dependent") else ""
        )
        parts.append(
            '<p class="muted" data-flag="sensitivity" style="font-size:.82rem;margin-top:4px">'
            + _bi("Снятие одного наблюдения · ", "Leave-one-unit-out sensitivity · ")
            + f'max |Δchain|={float(sens.get("max_abs_delta_chain_state", 0.0)):.3f}, '
            + f'max |ΔI|={float(sens.get("max_abs_delta_I", 0.0)):.3f}'
            + dep_badge
            + '</p>'
        )

    warnings = hyp_data.get("warnings") or []
    if warnings:
        parts.append(
            '<p class="muted" style="font-size:.82rem;margin-top:6px">'
            + _bi("Предупреждения: ", "Warnings: ")
            + ", ".join(f'<code>{_esc(w)}</code>' for w in warnings)
            + '</p>'
        )

    parts.append('</div>')
    return "\n".join(parts)


_STANDALONE_CSS = """
body{font-family:system-ui,-apple-system,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#111827;background:#fafafa}
h1,h2,h4{margin:0 0 10px 0}
.card{overflow-x:auto;background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:14px;margin-bottom:14px}
.tbl{width:100%;border-collapse:collapse}
.tbl th,.tbl td{border-bottom:1px solid #e5e7eb;padding:6px 8px;text-align:left;vertical-align:top}
.tbl th{background:#f9fafb;font-weight:600}
.n{text-align:right;white-space:nowrap}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.muted{color:#6b7280}
.chip{display:inline-block;padding:2px 8px;border-radius:999px;background:#eef2ff;color:#312e81;font-size:.82rem}
.l-en{display:none}
details{margin-bottom:10px}
summary{cursor:pointer;padding:8px 10px;background:#fff;border:1px solid #e5e7eb;border-radius:8px}
"""


def render_uncertainty_html(payload: Mapping[str, Any]) -> str:
    """Render a standalone HTML report from `build_uncertainty_json(...)` output."""
    meta = payload.get("meta") or {}
    profiles = list(payload.get("profiles") or [])
    ranks = payload.get("ranks") or {}
    hyps = payload.get("hyps") or {}
    title = meta.get("title") or "Hyp-Arena v6.2 Uncertainty Report"

    out = [
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">',
        f'<title>{_esc(title)}</title>',
        f'<style>{_STANDALONE_CSS}</style></head><body>',
        f'<h1>{_esc(title)}</h1>',
        f'<p class="muted">schema={_esc(payload.get("schema", ""))} · hypotheses={len(hyps)} · profiles={", ".join(_esc(p) for p in profiles) or "none"}</p>',
    ]

    if meta.get("policy_id"):
        settings = " · ".join(
            f"{key}={_esc(meta[key])}" for key in ("policy_id", "method_version", "K", "seed", "k_top", "as_of",
                                                 "verify_version", "normalize_version", "cards_reused", "fake")
            if meta.get(key) is not None
        )
        out.append(f'<p class="muted">{settings}</p>')
        out.append('<p>' + _bi(
            "Границы отражают допустимые сценарии. Квантили и std описывают розыгрыши ASPID. "
            "Эти интервалы не являются доверительными интервалами эффекта.",
            "Bounds reflect admissible scenarios. Quantiles and std describe ASPID draws. "
            "These intervals are not effect confidence intervals.",
        ) + '</p>')

    for prof in profiles:
        p_ru, p_en = PROFILE_LABELS.get(prof, (prof, prof))
        order = ranks.get(prof) or []
        out.append(f'<div class="card"><h2>{_bi(_esc(p_ru), _esc(p_en))} ({_esc(prof)})</h2>')
        out.append(
            '<table class="tbl"><thead><tr>'
            '<th>#</th><th>Hypothesis</th><th>μ ± std</th><th>[p05; p95]</th><th>P(top-k)</th>'
            '<th>u_criterion</th><th>u_search</th><th>u_inputs</th><th>u_dispersion</th>'
            '</tr></thead><tbody>'
        )
        for idx, hid in enumerate(order, 1):
            h = hyps[hid]
            ap = (h.get("aspid") or {}).get(prof) or {}
            qs = ap.get("quantiles") or {}
            u_sum = h.get("uncertainty_summary") or {}
            q_cell = f'[{qs["p05"]:.3f}; {qs["p95"]:.3f}]' if qs.get("p05") is not None else "—"
            out.append(
                f'<tr>'
                f'<td class="n mono">{idx}</td>'
                f'<td><a href="#h-{_esc(hid)}">{_esc(h.get("title", hid))}</a> <span class="muted mono">{_esc(hid)}</span></td>'
                f'<td class="n mono">{float(ap.get("expected", 0.0)):.3f} ± {float(ap.get("std", 0.0)):.3f}</td>'
                f'<td class="n mono">{q_cell}</td>'
                f'<td class="n mono">{float(ap.get("p_topk", 0.0)):.2f}</td>'
                f'<td class="n mono">{float(u_sum.get("u_criterion", 0.0)):.2f}</td>'
                f'<td class="n mono">{float(u_sum.get("u_search", 0.0)):.2f}</td>'
                f'<td class="n mono">{float(u_sum.get("u_inputs", 0.0)):.2f}</td>'
                f'<td class="n mono">{float(u_sum.get("u_dispersion", 0.0)):.2f}</td>'
                f'</tr>'
            )
        out.append('</tbody></table></div>')

    out.append('<h2>' + _bi("Детализация гипотез", "Hypothesis breakdown") + '</h2>')
    ordered_ids = list(ranks.get(profiles[0], [])) if profiles else []
    ordered_ids += [hid for hid in hyps if hid not in ordered_ids]
    for hid in ordered_ids:
        h = hyps[hid]
        gate_badge = "" if h.get("gate") == "pass" else f' <span class="chip">FILTERED: {_esc(h.get("gate_reason", ""))}</span>'
        out.append(
            f'<details id="h-{_esc(hid)}"><summary><b>{_esc(h.get("title", hid))}</b> '
            f'<span class="muted mono">{_esc(hid)}</span>{gate_badge}</summary>'
            + render_uncertainty_block(h, profiles=profiles)
            + '</details>'
        )

    out.append('</body></html>')
    return "\n".join(out)
