"""Pool report, second layout (user decision 2026-11-07, reshaped 2026-11-11: five tabs — ranking, hypothesis cards (text
only), evaluation of hypotheses (numbers), how it works, help in two levels; text and numbers kept apart; manual section 10).

    python -m hyparena.reports.report_v2 prospective [--n 60] [--out FILE]

The numbers come from hyparena.reports.report_html.build (the same rules, ASPID and improvement list); this module only reshapes them
into one JSON object that the page template (hyparena/templates/pool_report_v2.html) renders in the browser. The template
uses Tailwind from its CDN (version pinned) and has no other dependency.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional

from hyparena.reports import report_html as rh
from hyparena.tools import short_ids
from hyparena.scoring import aspid_v3
from hyparena.scoring import rules_v32 as r32

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "pool_report_v2.html"

PROFILE_LABEL = {"evidence": "Доказательность", "funding": "Финансирование", "frontier": "Фронтир"}
PROFILE_ABOUT = {
    "evidence": "Насколько механизм обоснован литературой сейчас: баланс доказательств (опровергнуто / неизвестно / подтверждено), затем что даст эксперимент, затем размах.",
    "funding": "Готовность к финансированию: баланс доказательств, реализуемость, затем рост внимания, роль ИИ и новизна, затем информативность и размах.",
    "frontier": "Поисковые программы (ARPA-H, Foresight, ранние R&D): новизна первой, затем баланс доказательств, затем что даст эксперимент, его цена и размах.",
}


def _ind_name(k: str) -> str:
    return rh.IND_NAMES.get(k, (k, k))[0]


def _order_text(tiers: list[list[str]]) -> str:
    return " > ".join("{" + ", ".join(_ind_name(k) for k in t) + "}" if len(t) > 1 else _ind_name(t[0]) for t in tiers)


def _expected_text(i: dict) -> str:
    ex = i.get("expected")
    if not ex:
        return "ожидаемый эффект заранее не считается"
    names = {"chain_state": "баланс доказательств", "I": "I", "support_share": "подтверждённость", "endpoint_clinical": "конечная точка", "N": "новизна"}
    def v(k, x):
        if k == "endpoint_clinical":
            return rh.ENDPOINT_NAMES.get(x, (str(x),))[0]
        if k == "N":
            return rh.NOVELTY_NAMES.get(x, rh.NOVELTY_NAMES[None])[0]
        return rh.fmt(x)
    ind = ", ".join(f"{names.get(k, k)} {v(k, a)} → {v(k, b)}" for k, (a, b) in ex["indicators"].items())
    sc = " · ".join(f"{PROFILE_LABEL.get(p, p)} {b - a:+.3f}" for p, (a, b) in ex["score"].items() if p in PROFILE_LABEL)
    return (ind + "; " if ind else "") + "оценка: " + sc


RELATION_RU = {
    "extends_lifespan_in": "продлевает жизнь у", "shortens_lifespan_in": "сокращает жизнь у",
    "no_lifespan_effect_in": "не меняет продолжительность жизни у", "slows_aging_in": "замедляет старение у",
    "improves_healthspan_in": "улучшает здоровье и функции у", "changes_biomarker": "меняет показатель",
    "predicts": "предсказывает", "inhibits": "подавляет", "activates": "активирует",
    "increases_expression": "повышает экспрессию", "decreases_expression": "снижает экспрессию", "promotes": "усиливает",
    "suppresses": "ослабляет", "part_of": "входит в", "associated_with": "связано с",
    "affects_hallmark": "влияет на признак старения", "translates_to": "переносится на", "other": "связано с"}
DESIGN_RU = {"rct": "рандомизированное контролируемое испытание", "cluster_rct": "кластерное рандомизированное испытание",
             "single_arm": "одна группа без контроля", "pilot": "пилотное исследование", "observational": "наблюдательное",
             "other": "другой дизайн", "unknown": "не указан"}
CONTROL_RU = {"placebo": "плацебо", "active": "активный контроль", "usual_care": "обычная помощь", "none": "без контроля",
              "unknown": "не указан"}
RESULT_KEY = {"chain_state": "chain_state", "N": "N", "I": "I", "adequacy": "adequacy", "W": "W",
              "feasibility": "feasibility", "trend_pubmed": "trend", "hype_momentum": "trend",
              "ai_role": "ai_role", "best_design_outcome": "best_design", "independent_outcome": "independent",
              "endpoint_clinical": "endpoint"}


def ru_claims(text: str) -> str:
    """'subject — promotes — object' (the chain's link text in English codes) as 'subject усиливает object'."""
    for rel, ru in RELATION_RU.items():
        text = text.replace(f" — {rel.replace('_', ' ')} — ", f" {ru} ")
    return text


def slot_coverage(links: list[dict]) -> list[int]:
    """[slots with data, slots] as rules_v32 counts them: consecutive pathway links are one slot, the outcomes one slot
    (the primary when there is one); a slot has data when one of its links has a counting record."""
    outs = [l for l in links if l["type"] == "outcome"]
    slots, run = [], []
    for l in links + [None]:
        if l is not None and l["type"] == "pathway":
            run.append(l)
            continue
        if run:
            slots.append(run)
            run = []
        if l is not None and l["type"] != "outcome":
            slots.append([l])
    if outs:
        prim = [l for l in outs if l.get("primary")]
        slots.append(prim or outs)
    return [sum(1 for sl in slots if any(l["checked"] for l in sl)), len(slots)]


def _link(c: dict, levels: dict) -> dict:
    R = r32.non_refutation(c["F"], c["A"])
    return {"id": c["id"], "type": c["link"], "claim": c["text"], "hallmark": c.get("hallmark"), "F": c["F"], "A": c["A"],
            "S": c["S"], "ci": [c["lo"], c["hi"]], "R": round(R, 4), "checked": c.get("checked", True),
            "in_P": c.get("in_P", True), "primary": c.get("primary", False), "parallel": c.get("parallel_outcome", False),
            "novelty": levels.get(c["id"]), "novelty_basis": c.get("novelty_basis"),
            "records": c["records"]}


def data(rep: dict) -> dict:
    H, m = rep["hyps"], rep["meta"]
    is_v5 = str(m.get("method") or "").startswith(("v5", "v6"))
    profiles = aspid_v3.load(aspid_v3.PROFILES_V5) if is_v5 else aspid_v3.load()
    evo = rep.get("evolution") or {}
    drift_of = {}
    for u, p in evo.items():
        child = u if u.endswith(rh.EVO_SUFFIXES["free"]) else u + rh.EVO_SUFFIXES[p.get("mode", "tune")]
        if p.get("compare"):
            drift_of[child] = {**(p["compare"].get("drift") or {}), "mode": p.get("mode", "tune"), "applied": p.get("applied", []),
                               "changes": p.get("changes", []), "child_text": p.get("child_text", ""),
                               "cited": p.get("cited_pmids"), "cited_found": p.get("cited_found"), "distance": p.get("distance"),
                               "attempts": p.get("attempts"), "constraint_kept": p.get("constraint_kept")}
    n_ranked = {p: len(rep["ranks"][p]) for p in profiles}
    results, pubmed = [], {}
    for h, x in H.items():
        base = {"id": h, "title": x.get("title") or h, "type": x.get("type"), "type_ru": rh.TYPE_NAMES.get(x.get("type"), (x.get("type") or "—",))[0],
                "is_evolved": bool(x.get("parent")), "parent_id": x.get("parent"), "evo_mode": x.get("evo_mode"),
                "new_after": x.get("new_after"), "outcome": x.get("outcome"), "scored": x.get("P") is not None and x.get("gate") == "pass"}
        if not base["scored"]:
            results.append(base)
            continue
        v = x.get("values") or {}
        levels = x.get("link_levels") or {}
        lifts = sorted({i for p in profiles for i, _ in x["contrib"][p]["up"]})
        lowers = sorted({i for p in profiles for i, _ in x["contrib"][p]["down"]})
        room = x.get("room") or {}
        nv52 = x.get("novelty_v52") if isinstance(x.get("novelty_v52"), dict) else None
        base.update({
            "plain": x.get("plain"), "P": x["P"], "support_share": x.get("support_share"), "chain_state": v.get("chain_state"), "N": x.get("N"), "N_pmid": x.get("N_pmid"),
            "N_source_id": x.get("N_source_id") or x.get("N_pmid"),
            "N_source_type": x.get("N_source_type") or ("pmid" if x.get("N_pmid") else None),
            "N_score": x.get("N_score"),
            "N_gap": nv52.get("total_gap") if nv52 else None,
            "N_gap_summary": nv52.get("gap_summary") if nv52 else None,
            "N_gap_vector": nv52.get("gap_vector") if nv52 else None,
            "N_biblio": nv52.get("biblio") if nv52 else None,
            "I": x["I"], "I_headroom": v.get("I_headroom"), "W": x["scope"], "feasibility": v.get("feasibility"),
            "feasibility_breakdown": x.get("feasibility_breakdown"),
            "precision_diagnostic": x.get("precision_diagnostic"),
            "adequacy": x.get("adequacy"),
            "adequacy_reasons": x.get("adequacy_reasons") or [],
            "worst_domain_risk": x.get("worst_domain_risk"),
            "strongest_open_competitor": x.get("strongest_open_competitor"),
            "external_validity_flags": x.get("external_validity_flags") or [],
            "external_dossier": x.get("external_dossier"),
            "i_unassessed": x.get("i_unassessed", False),
            "endpoint": x.get("endpoint_clinical"), "ai_role": x.get("ai_role") or "none", "trend": x.get("trend_pubmed"),
            "best_design": v.get("best_design_outcome"), "independent": v.get("independent_outcome"), "flags": flag_details(x),
            "experiment": x.get("experiment"), "completion": x.get("completion"),
            "links": [_link(c, levels) for c in x["chain"]],
            "alternatives": x.get("alternatives", []),
            "lifts": [f"{_ind_name(i)} (лучше, чем у {round((x['pct'].get(i) or 0) * 100)}% пула)" for i in lifts],
            "lowers": [f"{_ind_name(i)} (лучше, чем у {round((x['pct'].get(i) or 0) * 100)}% пула)" for i in lowers],
            "improvements": [{"cls": i["cls"], "what": ru_claims(i["what"][0]), "expected": _expected_text(i),
                              "facts": [f"PMID {f['pmid']} ({'за' if f['side'] == 'for' else 'против'})" for f in i.get("facts", [])]}
                             for i in x.get("improvements") or []],
            "room": {p: round(b - a, 4) for p, (a, b) in (room.get("score") or {}).items()},
            "room_N": room.get("N"), "room_not_computed": bool(room.get("not_computed")),
            "aspid": {p: {"score": x["aspid"].get(p), "place": x["rank"].get(p), "of": n_ranked[p], "p_top5": x["p_top5"].get(p)}
                      for p in profiles},
            "drift": drift_of.get(h),
            "cluster_id": x.get("cluster_id"), "cluster_peers": x.get("cluster_peers") or [],
            "text": x.get("text", ""), "card_view": x.get("card_view"),
        })
        base["cover"] = x.get("coverage_counts") or slot_coverage(base["links"])
        results.append(base)
        for c in x["chain"] + [{"records": a.get("records", [])} for a in x.get("alternatives", [])]:
            for r in c["records"]:
                e = pubmed.setdefault(r["pmid"], {"pmid": r["pmid"], "design": r["design"], "n": r["n"], "quote": r["quote"],
                                                  "used_in": [], "sides": set()})
                if h not in e["used_in"]:
                    e["used_in"].append(h)
                e["sides"].add(r["side"])
    for e in pubmed.values():
        e["sides"] = sorted(e["sides"])
    sids = short_ids.for_report(results, short_ids.load())   # short ids from the hypothesis database (user 2026-11-11)
    for r in results:
        r["sid"] = sids.get(r["id"])
    hidden = ("P", "R")       # non-refutation left the profiles in v3.5 and the report in v3.7 (user 2026-11-09)
    names = {**rh.IND_NAMES, **rh.GLOSSARY_NAMES}
    glossary = [{"term": names.get(k, (k, k))[0], "text": rh.t_ru(v)} for k, v in {**rh.TIPS, **rh.GLOSSARY_EXTRA}.items() if k not in hidden]
    return {
        "meta": {"title": m["title_ru"], "about": m["about_ru"], "date": m["date"], "method": m["method"], "sha": m["sha"],
                 "n": m["n"], "n_scored": m["n_scored"], "outcomes": m["outcomes"]},
        "profiles": [{"key": p, "label": PROFILE_LABEL.get(p, p), "about": PROFILE_ABOUT.get(p, ""), "order": _order_text(prof.tiers),
                      "tiers": [[_ind_name(k) for k in t] for t in prof.tiers],
                      "tier_keys": [[RESULT_KEY.get(k, k) for k in t] for t in prof.tiers]}
                     for p, (prof, _) in profiles.items()],
        "names": {"novelty": {k or "": v[0] for k, v in rh.NOVELTY_NAMES.items()}, "scope": {k: v[0] for k, v in rh.SCOPE_NAMES.items()},
                  "endpoint": {(k or ""): v[0] for k, v in rh.ENDPOINT_NAMES.items()}, "ai": {k: v[0] for k, v in rh.AI_NAMES.items()},
                  "link": {k: v[0] for k, v in rh.LINK_NAMES.items()}, "design": {k: v[0] for k, v in rh.DESIGN_NAMES.items()},
                  "disc": {k: v[0] for k, v in rh.DISC.items()}, "flags": {k: v[0] for k, v in FLAG_NAMES.items()},
                  "relation": RELATION_RU, "exp_design": DESIGN_RU, "control": CONTROL_RU,
                  "ind": {RESULT_KEY.get(k, k): _ind_name(k) for k in RESULT_KEY}},
        "tips": {k: rh.t_ru(v) for k, v in {**rh.TIPS, **rh.GLOSSARY_EXTRA}.items() if k not in hidden},
        "results": results, "pubmed": sorted(pubmed.values(), key=lambda e: e["pmid"]), "glossary": glossary,
        "clusters": rep.get("clusters") or [], "top_distinct": rep.get("top_distinct") or {},
    }


THREAT_SYSTEM = {"human": "люди", "animal": "животные", "cells": "клетки", "data_analysis": "анализ данных"}
THREAT_NAMES = {"practice": "научение на повторном тесте", "regression": "регрессия к среднему и естественное течение",
                "assessor": "оценщик знает группу", "expectation": "ожидание участника", "attention": "неравное внимание",
                "selection": "отбор и выбывание", "cointervention": "сопутствующие вмешательства",
                "multiplicity": "множественность сравнений", "allocation": "распределение по клеткам и помётам",
                "attrition": "выбывание животных", "handling": "обращение и инъекции", "housing": "условия содержания",
                "sex_strain_age": "один пол, линия или возраст", "batch": "партия, пассаж, донор",
                "off_target": "нецелевое действие инструмента", "vehicle": "растворитель", "culture_artefact": "артефакт культуры",
                "line_identity": "подлинность линии", "confounding": "смешение", "reverse_causation": "обратная причинность",
                "measurement": "ошибка измерения"}

THREAT_FIX = {"practice": "рандомизированная параллельная контрольная группа с тем же графиком тестов",
              "regression": "рандомизированная параллельная контрольная группа",
              "assessor": "оценщики исхода не знают группу", "expectation": "участники не знают группу, контроль — плацебо или имитация",
              "attention": "плацебо или имитация с тем же временем контакта",
              "selection": "рандомизация и анализ всех рандомизированных", "cointervention": "рандомизация и учёт сопутствующего лечения в обеих группах",
              "multiplicity": "один заранее объявленный первичный исход и анализ",
              "allocation": "рандомизация животных по клеткам и помётам", "attrition": "учёт каждого животного, исключения объявлены заранее",
              "handling": "контроль с тем же обращением (растворитель, имитация процедуры)", "housing": "одинаковые условия, клетки сбалансированы по группам",
              "sex_strain_age": "оба пола или вторая линия либо возраст", "batch": "независимые повторности (доноры, клоны, партии), а не пассажи одной культуры",
              "off_target": "контроль специфичности: второй инструмент на ту же мишень, восстановление функции или зависимость от дозы",
              "vehicle": "контроль с растворителем той же концентрации", "culture_artefact": "повтор на первичных клетках или in vivo",
              "line_identity": "аутентификация линий (STR) и проверка на микоплазму",
              "confounding": "поправка на названные смешивающие факторы или дизайн без них (сибсы, менделевская рандомизация)",
              "reverse_causation": "воздействие измерено до исхода, с лагом", "measurement": "валидированная мера, одинаковая в сравниваемых группах"}


def flag_details(x: dict) -> list[dict]:
    """Each flag of a hypothesis with the concrete reason in this hypothesis (user request 2026-11-08: not the general idea of
    the flag)."""
    chain = {c["id"]: c for c in x.get("chain", [])}
    out = []
    ck = x.get("checklist") or {}
    flags = list(x.get("flags", [])) + (["threats_open"] if ck.get("open") else [])
    for fl in flags:
        code, detail = fl, ""
        if fl == "build_mechanism":
            detail = ("В цепочке только исход: мишень, путь и промежуточный эффект не выписаны, поэтому механизм не проверялся; "
                      "оценка держится на одном звене «" + (next(iter(chain.values()))["text"] if chain else "") + "».")
        elif fl == "contested_link":
            bad = [c for c in chain.values() if c["A"] > 0 and c["A"] >= c["F"] / 2]
            detail = "; ".join(f"звено «{c['text']}»: вес «за» {c['F']:.2f}, «против» {c['A']:.2f} (против: " +
                               ", ".join("PMID " + r["pmid"] for r in c["records"] if r["side"] == "against") + ")" for c in bad)
        elif fl == "improve_experiment":
            open_ = [a for a in x.get("alternatives", []) if a["support"] > 0 and "eliminated" not in (a["on_positive"], a["on_negative"])]
            detail = ("Эксперимент не отсекает подкреплённые альтернативы: " + "; ".join(
                f"«{a['text']}» (опора {a['support']:.2f}; при успехе — {rh.DISC.get(a['on_positive'], (a['on_positive'],))[0]}, "
                f"при неудаче — {rh.DISC.get(a['on_negative'], (a['on_negative'],))[0]})" for a in open_) +
                f". Если отсекать их все, I выросла бы с {x['I']:.2f} до {(x.get('values') or {}).get('I_headroom') or x['I']:.2f}.")
        elif fl == "threats_open":
            def _threat_status(o: dict) -> str:
                v = o.get("verdict") or o.get("status") or ""
                if v == "weakened":
                    return "ослабляет"
                if v == "violated":
                    return "нарушена"
                if v == "unclear":
                    return "не указано"
                return "не различает"
            share_s = f". Доля отсечённых угроз {ck['share']:.2f}." if ck.get("share") is not None else "."
            detail = (f"Методологические угрозы ({THREAT_SYSTEM.get(ck.get('system', ''), ck.get('system', ''))}), которые эксперимент не отсекает: " + "; ".join(
                f"{THREAT_NAMES.get(o.get('threat', ''), o.get('threat', ''))} ({_threat_status(o)}; "
                f"отсечёт: {THREAT_FIX.get(o.get('threat', ''), o.get('fix', '—'))})" for o in ck["open"]) + share_s)
        elif fl == "name_supported_alternatives":
            n = len(x.get("alternatives", []))
            detail = (f"Ни у одной из {n} предложенных альтернатив нет опоры в литературе до даты среза, поэтому эксперимент "
                      "ничего не отсекает: I держится только на методологических угрозах, которые отсекает дизайн.") if n else "Альтернативные объяснения не предложены."
        elif fl == "find_primary_report":
            recs = [r for c in chain.values() for r in c["records"] if r.get("trial") and not r.get("primary")]
            detail = "; ".join(f"обзор PMID {r['pmid']} пересказывает испытание «{r['trial']}», статья самого испытания не найдена" for r in recs) \
                or "Обзор пересказывает испытание, статья самого испытания не найдена."
        elif fl == "retracted_source_dropped":
            detail = "Среди найденных статей была отозванная; она исключена и веса не получила."
        elif fl.endswith("_established_by_approval"):
            cid = fl[: -len("_established_by_approval")]
            c = chain.get(cid)
            code = "established_by_approval"
            detail = (f"Звено «{c['text']}» принято как умеренно подтверждённое без поиска: вещество одобрено (ChEMBL, фаза 4) "
                      "и действует на названную в звене мишень.") if c else ""
        out.append({"code": code, "name": FLAG_NAMES.get(code, (code,))[0], "detail": ru_claims(detail)})
    dos = x.get("external_dossier") or {}
    if isinstance(dos, dict):
        fda = dos.get("openfda") or {}
        if fda.get("boxed_warning_present"):
            exc = str(fda.get("boxed_warning_excerpt") or "").strip()
            routes = ", ".join(fda.get("approved_routes") or [])
            det = f"Зафиксирован FDA Boxed Warning ({routes or 'маршрут не указан'})" + (f": {exc[:180]}" if exc else ".")
            out.append({"code": "openfda_boxed_warning", "name": FLAG_NAMES["openfda_boxed_warning"][0], "detail": det})
        ct = dos.get("ctgov") or {}
        if (ct.get("silent_prior_count") or 0) > 0:
            out.append({
                "code": "ctgov_silent_trials",
                "name": FLAG_NAMES["ctgov_silent_trials"][0],
                "detail": f"Найдено {ct['silent_prior_count']} из {ct.get('total_prior_completed', ct['silent_prior_count'])} завершённых до среза испытаний без опубликованных результатов (риск публикационного смещения ROB-ME).",
            })
        posted = ct.get("posted_trials") or []
        if posted:
            ncts = ", ".join(str(t.get("nct_id")) for t in posted[:5] if t.get("nct_id"))
            out.append({
                "code": "ctgov_posted_results",
                "name": FLAG_NAMES["ctgov_posted_results"][0],
                "detail": f"До среза выложены результаты в реестре ClinicalTrials.gov ({len(posted)}): {ncts}.",
            })
    return out


FLAG_NAMES = {
    "build_mechanism": ("механизм не выписан", ""), "name_supported_alternatives": ("нет подкреплённых альтернатив", ""),
    "improve_experiment": ("эксперимент оставляет альтернативы", ""), "threats_open": ("эксперимент оставляет методологические угрозы", ""), "find_primary_report": ("найти статью самого испытания", ""),
    "contested_link": ("спорное звено", ""), "retracted_source_dropped": ("отозванная статья исключена", ""),
    "established_by_approval": ("звено принято по одобрению", ""),
    "openfda_boxed_warning": ("FDA Boxed Warning (OpenFDA)", ""),
    "ctgov_silent_trials": ("тихие завершённые испытания (ROB-ME)", ""),
    "ctgov_posted_results": ("выложенные результаты в CT.gov", ""),
}


def render(rep: dict) -> str:
    d = data(rep)
    body = json.dumps(d, ensure_ascii=False, default=str).replace("</", "<\\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", body).replace("__TITLE__", rh.e(d["meta"]["title"]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pool", choices=["prospective"])
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    rep, default = rh.prospective(a.n)
    out = Path(a.out or default.replace(".html", "_v2.html"))
    out.write_text(render(rep), encoding="utf-8")
    print(out, round(out.stat().st_size / 1024), "KB")


if __name__ == "__main__":
    main()
