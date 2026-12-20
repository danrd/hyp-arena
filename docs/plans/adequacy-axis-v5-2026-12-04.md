# План кандидата v5: выделение ординальной оси адекватности (`adequacy`) и развязка множителей на `I`

**Статус:** проект-кандидат (зафиксирован 2026-12-04; не меняет замороженный `Method v4.4` до проверки на отложенном бенчмарке).  
**База сравнения:** замороженный `Method v4.4` (`ef92947`).  
**Связь с предыдущими планами:** прямое развитие [плана калибровки от 1 декабря 2026 года](../../archive/docs/scoring-similarity-surrogates-informativeness-2026-12-01.md) (разделы 2–3) и выводов стресс-теста `v4.3 → v4.4`.

---

## 1. Проблема в `Method v4.4`

В `Method v4.4` ось информативности `I` (`rules_v4._align_informativeness_v42`) объединяет три разнородные сущности через пять ручных множителей поверх `I_trial`:

1. **Различение конкурирующих альтернатив (`I_trial`)** — способность опыта закрыть подтверждённые литературой альтернативы ($I_{\text{trial}} = \frac{\sum a_g d_g}{\sum a_g + 0.50}$).
2. **Адекватность эксперимента заявленному тезису** — прямота проверки (`tested_scope`), трансляционный зазор (`× 0.50` для животных/клеток под организменный тезис о людях, `× 0.75` для `human ex vivo prerequisite`, `× 0.50` для `unclear`), методическая чистота протокола (`threats.checklist_diagnostic`), статистическая точность (`precision_diagnostic`, `pseudoreplication_risk`) и внешняя валидность (`external_validity_flags`). При этом только трансляционный зазор входит в число `I` (через ручные коэффициенты), а остальные три компонента адекватности остаются диагностическими.
3. **Техническая реализуемость (`readiness`)** — `UNOBTAINABLE_MODEL_I_FACTOR = 0.25` и `UNVALIDATED_COMPONENT_I_FACTOR = 0.50` дублируют в `I` штраф, который уже учтён в `feasibility`.

Следствия:
- пять ручных коэффициентов (`0.25 / 0.50 / 0.75`) не выводятся из категорийного ранжира (нарушают принцип ASPID «категории вместо произвольных коэффициентов»);
- `I` перестаёт иметь чистую интерпретацию (низкое `I` может означать одновременно и слабую дискриминацию альтернатив, и неготовую модель, и трансляционный разрыв);
- `precision_diagnostic`, `threats.worst_domain_risk` и `external_validity_flags` вычисляются кодом, но не сведены в единую содержательную грань.

---

## 2. Предлагаемая декомпозиция (три ортогональные оси эксперимента)

Рядом с осями самой гипотезы (`chain_state`, `N`, `W`) эксперимент описывается ровно тремя непересекающимися осями:

### 2.1. Информативность различения `I` (`I_trial`, `[0, 1]`, без внешних множителей)
- `I` равно чистому сглаженному дедуплицированному `I_trial` без пяти глобальных множителей Шага 3.
- Трансляционный разрыв, незакрытые лазейки и «пилот-подставки» влияют на `I` **локально на уровне конкретных альтернатив**:
  - несозданный/пилотный инструмент не даёт `eliminated` (`PILOT_PLACEHOLDER_RE`, уже в `v4.4`);
  - для межвидового переноса альтернатива «механизм/эффект не переносится на целевой вид» остаётся открытой ($d = 0$) и снижает `I_trial` через знаменатель естественным образом.
- Для нулевого исхода (`on_negative`) `ground_discrimination_v4` согласуется с `precision_diagnostic`: безусловный кредит за нуль даётся только при `null_inference_supported == True` и отсутствии `pseudoreplication_risk` (а не только по строковому флагу `precision_status == "stated_for_contrast"`).

### 2.2. Адекватность эксперимента тезису `adequacy` (новая 5-уровневая ординальная ось ASPID)
Ординальная лестница без ручных коэффициентов (ASPID сам сэмплирует все монотонные отображения категорий в `[0, 1]`):

