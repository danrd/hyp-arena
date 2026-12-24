# Мастер-дашборд проекта (`docs/plans/`)

Оперативная сводка по всем 9 направлениям работы. **Главным источником знаний, вариантов и планов по каждой задаче служит её спецификация в [`docs/spec/`](../spec/README.md)** (шаблон — [`_template.md`](../spec/_template.md)). В этой папке лежат только этот дашборд и компактный оперативный журнал хода работы ([`graph-log.md`](graph-log.md)). Завершённые и вытесненные датированные планы перенесены в [`archive/docs/plans/`](../../archive/README.md#реестр-архива).

См. также: [Каталог главных спеков](../spec/README.md) · [Боевой метод (`docs/method/`)](../method/README.md) · [Замороженные протоколы (`specs/`)](../../specs/README.md) · [Бенчмарки этапов](../validation/benchmarks/README.md) · [Отложенное (`backlog.md`)](../backlog.md).

---

## Срез по направлениям (на 24 декабря 2026)

| Направление | Главный спек (SSOT) | Сделано | Делается сейчас | Следующий шаг |
|---|---|---|---|---|
| **1. Верификация графа** | [`independent-verification.md`](../spec/independent-verification.md) *(v1.3)* | Приёмка `point_admission`, `audit recheck`, опоры `mechanism_rules=2` (`bc2aca5`); пилоты B2, CRAFT/AMR, Level 0 CT.gov, `species_seams` | Разобрано распределение приёмки `import-1` (`0/6 717` результатов `accepted`), выделены классы A–D | Разделить тяжесть A–D в новом профиле приёмки, проверить выборку B/C/D; NLI только в диагностическую очередь механизмов |
| **2. Внешние БЗ и онтологии** | [`external-knowledge-integration.md`](../spec/external-knowledge-integration.md) *(v1.3)* | `kg-external.db` v1.2 (6 онтологий, SIGNOR/Reactome/ChEMBL, CT.gov v2 × 20 443 NCT, Retraction Watch, DrugAge/ITP/Open Genes) с `as_of(T)` | Разбор покрытия `P2` и сверки `CT.gov ↔ Tier 1` (`8` вторичных статей нейтральных РКИ) | Ввести привязку `study_id` и роли отчёта; разделить в отчёте «нет выпуска на T» и «нет совпадений» |
| **3. Нормализация** | [`normalization.md`](../spec/normalization.md) *(v1.1)* | `hyparena/normalization/`, `validate.py --evidence`, границы цитат в ридере и графе | Синтетические серии P1 и фразовые грамматики приостановлены; фокус на реальных извлечениях | Проверить происхождение чисел в приоритетном списке и согласовать с классами приёмки `v1.3` |
| **4. Корпус, Tier 0–3 и разметка** | [`corpus-and-annotation.md`](../spec/corpus-and-annotation.md) *(v1.1)* | Tier 0 (`2,82 млн`, манифест, `SHA-256`, `benchmark_guard` `24 821`, `3 822/3 822` дат `2027`); Tier 1 (`54 721` CC-BY РКИ); `annotation_queue` (`801` PMID); `graph_mcp` | Замер Tier 0 + `MedCPT-CE` (24.12, `\$0`) пройден; размечено `292` полных текста | Опциональное подключение `Tier 0 (K=100)` перед `MedCPT-CE`; разметка Tier 1 по очереди (`P0/P1` → РКИ с результатами CT.gov); Tier 2 — по запросу |
| **5. Поиск и локальный ридер** | [`search-and-reading.md`](../spec/search-and-reading.md) *(v1.2)* | `unified_medcpt` + **опциональный Tier 0 (`K=100`) + `Balanced CE+BM25+T0` + GPU DirectML/CUDA** в коде (`0,611` @ 80, holdout `0,660`, `30/30` исп.); `MedGemma-2-E4B` прошла `holdout_v2`; баг `unrelated` закрыт | Проектирование 2-ступенчатого ридера (`v24_lean` → RoB) и набора QLoRA по `P1–P4` | Прогон `MedGemma-2-E4B` на Pack 16/25 и QLoRA по `P1–P4` |
| **6. Эволюция метода (`v5 → v6`)** | [`method-evolution.md`](../spec/method-evolution.md) *(v6.0)* | Method v5 (оси `I / adequacy / feasibility`) и v6.0 (`B1–B7`, `hype_momentum`, `unposted_trials`, `strong_refutation`) в коде (`907` тестов) | Подготовка большого бенчмарка `v6.0` и проработка открытых развилок `D1–D5` | Прогнать большой бенчмарк `v6.0`; по итогам закрыть `D1–D5` и вывести диагностические флаги в HTML-отчёт |
| **7. Генерация и судейство** | [`generation-and-evolution.md`](../spec/generation-and-evolution.md) *(v1.0)* | Пилоты `v5–v8`; реализован промпт `v9` (`A9/BS9`); заморожен протокол `Anthropic Conjectures` (`T1–T4`) | Сбор `Tier 1a/1b` Conjectures в `longevity-kg`, проектирование нейтрального переписчика (`T3`) | Прогнать `T1–T3` на Conjectures (`Spearman ≥ 0,70`) и слепой пилот `v5 vs v9` (Sol) |
| **8. Мониторинг и радар трендов** | [`monitoring-and-trends.md`](../spec/monitoring-and-trends.md) *(v1.3)* | `M0` (`annotation_queue` `801 → 1 516`, `0` утечек) + `M1` (RTX 4060 Ti `tier0_delta.faiss`: `50,6 с`, `self-recall@1 = 1,0`) + **`M2` (4 детектора: OpenAlex, NIH RePORTER, HN/Wikimedia, кластеры `tier0_delta`, `8 577` «тихих» РКИ, `11` репликаций, `14/14` тестов)** | Проверена 1/2 нед. `M2` (`digest-2026-W52.md`) | **M3:** локальный автоматизм по расписанию (Windows Task Scheduler / `/schedule`) + 2-я контрольная неделя `M2` |
| **9. Связка системы знаний** | [`knowledge-system.md`](../spec/knowledge-system.md) *(v0.5)* | Проверены связи между обновлениями, прогонами, индексами и графом; локальный просмотрщик графа; единый проход обновления с выпуском данных (K1); названия и идентификаторы (K2); доступ моделей с датой и выпуском (K3); теневой граф и приём прогонов (K4); первый проход на ПК и аудит стыков; ISRCTN и CTIS в поиске по реестрам | Вторая проба формы чтения не засчитана, ожидается третья (F3) | Второй проход на ПК по плану `longevity-kg/tools/kg/README.md`; решение о 30 гипотезах и о хостинге |

---

## Оперативные журналы

- **[`graph-log.md`](graph-log.md)** — хронология измерений и решений по графу знаний, верификации, внешним БЗ и корпусу Tier 0–1 (1 строка = 1 завершённый шаг с датой, знаменателем и выводом).
