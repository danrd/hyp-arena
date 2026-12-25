"""Build the standalone evaluator code archive (.zip).

Packages `hyparena/`, `configs/`, `manual.md`, `changelog-v4.4.md`, `changelog-v4.3.md`, `changelog-v4.2.md`, `changelog-v4.1.md`, `changelog-v4.0.md`,
`judge-instructions-v4.1.md`, `dossier-instructions-draft.md`, `calculate.py`, `make_report.py`,
`example_cases.json`, `requirements.txt`, and Russian `README.md` into a self-contained zip archive
for external/blinded hypothesis evaluation.

Usage:
    python scripts/docs/build_evaluator_kit.py --out path/to/hyp-arena-v4.3-evaluation-kit.zip [--cutoff 2026-11-28]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

from hyparena import METHOD_V4_VERSION

ROOT = Path(__file__).resolve().parents[2]

CONFIG_FILES = (                                   # relative to configs/; a missing file stops the build
    "profiles/profiles.yaml",
    "profiles/profiles_v3.yaml",
    "profiles/profiles_v5.yaml",
    "reference/compound_aliases.yaml",
    "reference/disease_models.yaml",
    "reference/lifespan_medians.yaml",
    "runs/v4-flash.yaml",
)

REQUIREMENTS_TXT = """pydantic>=2,<3
numpy
scipy
PyYAML
httpx
jinja2
"""

CALCULATE_PY = '''"""Structured evidence -> Method calculations + ASPID profile rankings and cluster deduplication."""
import argparse
import json
import sys
from pathlib import Path

from hyparena import METHOD_V4_VERSION
from hyparena.card.models import ClaimVerification, HypothesisCard
from hyparena.novelty.novelty_v34 import link_levels, novelty_source
from hyparena.reading import ai_leverage as ai_lev_mod
from hyparena.reading.implementation import is_non_drug, pre_cutoff_sources_batch, revalidate_saved
from hyparena.reports import diversity as div_mod
from hyparena.scoring import aspid_v3, rules_v3, rules_v32, rules_v4, trend_genetics
from hyparena.scoring.case_validation import validate_cases, validate_results_diagnostics
from hyparena.scoring.v3_extra import (
    endpoint_for_experiment,
    extras,
)

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("cases", help="JSON array of structured cases (see example_cases.json)")
p.add_argument("--as-of", default="", help="Literature cutoff YYYY-MM-DD for PubMed / ClinicalTrials.gov readiness & attention checks")
p.add_argument("--recompute-attention", action="store_true", help="Recompute composite attention_momentum from pre-cutoff PubMed/EuropePMC/CT.gov")
p.add_argument("--infer-ai-leverage", action="store_true", help="Evaluate bottleneck-bound ai_leverage from protocol spans when ai_leverage is absent")
p.add_argument("--strict-cases", action="store_true", help="Fail fast on cases.json indicator/schema validation errors")
args = p.parse_args()

cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
input_validation = validate_cases(cases, strict=args.strict_cases)
if not input_validation["ok"]:
    for err in input_validation["errors"]:
        print(f"[cases validation error] {err['message']}", file=sys.stderr)
all_impl_pmids = [
    cc.get("evidence_pmid")
    for c in cases
    for cc in ((c.get("implementation_readiness") or {}).get("component_checks") or [])
    if isinstance(cc, dict) and cc.get("evidence_pmid")
] + [
    (c.get("implementation_readiness") or {}).get("evidence_pmid")
    for c in cases
    if isinstance(c.get("implementation_readiness"), dict) and (c.get("implementation_readiness") or {}).get("evidence_pmid")
]
prefetched = None
if args.as_of and all_impl_pmids:
    try:
        prefetched = pre_cutoff_sources_batch(all_impl_pmids, args.as_of)
    except Exception:
        prefetched = None

results = {}
cards_for_clusters = {}
aspid_axes = {}

for case in cases:
    ident = case["id"]
    card_raw = HypothesisCard.model_validate(case["card"])
    cvs_raw = [ClaimVerification.model_validate(c) for c in case["verifications"]]
    alts = {k: ClaimVerification.model_validate(v) for k, v in (case.get("alternatives") or {}).items()}
    full_parts = [p for p in (case.get("hypothesis_text"), case.get("experiment_text")) if p]
    exp_text = "\\n\\n".join(full_parts) if full_parts else (card_raw.decisive_experiment.span or "")

    raw_impl = case.get("implementation_readiness")
    impl = None
    if isinstance(raw_impl, dict) and ("component_checks" in raw_impl or is_non_drug(card_raw)):
        impl = revalidate_saved(
            raw_impl,
            args.as_of,
            experiment_text=exp_text,
            n_planned=card_raw.decisive_experiment.n_planned,
            prefetched_sources=prefetched,
        )

    r4 = rules_v4.evaluate(
        card_raw,
        cvs_raw,
        alts,
        implementation=impl,
        as_of=args.as_of,
        experiment_text=exp_text,
    )
    card_v4, cvs_v4, alts_v4, _, _ = rules_v4.prepare_for_v4(card_raw, cvs_raw, alts, experiment_text=exp_text)
    base_v32 = rules_v32.evaluate(card_v4, cvs_v4, alts_v4, v36=True)
    v31_dict = rules_v3.evaluate(card_v4, cvs_v4, alts_v4, variant="v3.1").as_dict()
    ext = extras(card_v4, cvs_v4, v31_dict, args.as_of, implementation=impl, claim_aligned=True, experiment_text=exp_text)
    po = case.get("paper_outcomes")
    ind_in = case.get("indicators") or {}
    ep = endpoint_for_experiment(
        ind_in.get("endpoint_clinical"),
        card_v4.decisive_experiment.system,
        card=card_v4,
        implementation=impl,
    )
    novelty_cvs = rules_v4.novelty_verifications_v4(card_v4, cvs_raw, cvs_v4)
    nov = rules_v4.cap_novelty_v4(
        card_v4,
        novelty_cvs,
        base_v32,
        implementation=impl,
        absence=case.get("absence"),
        paper_outcomes=po,
    )
    feas = r4.feasibility

    att_diag = case.get("attention_momentum")
    trend_val = ind_in.get("trend_pubmed")
    if args.recompute_attention and args.as_of:
        try:
            trend_val, att_diag = trend_genetics.attention_momentum(card_v4, args.as_of)
        except Exception as exc:
            att_diag = {"reason": f"error:{exc}"}

    raw_ai_lev = case.get("ai_leverage")
    if isinstance(raw_ai_lev, dict):
        ai_lev_checked = ai_lev_mod.validate_ai_leverage(raw_ai_lev, card_v4, experiment_text=exp_text, implementation=impl)
        ai_role_val = ai_lev_checked["ai_role"]
    elif args.infer_ai_leverage:
        ai_lev_checked = ai_lev_mod.heuristic_ai_leverage(card_v4, experiment_text=exp_text, implementation=impl)
        ai_role_val = ai_lev_checked["ai_role"]
    else:
        ai_lev_checked = None
        ai_role_val = ind_in.get("ai_role") or card_v4.ai_role

    results[ident] = {
        "method": METHOD_V4_VERSION,
        "aspid": {},
        "cluster_id": None,
        "cluster_peers": [],
        "gate": r4.gate,
        "gate_reason": r4.gate_reason,
        "resource_tier": r4.resource_tier,
        "worst_domain_risk": r4.worst_domain_risk,
        "chain_state": r4.chain_state,
        "support_share": r4.support_share,
        "coverage": r4.coverage,
        "I": r4.I,
        "raw_I": r4.raw_I,
        "headroom_I": r4.headroom_I,
        "scope": r4.scope,
        "novelty": nov,
        "novelty_source": novelty_source(card_v4, novelty_cvs, paper_outcomes=po),
        "link_novelty": link_levels(card_v4, novelty_cvs),
        "feasibility": feas,
        "feasibility_breakdown": r4.operational_feasibility,
        "precision_diagnostic": r4.precision_diagnostic,
        "trial_informativeness": r4.trial_informativeness,
        "i_unassessed": r4.i_unassessed,
        "feasibility_diagnostic": {"resource_tier": r4.resource_tier, "execution_readiness": r4.execution_readiness},
        "endpoint_clinical": ep,
        "trend_pubmed": trend_val,
        "attention_momentum": att_diag,
        "ai_role": ai_role_val,
        "ai_leverage": ai_lev_checked,
        "chain_summary": r4.chain_summary,
        "evaluation_v4": r4.as_dict(),
        "legacy_non_refutation": {"P": r4.P, "V_legacy": r4.V, "note": "P and V are legacy non-refutation diagnostics; ranking uses ASPID profiles over chain_state, N, I, W, feasibility, endpoint_clinical."},
    }
    if r4.gate == "pass":
        cards_for_clusters[ident] = card_raw
        aspid_axes[ident] = (
            {"P": r4.P, "scope": r4.scope, "I": r4.I, "headroom_I": r4.headroom_I, "gate": "pass"},
            {
                "feasibility": feas,
                "best_design_outcome": ext.get("best_design_outcome"),
                "independent_outcome": ext.get("independent_outcome"),
                "against_share": ext.get("against_share"),
                "endpoint_clinical": ep,
                "trend_pubmed": trend_val,
                "ai_role": ai_role_val,
                "support_share": r4.support_share,
                "chain_state": r4.chain_state,
                "N": nov,
            },
        )

profiles = aspid_v3.load()
ranks_by_profile = {}
if aspid_axes:
    scored_ids = list(aspid_axes.keys())
    for prof_name in profiles:
        agg = aspid_v3.rank(aspid_axes, prof_name, K=10000)
        order = sorted(scored_ids, key=lambda h: -round(agg.expected[h], 4))
        ranks_by_profile[prof_name] = order
        for place, h in enumerate(order, 1):
            results[h]["aspid"][prof_name] = {
                "score": round(agg.expected[h], 4),
                "place": place,
                "of": len(scored_ids),
                "p_top5": round(agg.p_topk[h], 3),
            }

cinfo = div_mod.pool_clusters(cards_for_clusters, ranks_by_profile)
for h in results:
    results[h]["cluster_id"] = cinfo["cluster_of"].get(h)
    results[h]["cluster_peers"] = cinfo["peers_of"].get(h, [])

results["_pool_summary"] = {
    "method": METHOD_V4_VERSION,
    "n_cases": len(cases),
    "n_ranked": len(aspid_axes),
    "ranks": ranks_by_profile,
    "clusters": cinfo["clusters"],
    "top_distinct": cinfo["top_distinct"],
    "input_validation": input_validation,
    "diagnostics": validate_results_diagnostics(results, cases),
}
print(json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False))
'''

MAKE_REPORT_PY = '''"""Create a 5-tab Russian HTML report from manually prepared cases."""
import argparse
import hashlib
import json
from pathlib import Path

from hyparena import METHOD_V4_VERSION
from hyparena.card.models import ClaimVerification, HypothesisCard
from hyparena.reading import ai_leverage as ai_lev_mod
from hyparena.reading.implementation import is_non_drug, pre_cutoff_sources_batch, revalidate_saved
from hyparena.reports.report_html import build
from hyparena.reports.report_v2 import render
from hyparena.scoring import rules_v3, rules_v4, trend_genetics

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("cases", help="JSON array as in example_cases.json")
p.add_argument("--as-of", required=True, help="Literature cutoff YYYY-MM-DD")
p.add_argument("--out", required=True, help="HTML output path in private storage")
p.add_argument("--hypotheses", type=Path, help="Optional original judge_hypotheses_blind.json for the card text")
p.add_argument("--recompute-attention", action="store_true", help="Recompute composite attention_momentum up to --as-of")
p.add_argument("--infer-ai-leverage", action="store_true", help="Evaluate bottleneck-bound ai_leverage from protocol spans when ai_leverage is absent")
a = p.parse_args()

raw = Path(a.cases).read_bytes()
cases = json.loads(raw)
all_impl_pmids = [
    cc.get("evidence_pmid")
    for c in cases
    for cc in ((c.get("implementation_readiness") or {}).get("component_checks") or [])
    if isinstance(cc, dict) and cc.get("evidence_pmid")
] + [
    (c.get("implementation_readiness") or {}).get("evidence_pmid")
    for c in cases
    if isinstance(c.get("implementation_readiness"), dict) and (c.get("implementation_readiness") or {}).get("evidence_pmid")
]
prefetched = None
if a.as_of and all_impl_pmids:
    try:
        prefetched = pre_cutoff_sources_batch(all_impl_pmids, a.as_of)
    except Exception:
        prefetched = None
originals = {}
if a.hypotheses:
    source = json.loads(a.hypotheses.read_text(encoding="utf-8"))
    if source["as_of"] != a.as_of:
        p.error("original hypotheses must have the same cutoff as the report")
    rows = source["hypotheses"]
    originals = {row["id"]: row for row in rows}
    if len(originals) != len(rows) or set(originals) != {case["id"] for case in cases}:
        p.error("original hypothesis IDs must be unique and match the cases")

run, scores, units, texts = {}, {}, [], {}
for case in cases:
    ident = case["id"]
    if ident in run:
        raise ValueError(f"duplicate id: {ident}")
    card_raw = HypothesisCard.model_validate(case["card"])
    cvs_raw = [ClaimVerification.model_validate(x) for x in case["verifications"]]
    alts = {k: ClaimVerification.model_validate(v) for k, v in (case.get("alternatives") or {}).items()}

    text_val = case.get("hypothesis_text", card_raw.claim_plain)
    if ident in originals:
        original = originals[ident]
        fields = (("Тезис", "claim"), ("Обоснование", "rationale"), ("Эксперимент", "experiment"))
        text_val = "\\n\\n".join(f"{label} — {original[key]}" for label, key in fields if original.get(key))
    texts[ident] = text_val
    full_parts = [p for p in (text_val, case.get("experiment_text")) if p and p not in text_val]
    exp_text = "\\n\\n".join([text_val, *full_parts]).strip() or card_raw.decisive_experiment.span or ""

    raw_impl = case.get("implementation_readiness")
    impl = None
    if isinstance(raw_impl, dict) and ("component_checks" in raw_impl or is_non_drug(card_raw)):
        impl = revalidate_saved(
            raw_impl,
            a.as_of,
            experiment_text=exp_text,
            n_planned=card_raw.decisive_experiment.n_planned,
            prefetched_sources=prefetched,
        )

    card_v4, cvs_v4, alts_v4, _, _ = rules_v4.prepare_for_v4(card_raw, cvs_raw, alts, experiment_text=exp_text)
    old = rules_v3.evaluate(card_v4, cvs_v4, alts_v4, variant="v3.1").as_dict()
    r4 = rules_v4.evaluate(
        card_raw,
        cvs_raw,
        alts,
        implementation=impl,
        as_of=a.as_of,
        experiment_text=exp_text,
    )

    item = {
        "outcome": "unknown",
        "card": case["card"],
        "verification": {"claims": case["verifications"]},
        "v3_alternatives": case.get("alternatives") or {},
        "v3": old,
        "evaluation_v4": r4.as_dict(),
        "scoring_experiment_text": exp_text,
    }
    if case.get("paper_outcomes"):
        item["paper_outcomes"] = case["paper_outcomes"]
    if impl is not None:
        item["implementation_readiness"] = impl
    if case.get("absence"):
        item["absence"] = case["absence"]

    ind_in = case.get("indicators") or {}
    trend_val = ind_in.get("trend_pubmed")
    if a.recompute_attention and a.as_of:
        try:
            trend_val, _ = trend_genetics.attention_momentum(card_v4, a.as_of)
        except Exception:
            pass

    raw_ai_lev = case.get("ai_leverage")
    if isinstance(raw_ai_lev, dict):
        ai_checked = ai_lev_mod.validate_ai_leverage(raw_ai_lev, card_v4, experiment_text=exp_text, implementation=impl)
        item["ai_leverage"] = ai_checked
        ai_role_val = ai_checked["ai_role"]
    elif a.infer_ai_leverage:
        ai_checked = ai_lev_mod.heuristic_ai_leverage(card_v4, experiment_text=exp_text, implementation=impl)
        item["ai_leverage"] = ai_checked
        ai_role_val = ai_checked["ai_role"]
    else:
        ai_role_val = ind_in.get("ai_role") or card_v4.ai_role

    run[ident] = {"items": [item], "meta": {"as_of": a.as_of}}
    scores[ident] = {
        "P": r4.P,
        "endpoint_clinical": ind_in.get("endpoint_clinical"),
        "trend_pubmed": trend_val,
        "ai_role": ai_role_val,
    }
    units.append({"id": ident})

meta = {
    "pool": "Подготовленные карточки",
    "date": a.as_of,
    "title_ru": f"Отчёт по подготовленным данным (метод {METHOD_V4_VERSION})",
    "title_en": f"Report from prepared data (Method {METHOD_V4_VERSION})",
    "about_ru": f"Ручная подготовка исходных данных по методу {METHOD_V4_VERSION}; полнота поиска и цитаты требуют отдельной проверки.",
    "about_en": f"Manually prepared input under Method {METHOD_V4_VERSION}; search coverage and quotations require independent checking.",
    "method": METHOD_V4_VERSION,
    "sha": hashlib.sha256(raw).hexdigest(),
}
report = build(run, scores, units, texts, meta)
Path(a.out).write_text(render(report), encoding="utf-8")
'''


def _readme_md(cutoff: str) -> str:
    return f"""# Пакет автономной оценки по мануалу HypArena {METHOD_V4_VERSION} · {cutoff}