| Уровень | Критерий присвоения (детерминированный по коду) |
|---|---|
| **`flawed`** | Критический структурный дефект протокола или неготовность к запуску: `readiness_score == 0.0` или `has_unobtainable_model` (несозданный инструмент / пилот-подставка / недостижимая модель / `unjustified_risk_in_healthy_older`), **или** `precision_diagnostic.pseudoreplication_risk == True`, **или** `tested_scope == "unclear"`, **или** отсутствие контрольной группы (`arm_count <= 1` / `design == "single_arm"` / `control == "none"`), **или** явное нарушение методического контроля (`violated` в исправленном `threats_v5_diagnostic`, где `unreported` отделено от `violated`). |
| **`indirect_animal`** | Нет дефекта `flawed`, но организменный тезис о людях проверяется в нечеловеческой системе (`mouse / rat / worm / fly / cells`), **либо** `external_validity_flags` содержит `nam_systemic_extrapolation`. |
| **`indirect_human_proxy`** | Нет дефекта `flawed` и не нечеловеческая система под человеческий тезис, но опыт — прокси-ступень: `human ex vivo` / органоид под организменный тезис о людях, **или** `tested_scope == "prerequisite"`, **или** `external_validity_flags` содержит `unvalidated_surrogate`. |
| **`direct_partial`** | Прямая проверка тезиса (`direct`, без критических дефектов и псевдорепликации), но отсутствует заданный целевой порог эффекта (`tier != "protocol_target"`, а для `mcid_catalog` — недостаточно мощности `precision_class == "underpowered_for_typical"` или `null_inference_supported == False`), **либо** присутствуют некритические флаги внешней валидности (`single_sex`, `young_healthy_for_ageing`). |
| **`direct_rigorous`** | Прямая проверка тезиса (`direct`), без дефектов `flawed`, `null_inference_supported == True` при `tier == "protocol_target"` (либо `tier == "mcid_catalog"` с `precision_class` не `underpowered_for_typical` / `unknown`) и без флагов внешней валидности. |

*Важно (проверено на стенде калибровки 2026-12-06):*
- Старый `threats.worst_domain_risk == "high"` из [threats.py](../../hyparena/alternatives/threats.py) **исключён** из `flawed`: в текущей реализации он математически равен константе `"high"` на 100% экспериментов всех 4 систем (из-за необработанного `multiplicity` и `>= 2 weakened -> high` у людей и потолка `"weakened"` в доклинике). Вместо него вводится разделение `addressed / unreported / violated`, где в `flawed` попадает только доказанное `violated`.
- Добавление голого числа `N = 24` (`12 vs 12`) без MDE — даже на конечной точке из каталога `mcid_catalog` (`precision_class == "underpowered_for_typical"`) — **не** поднимает гипотезу из `direct_partial` в `direct_rigorous`.

### 2.3. Реализуемость `feasibility` (`[0, 1]`, одна ось — без расщепления, строго монотонная)
- **Принято решение не рассекать `feasibility` на две оси (`readiness` и `resource_cost`):** лишние крупные характеристики усложняют иерархию ASPID и восприятие отчёта.
- **Выравнивание шкал внутри `feasibility` (единый шаг `0.25`, без кривых `0.9 / 0.85` и без костыльных множителей `0.90 / 0.82`):**
  - `system` (по `resource_tier`): `1_in_vitro` (`data_analysis / cells / yeast`) = `1.00`, `2_animal` (`worm / fly / mouse / rat`) = `0.75`, `3_human_ex_vivo_or_pilot` = `0.50`, `4_clinical_in_vivo` = `0.25`.
  - `duration`: `weeks = 1.00`, `months = 0.75`, `years = 0.50`, `decades = 0.25`.
  - `modality` (уже в `v4.4`): `non_invasive = 1.00`, `oral_or_device = 0.75`, `invasive_procedure = 0.50`, `gene_or_cell = 0.25`.
  - `arms` (вместо произвольного множителя `0.90 / 0.82` — такая же ровная компонента среднего): `1–2` руки = `1.00`, `3` руки = `0.75`, `4` руки = `0.50`, `5+` рук = `0.25`. **Никогда не исключается из знаменателя** (условный пропуск `arms` при `population_or_model = insufficient` нарушает монотонность: ухудшение модели при `arms = 0.25` повышало `feasibility` с `0.65` до `0.75` и поднимало место в `funding` на `+2..+4` позиции; этот баг также присутствовал в `v4.4` через пропуск `ARM_BURDEN_MULT`).
  - `readiness` (по слабому звену, `ChEMBL` / `ClinicalTrials.gov` + `implementation_readiness/v2` + запрет пилот-подставок и `> 3×` редких органов): `confirmed_in_context = 1.00`, `adjacent_only = 0.50`, `insufficient = 0.00`. Ноль строго зарезервирован для неподтверждённой готовности и `safety_flags`.