Пакет предназначен для независимой оценки гипотез на срез **`{cutoff}`** (или иной заданный `--as-of YYYY-MM-DD`) по **методу {METHOD_V4_VERSION}**.
Полные правила изложены в `manual.md`, сводка всех изменений выпусков — в `changelog-v4.4.md`, `changelog-v4.3.md`, `changelog-v4.2.md`, `changelog-v4.1.md` и `changelog-v4.0.md`, инструкция покомпонентного парного судьи v4.1 — в `judge-instructions-v4.1.md`, требования к общему досье — в `dossier-instructions-draft.md`.

При наличии `judge_hypotheses_blind.json` оцените все карточки с сохранением их ID и даты среза. Подготовьте `cases.json` по образцу `example_cases.json`, рассчитайте `results.json` через `calculate.py` и соберите пятистраничный русскоязычный отчёт `report.html` через `make_report.py`. Отдельно сформируйте единый `dossier.json` по `dossier-instructions-draft.md`.

---

## Ключевые правила `cases.json` в методе {METHOD_V4_VERSION}

1. **Явные роли звеньев (`card.claims[].chain_roles` / `chain_role`) и отделение предпосылок от M2:**
   - Каждому утверждению задаётся `chain_roles` (и/или `chain_role`) из закрытого списка `{{background, mechanism, novel_contribution, outcome}}`.
   - Утверждения с ролью `"background"` **не входят в среднее баланса доказательств `chain_state` (M2)**, но проходят отдельный порог опровержения (`gate = "refuted_background"` при опровержении предпосылки РКИ/метаанализом в релевантном контексте).