- **Единственное правило крайнего случая (`readiness == 0.0`):** при `readiness == 0.0` итоговое 5-компонентное среднее умножается на `0.5` (`[0.10, 0.40]`), при `readiness > 0` формула не трогается (`r = 0.5 → [0.30, 0.90]`, `r = 1.0 → [0.40, 1.00]`). Доказано на полной решётке из 768 состояний (3072 перехода): **0 нарушений монотонности**, закрывает хак «несозданный инструмент в чашке > готовое клиническое РКИ» и не склеивает хвост `r = 0` в плоскую константу.
- **Отказ от `align_human` внутри `feasibility`:** при наличии разделения `indirect_animal < indirect_human_proxy` в `adequacy` дополнительный подгон `system/duration` в `feasibility` оказался вреден — он ломает монотонность при деградации `tested_scope: prerequisite -> unclear` (как в `v4.4`) и завышает коллинеарность `rho(adequacy, feasibility)` с `+0.45` до `+0.82` (выше порога допуска `0.75`).
- **Потенциальная опасность остаётся трёхуровневой:**
  1. крайнее отсечение `gate = "filtered"` (`unsafe_protocol`) — только для живых людей при `irreversible_no_ltfu`;
  2. потолок `readiness` (`0.0` или `0.5`) — для живых людей при `unjustified_risk_in_healthy_older` и `on_target_pleiotropy` (в зависимости от наличия титрования/мониторинга);
  3. базовая тяжесть и априорный профиль риска модальности (`MODALITY_COST`: `1.00 / 0.75 / 0.50 / 0.25`) — для всех систем.

---

## 3. Профили ASPID и отвергнутые альтернативы

- **Предварительное размещение `adequacy` в профилях (подлежит проверке по `admission rule` на данных):**
  - `evidence`: `[[chain_state], [I, adequacy], [W], [best_design_outcome, independent_outcome, endpoint_clinical]]`
  - `funding`: `[[chain_state], [feasibility], [I, adequacy, W], [trend_pubmed, ai_role, N], [endpoint_clinical, best_design_outcome, independent_outcome]]`
  - `frontier`: `[[N], [chain_state], [I, adequacy], [feasibility], [W]]`
- **Отвергнутые альтернативы:**
  1. *Ввести ручной коэффициент `0.85×` на `I` за `precision_diagnostic == unknown`:* отвергнуто — произвольный коэффициент, на доклинических пулах без MDE воспроизводит бонус за голое `18+18`.
  2. *Вынести `precision_diagnostic` в отдельный индикатор ASPID сам по себе:* отвергнуто — в отрыве от `tested_scope` и `threats` поощряет шаблонные `N` без MDE.
  3. *Сдвигать `W` (`scope`) вниз для мышиных/клеточных тезисов:* отвергнуто — `W` измеряет биологический масштаб явления (`local < organ < hallmark`), а прямота проверки тезиса относится к `adequacy`.
  4. *Учитывать `risk_domains` опубликованных статей в весе `record_weight_v36` до проверки на бенчмарке:* отложено — в абстрактах без полных текстов домены смещения часто отсутствуют (`unknown`); проверять только на ретроспективном бенчмарке с реальными исходами.
  5. *Рассечь `feasibility` на две отдельные оси (`readiness` и `resource_cost`) в профилях ASPID:* отвергнуто — увеличивает число крупных осей в иерархии и усложняет восприятие; вместо этого внутри единой `feasibility` выравниваются все шкалы (`0.25`-шаг) и отдельно проверяется поведение крайних случаев (`readiness = 0.0`) на пересчёте сохранённых отчётов.

---

## 4. Двухэшелонный детерминированный стенд калибровки и результаты (2026-12-06)

Вместо платных LLM-прогонов формульная часть калибруется детерминированным двухэшелонным стендом ([calibration_bench.py](../../scripts/calibration/calibration_bench.py), регрессионный тест [test_calibration_bench_e1.py](../../tests/whole_system/test_calibration_bench_e1.py)):

1. **Эшелон 1 (синтетический, в публичном `hyp-arena`):**
   - **Suite 1A (монотонность):** 24 одношаговых ухудшения параметров (включая пару рецензента `population_or_model: confirmed → insufficient` при `delivery = insufficient, arms = 0.25`), проверка и скалярных осей, и рангов ASPID `funding / evidence / frontier`.
   - **Suite 1B (18 adversarial-хаков):** несозданный инструмент в чашке vs готовое РКИ, 40 донорских сердец, мышиный перескок vs `human ex vivo` vs РКИ, голое `N = 24`, пилот-подставка, одногрупповой опыт, псевдорепликация, `safety_flags`, лестницы `modality` и `arms`, правило допуска ASPID, невырожденность `worst_domain_risk`.
   - **Suite 1C (полная решётка `feasibility`):** все `4 × 4 × 4 × 4 × 3 = 768` состояний (`3072` соседних перехода).