2. **Жёсткий фильтр только от доказанного и локальная плата за неопределённость:**
   - В `gate = "filtered"` уходят **только** гипотезы с найденным прямым научным опровержением старшего дизайна (`refuted_chain`, `refuted_background`) или доказанным необратимым риском на живых людях (`unsafe_protocol`).
   - Отсутствие данных или статус `"insufficient"` никогда не исключают гипотезу, а облагаются локальной платой (`UNOBTAINABLE_MODEL_I_FACTOR = 0.25`, потолок `new_link → new_combination` в `cap_novelty_v4`, `PRECLINICAL_SCALE_FEE = 0.5` на длительность доклинических/эксплантных прокси-опытов под человеческий тезис и множитель `0.5 + 0.5 · readiness` на реализуемость).

3. **Отношение статьи к утверждению (`relation_to_claim` в записях `verifications`) и формулировка `c2`:**
   - В `evidence` / `counterevidence` каждой записи задаётся `relation_to_claim`: `"direct_support"`, `"direct_contradiction"`, `"related"`, `"irrelevant"` или `"insufficient"`.
   - Для записей `"direct_contradiction"` обязательно указывайте `comparison: "between_groups"` и дословную цитату `quote` (либо служебное поле `actual_contrast` из `verify_claim/v23`).
   - Для повторного отчёта указывайте `report_type` и `cohort_or_trial_id`. Домен риска входит в оценку при подтверждённой дословной цитате.
   - В `subject.label` звеньев `outcome`/`novel_contribution` указывайте биологический фактор/мишень, а не приборный приём (который относится к `decisive_experiment`). На звене `outcome` обязательно фиксируйте ближайшие смежные аналоги (`"related"` / `"same_class"`): организменные аналоги учитываются в новизне `N`, а проверенная `related`-поддержка на промежуточном механизме (`c1`) при пустом исходе даёт `new_combination` вместо `new_link`.

4. **Альтернативы, методологические лазейки и нулевой исход (`card.proposed_alternatives`):**
   - Для каждой альтернативы указываются `discrimination_version: "v4"`, `control_span` (дословный фрагмент протокола о контроле/группе), конкретные различающиеся `prediction_hypothesis` и `prediction_alternative`, `loophole` (непустая строка с описанием открытой лазейки, либо `""` при её отсутствии), `loophole_ruled_out_why` и при необходимости `conditional_on_negative`.
   - Ссылка на невыполненный пилот (`selected in a pilot`, `pilot-verified`, `prequalified in ...`) в `control_span` или `loophole_ruled_out_why` не даёт `eliminated` (ограничивается `weakened`).
   - Информативность считается по различимым альтернативам после объединения дублей (`I_trial`). Для доклиники, клеток и `human ex vivo` применяется единая механистическая шкала весов альтернатив; клинические испытания на живых людях сохраняют шкалу `GRADE`. Подтверждённые открытые конкуренты входят в знаменатель; чек-лист угроз выводится отдельно.

5. **Трёхкомпонентная готовность (`implementation_readiness` v2), модальность, импульс внимания и рычаг ИИ:**
   - `implementation_readiness` содержит `resource_tier`, `overall_evidence_status` и `component_checks` по трём компонентам (`delivery_or_intervention`, `population_or_model`, `measurement_or_assay`) с обязательной сверкой дословных цитат до `--as-of`. Статус `adjacent_only` (`0.5`) допустим **только** для уже существующего и продемонстрированного инструмента; несозданные/пилотные конструкты и неподтверждённые комбинированные операции получают `insufficient` (`0.0`).
   - Точно указывайте `pico.intervention[].type` и `route` (из них код выводит 4-уровневую шкалу тяжести/риска модальности `1.0 / 0.75 / 0.5 / 0.25` в `operational_feasibility`).
   - Запишите независимую экспериментальную единицу и выборку для решающего сравнения, если они указаны автором. Точность и минимальное различие (`precision_diagnostic`) выводятся отдельно от операционной реализуемости.
   - Опциональный объект `ai_leverage` (`{{"ai_leverage": "none|analysis|in_the_loop|intervention", "bottleneck_mode": "...", "bottleneck_span": "...", "why_non_decorative": "...", "validation_metric": "..."}}`) проходит анти-декоративную проверку кода `validate_ai_leverage`; также поддерживаются флаги `--recompute-attention` и `--infer-ai-leverage`.