2. **Эшелон 2 (курируемый банк реальных карточек, в приватном `longevity-kg`):**
   - Фиксированный диверсифицированный банк из 32 реальных гипотез (`reviews/benchmarks/calibration-bank-e2-2026-12-06/bank_cases.json`), отобранных из не-holdout пулов (`Sol-20 v4.0`, `v3-vs-v5`, `v5-vs-v6`, `H01–H20 v4.4`) + регрессия по полным пулам со сверкой против сохранённых `Judge v4 / v4.1`. Отложенные наборы `holdout-*` и новый ретроспективный бенчмарк по реестрам (`benchmark-main-2026-12-02`) остаются нетронутыми для финальной проверки.
3. **Зафиксированные результаты первого прогона стенда (2026-12-06):**
   - **Кандидат `v5_fixed_threats`:** **24/24** монотонность (`0` нарушений), **18/18** adversarial-хаков, **0/3072** нарушений на 768-состоянии решётки; на Эшелоне 2 (32 реальных кейса) `adequacy` распределена по всем 5 уровням (`direct_rigorous: 10, direct_partial: 5, indirect_human_proxy: 5, indirect_animal: 4, flawed: 8`), коллинеарность в допуске (`rho(adequacy, I) = -0.18`, `rho(adequacy, feasibility) = +0.45`), все 3 недостижимые модели в нижней четверти (`#26/#29/#32`), `Judge` Spearman на `Sol-20 v5-vs-v6` вырос с `v4.4` (`-0.032 / +0.391 / -0.304`) до `+0.182 / +0.595 / -0.150`, на `H01–H20` — `evidence +0.232 → +0.275`.
   - **Стенд автоматически поймал 3 реальных бага в замороженном `v4.4`:** (а) нарушение монотонности при `readiness.model: confirmed → insufficient` из-за пропуска `ARM_BURDEN_MULT`; (б) нарушение монотонности при `tested_scope: prerequisite → unclear` из-за отключения `_is_human_prerequisite`; (в) лазейка `mcid_catalog` в `precision_diagnostic`, дававшая `null_inference_supported = True` при недомощном `12 vs 12` (`underpowered_for_typical`).
   - **Вневыборочная проверка на 129 реальных испытаниях ClinicalTrials.gov (`calibration` 72 + `prospective` 57, офлайн-пересчёт 2026-12-06):**
     - `calibration (n = 72)`: `worst_domain_risk_v5` = `{'low': 15, 'some_concerns': 31, 'high': 26}` (вместо `{'high': 72}` в `v4.4`); `adequacy` = `{'direct_partial': 45, 'flawed': 26, 'direct_rigorous': 1}`; коллинеарность нулевая (`rho(adequacy, I_v5) = +0.038`, `rho(adequacy, feasibility_v5) = -0.036`, `rho(adequacy, chain_state) = -0.002`).
     - `prospective (n = 57)`: `worst_domain_risk_v5` = `{'low': 15, 'some_concerns': 28, 'high': 14}` (вместо `{'high': 57}`); `adequacy` = `{'direct_partial': 40, 'flawed': 14, 'direct_rigorous': 3}`; коллинеарность в строгом допуске (`rho(adequacy, I_v5) = +0.186`, `rho(adequacy, feasibility_v5) = +0.124`, `rho(adequacy, chain_state) = -0.006`).
     - *Ограничение:* новый реестровый бенчмарк `benchmark-main-2026-12-02` в `longevity-kg` ещё находится на этапе сбора источников (LLM-прогон по нему не выполнялся); после его прогона `v5.0` будет проверен и на его реальных исходах.
4. **Интеграция в пайплайн и UI (выполнено 2026-12-06):** `method: v5` подключён в `pipeline.py` (`configs/runs/v5-flash.yaml`), `on_negative` в `ground_discrimination_v4` согласован с `precision_diagnostic` (`null_inference_supported` + отсутствие `pseudoreplication_risk`), в `DecisiveExperiment` и `normalize_card/v20.j2` добавлены структурные поля (`blinding`, `randomization`, `specificity_control`), а в `report_html.py` / `report_v2.py` / `pool_report_v2.html` выведены `adequacy`, `adequacy_reasons`, `worst_domain_risk`, `strongest_open_competitor`, `external_validity_flags` и разбивка `feasibility_v5`.