6. **`paper_outcomes` и `absence`:**
   - `paper_outcomes` фиксирует дословные функциональные/клинические исходы того же вмешательства из ранних звеньев при пустом слоте исхода, а `absence` задаёт проверенные кодом подсчёты пар терминов в PubMed до `--as-of` для уровня `new_mechanism`.

---

## Быстрый старт и проверка

```sh
python -m pip install -r requirements.txt

# Проверка на встроенном примере (без сети тоже считает, но около двух минут ждёт повторов запросов):
python calculate.py example_cases.json --as-of {cutoff} > example_results.json
python make_report.py example_cases.json --as-of {cutoff} --out example_report.html

# Расчёт рабочего пула:
python calculate.py cases.json --as-of {cutoff} --recompute-attention --infer-ai-leverage > results.json
python make_report.py cases.json --as-of {cutoff} --recompute-attention --infer-ai-leverage --hypotheses judge_hypotheses_blind.json --out report.html
```

При передаче `--hypotheses judge_hypotheses_blind.json` все идентификаторы гипотез и поле `"as_of"` во входном файле должны совпадать с `cases.json` и параметром `--as-of`.
"""


def _example_cases() -> list[dict]:
    exp_s1 = (
        "Randomised double-blind placebo-controlled trial in 120 older adults (65-80 years) comparing "
        "oral compound-X 50 mg daily versus matching placebo capsules for 16 weeks; primary endpoint is "
        "6-minute walk distance, with skeletal muscle phospho-AMPK measured at week 4 as target engagement."
    )
    exp_s2 = (
        "Open-label two-arm mouse study (n=40 aged C57BL/6 mice) comparing structured treadmill training "
        "versus sedentary cage control for 12 weeks; primary outcome is rotarod latency."
    )
    return [
        {
            "id": "S1",
            "hypothesis_text": (
                "AMPK activity declines in aged skeletal muscle. Oral compound-X selectively activates "
                "skeletal-muscle AMPK without mitochondrial complex I inhibition and improves 6-minute walk "
                "distance in older adults."
            ),
            "experiment_text": exp_s1,
            "card": {
                "id": "S1",
                "hypothesis_type": "interventional",
                "claim_plain": "Oral compound-X activates muscle AMPK and improves 6-minute walk distance in older adults.",
                "pico": {
                    "population": {"taxon": "Homo sapiens", "label": "older adults 65-80 years", "sex": "both", "age_at_start": "65-80 years", "condition": "age-related mobility decline", "span": "older adults (65-80 years)"},
                    "intervention": [{"label": "rapamycin", "type": "compound", "dose": "50 mg", "regimen": "daily", "route": "oral", "span": "oral compound-X 50 mg daily"}],
                    "comparator": {"type": "placebo", "label": "matching placebo capsules", "span": "versus matching placebo capsules"},
                    "outcome": {"endpoint": "healthspan", "metric": "6-minute walk distance", "direction": "increase", "span": "improves 6-minute walk distance"},
                    "time": "16 weeks",
                },
                "claims": [
                    {
                        "id": "c0",
                        "subject": {"label": "aging"},
                        "relation": "decreases_expression",
                        "object": {"label": "AMPK activity", "hallmark": "deregulated_nutrient_sensing"},
                        "qualifiers": {"species": "human", "tissue": "skeletal muscle"},
                        "role": "premise",
                        "chain_role": "background",
                        "chain_roles": ["background"],
                        "link": "pathway",
                        "source_span": "AMPK activity declines in aged skeletal muscle",
                    },
                    {
                        "id": "c1",
                        "subject": {"label": "rapamycin"},
                        "relation": "activates",
                        "object": {"label": "AMPK", "hallmark": "deregulated_nutrient_sensing"},
                        "qualifiers": {"species": "human", "tissue": "skeletal muscle"},
                        "role": "mechanism",
                        "chain_role": "novel_contribution",
                        "chain_roles": ["mechanism", "novel_contribution"],
                        "link": "engagement",
                        "source_span": "selectively activates skeletal-muscle AMPK",
                    },
                    {
                        "id": "c2",
                        "subject": {"label": "rapamycin"},
                        "relation": "improves_healthspan_in",
                        "object": {"label": "older adults"},
                        "qualifiers": {"species": "human", "measure": "6-minute walk distance"},
                        "role": "outcome",
                        "chain_role": "outcome",
                        "chain_roles": ["outcome"],
                        "link": "outcome",
                        "source_span": "improves 6-minute walk distance in older adults",
                    },
                ],
                "decisive_experiment": {
                    "system": "human",
                    "endpoint": "function",
                    "duration_class": "months",
                    "design": "rct",
                    "control": "placebo",
                    "n_planned": 120,
                    "primary_outcome": "6-minute walk distance",
                    "duration": "16 weeks",
                    "decisive_contrast_span": "comparing oral compound-X 50 mg daily versus matching placebo capsules",
                    "target_engagement_span": "skeletal muscle phospho-AMPK measured at week 4 as target engagement",
                    "precision_status": "stated_for_contrast",
                    "tested_scope": "direct",
                    "span": exp_s1,
                },
                "proposed_alternatives": [
                    {
                        "id": "p1",
                        "subject": {"label": "expectation and clinic attention"},
                        "relation": "improves_healthspan_in",
                        "object": {"label": "6-minute walk distance"},
                        "rationale": "Supervised clinic visits and expectation can increase walk performance.",
                        "support_pmids": ["9"],
                        "on_positive": "eliminated",
                        "on_negative": "unchanged",
                        "conditional_on_negative": "eliminated",
                        "control_span": "matching placebo capsules",
                        "target_engagement_span": "skeletal muscle phospho-AMPK measured at week 4 as target engagement",
                        "loophole": "",
                        "loophole_ruled_out_why": "Double-blind matching placebo equalises clinic visits and expectation.",
                        "role": "alternative",
                    }
                ],
                "ai_role": "none",
            },
            "verifications": [
                {
                    "id": "c0",
                    "evidence": [
                        {
                            "source": "PubMed",
                            "record_id": "PMID:10",
                            "lab_or_cohort": "PMID:10",
                            "species": "human",
                            "quote": "AMPK phosphorylation is lower in aged human muscle.",
                            "quote_role": "finding",
                            "qualifiers_match": {"intervention_match": "exact"},
                            "relation_to_claim": "direct_support",
                            "design": "observational",
                            "n_total": 80,
                            "comparison": "between_groups",
                            "effect_class": "medium",
                        }
                    ],
                },
                {
                    "id": "c1",
                    "evidence": [
                        {
                            "source": "PubMed",
                            "record_id": "PMID:1",
                            "lab_or_cohort": "PMID:1",
                            "species": "mouse",
                            "quote": "Compound activation increased muscle p-AMPK two-fold.",
                            "quote_role": "finding",
                            "qualifiers_match": {"intervention_match": "same_class"},
                            "relation_to_claim": "direct_support",
                            "design": "animal",
                            "n_total": 40,
                            "comparison": "between_groups",
                            "effect_class": "large",
                        }
                    ],
                },
                {
                    "id": "c2",
                    "evidence": [
                        {
                            "source": "PubMed",
                            "record_id": "PMID:3",
                            "lab_or_cohort": "PMID:3",
                            "species": "human",
                            "quote": "mTOR/AMPK modulation improved walking performance in older adults.",
                            "quote_role": "finding",
                            "qualifiers_match": {"intervention_match": "same_class"},
                            "relation_to_claim": "direct_support",
                            "design": "rct",
                            "n_total": 120,
                            "comparison": "between_groups",
                            "effect_class": "medium",
                        }
                    ],
                },
            ],
            "alternatives": {
                "p1": {
                    "id": "p1",
                    "evidence": [
                        {
                            "source": "PubMed",
                            "record_id": "PMID:9",
                            "lab_or_cohort": "PMID:9",
                            "quote": "Placebo-controlled trials isolate expectation effects in walk tests.",
                            "quote_role": "finding",
                            "qualifiers_match": {"intervention_match": "exact"},
                            "design": "observational",
                            "n_total": 300,
                            "comparison": "between_groups",
                            "effect_class": "medium",
                        }
                    ],
                }
            },
            "implementation_readiness": {
                "resource_tier": "4_clinical_in_vivo",
                "overall_evidence_status": "confirmed_in_context",
                "component_checks": [
                    {
                        "component": "delivery_or_intervention",
                        "target_system": "human oral dosing",
                        "evidence_status": "confirmed_in_context",
                        "evidence_pmid": "",
                        "evidence_quote": "oral compound-X 50 mg daily versus matching placebo capsules",
                        "notes": "Standard oral capsule regimen stated in protocol.",
                    },
                    {
                        "component": "population_or_model",
                        "target_system": "older adults 65-80 years",
                        "evidence_status": "confirmed_in_context",
                        "evidence_pmid": "",
                        "evidence_quote": "120 older adults (65-80 years)",
                        "notes": "Community-dwelling older adult cohort.",
                    },
                    {
                        "component": "measurement_or_assay",
                        "target_system": "6-minute walk distance and week-4 muscle phospho-AMPK",
                        "evidence_status": "adjacent_only",
                        "evidence_pmid": "",
                        "evidence_quote": "skeletal muscle phospho-AMPK measured at week 4",
                        "notes": "Requires repeated needle muscle biopsy in older adults.",
                    },
                ],
            },
            "indicators": {"endpoint_clinical": "function", "trend_pubmed": 0.25, "ai_role": "none"},
            "paper_outcomes": [],
        },
        {
            "id": "S2",
            "hypothesis_text": (
                "Structured treadmill training upregulates PGC-1alpha in skeletal muscle and increases "
                "rotarod latency in aged mice."
            ),
            "experiment_text": exp_s2,
            "card": {
                "id": "S2",
                "hypothesis_type": "interventional",
                "claim_plain": "Structured treadmill training increases muscle PGC-1alpha and rotarod latency in aged mice.",
                "pico": {
                    "population": {"taxon": "Mus musculus", "label": "aged C57BL/6 mice", "strain": "C57BL/6", "sex": "both", "age_at_start": "20 months", "span": "aged C57BL/6 mice"},
                    "intervention": [{"label": "treadmill training", "type": "exercise", "regimen": "12 weeks", "span": "structured treadmill training"}],
                    "comparator": {"type": "none", "label": "sedentary cage control", "span": "versus sedentary cage control"},
                    "outcome": {"endpoint": "healthspan", "metric": "rotarod latency", "direction": "increase", "span": "primary outcome is rotarod latency"},
                    "time": "12 weeks",
                },
                "claims": [
                    {
                        "id": "c1",
                        "subject": {"label": "treadmill training"},
                        "relation": "increases_expression",
                        "object": {"label": "PGC-1alpha", "hallmark": "mitochondrial_dysfunction"},
                        "qualifiers": {"species": "mouse", "tissue": "skeletal muscle"},
                        "role": "mechanism",
                        "chain_role": "mechanism",
                        "chain_roles": ["mechanism"],
                        "link": "pathway",
                        "source_span": "upregulates PGC-1alpha in skeletal muscle",
                    },
                    {
                        "id": "c2",
                        "subject": {"label": "treadmill training"},
                        "relation": "improves_healthspan_in",
                        "object": {"label": "aged mice"},
                        "qualifiers": {"species": "mouse", "measure": "rotarod latency"},
                        "role": "outcome",
                        "chain_role": "outcome",
                        "chain_roles": ["outcome"],
                        "link": "outcome",
                        "source_span": "increases rotarod latency in aged mice",
                    },
                ],
                "decisive_experiment": {
                    "system": "mouse",
                    "endpoint": "biomarker",
                    "duration_class": "months",
                    "design": "other",
                    "control": "none",
                    "n_planned": 40,
                    "primary_outcome": "rotarod latency",
                    "duration": "12 weeks",
                    "decisive_contrast_span": "comparing structured treadmill training versus sedentary cage control",
                    "precision_status": "stated_for_contrast",
                    "tested_scope": "direct",
                    "span": exp_s2,
                },
                "proposed_alternatives": [
                    {
                        "id": "p1",
                        "subject": {"label": "handling stress and novelty arousal"},
                        "relation": "improves_healthspan_in",
                        "object": {"label": "rotarod latency"},
                        "rationale": "Daily handling in the treadmill arm vs unhandled cage control can alter arousal and motor coordination.",
                        "support_pmids": ["12"],
                        "on_positive": "eliminated",
                        "on_negative": "unchanged",
                        "control_span": "sedentary cage control",
                        "loophole": "Passive sedentary cage control does not match daily handling and apparatus exposure.",
                        "loophole_ruled_out_why": "",
                        "role": "alternative",
                    }
                ],
                "ai_role": "none",
            },
            "verifications": [
                {
                    "id": "c1",
                    "evidence": [
                        {
                            "source": "PubMed",
                            "record_id": "PMID:11",
                            "lab_or_cohort": "PMID:11",
                            "species": "mouse",
                            "quote": "Endurance treadmill training elevated muscle PGC-1alpha in aged mice.",
                            "quote_role": "finding",
                            "qualifiers_match": {"intervention_match": "exact"},
                            "relation_to_claim": "direct_support",
                            "design": "animal",
                            "n_total": 32,
                            "comparison": "between_groups",
                            "effect_class": "large",
                        }
                    ],
                },
                {"id": "c2", "evidence": []},
            ],
            "alternatives": {
                "p1": {
                    "id": "p1",
                    "evidence": [
                        {
                            "source": "PubMed",
                            "record_id": "PMID:12",
                            "lab_or_cohort": "PMID:12",
                            "quote": "Repeated experimenter handling increases rotarod performance in mice.",
                            "quote_role": "finding",
                            "qualifiers_match": {"intervention_match": "exact"},
                            "design": "animal",
                            "n_total": 48,
                            "comparison": "between_groups",
                            "effect_class": "medium",
                        }
                    ],
                }
            },
            "implementation_readiness": {
                "resource_tier": "2_animal",
                "overall_evidence_status": "confirmed_in_context",
                "component_checks": [
                    {
                        "component": "delivery_or_intervention",
                        "target_system": "aged C57BL/6 mice treadmill protocol",
                        "evidence_status": "confirmed_in_context",
                        "evidence_pmid": "",
                        "evidence_quote": "comparing structured treadmill training versus sedentary cage control for 12 weeks",
                        "notes": "Standard rodent treadmill protocol.",
                    },
                    {
                        "component": "population_or_model",
                        "target_system": "aged C57BL/6 mice",
                        "evidence_status": "confirmed_in_context",
                        "evidence_pmid": "",
                        "evidence_quote": "n=40 aged C57BL/6 mice",
                        "notes": "Standard aged mouse strain.",
                    },
                    {
                        "component": "measurement_or_assay",
                        "target_system": "rotarod latency",
                        "evidence_status": "confirmed_in_context",
                        "evidence_pmid": "",
                        "evidence_quote": "primary outcome is rotarod latency",
                        "notes": "Standard motor coordination assay.",
                    },
                ],
            },
            "indicators": {"endpoint_clinical": "biomarker", "trend_pubmed": 0.1, "ai_role": "none"},
            "paper_outcomes": [],
        },
    ]


def _method_doc(name: str) -> Path:
    """Superseded method documents live in the archive (moved 2026-12); the kit still carries them."""
    current = ROOT / "docs" / "method" / name
    return current if current.exists() else ROOT / "archive" / "docs" / "method" / name


def build_kit(out_zip: Path, cutoff: str) -> dict:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    pkg_root = ROOT / "hyparena"
    cfg_root = ROOT / "configs"

    included: list[str] = []
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        def _writestr(arcname: str, text: str) -> None:
            zf.writestr(arcname, text.encode("utf-8"))
            included.append(arcname)

        def _writefile(src: Path, arcname: str) -> None:
            zf.write(src, arcname)
            included.append(arcname)

        _writestr("README.md", _readme_md(cutoff))
        _writefile(ROOT / "docs" / "method" / "manual.md", "manual.md")
        _writefile(_method_doc("changelog-v4.4.md"), "changelog-v4.4.md")
        _writefile(_method_doc("changelog-v4.3.md"), "changelog-v4.3.md")
        _writefile(_method_doc("changelog-v4.2.md"), "changelog-v4.2.md")
        _writefile(_method_doc("changelog-v4.1.md"), "changelog-v4.1.md")
        _writefile(_method_doc("changelog-v4.0.md"), "changelog-v4.0.md")
        _writefile(ROOT / "docs" / "method" / "judge-instructions-v4.1.md", "judge-instructions-v4.1.md")
        _writefile(_method_doc("dossier-instructions-draft.md"), "dossier-instructions-draft.md")
        _writestr("requirements.txt", REQUIREMENTS_TXT)
        _writestr("calculate.py", CALCULATE_PY)
        _writestr("make_report.py", MAKE_REPORT_PY)
        _writestr("example_cases.json", json.dumps(_example_cases(), ensure_ascii=False, indent=2) + "\n")

        for cname in CONFIG_FILES:
            _writefile(cfg_root / cname, f"configs/{cname}")

        for path in sorted(pkg_root.rglob("*")):
            if path.is_dir():
                continue
            if "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
                continue
            rel = path.relative_to(ROOT).as_posix()
            _writefile(path, rel)

    sha256 = hashlib.sha256(out_zip.read_bytes()).hexdigest()
    return {
        "zip_path": str(out_zip),
        "n_files": len(included),
        "size_bytes": out_zip.stat().st_size,
        "sha256": sha256,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, type=Path, help="Output .zip path")
    ap.add_argument("--cutoff", default="2026-11-28", help="Default YYYY-MM-DD cutoff shown in README and examples")
    args = ap.parse_args()
    info = build_kit(args.out, args.cutoff)
    print(json.dumps(info, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
