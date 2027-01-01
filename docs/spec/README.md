# Главные спецификации направлений (`docs/spec/`)

Эта папка — **единая точка входа (SSOT)** по всем рабочим направлениям развития системы. Каждая живая спецификация объединяет в одном файле:
1. верхний срез **«Сделано / Делается сейчас / Следующий шаг»** (`§0`);
2. таблицу **открытых предложений, вариантов и взглядов** разных сессий и моделей (`§1`);
3. принципы, архитектуру/контракты, поэтапный план с критериями `Go/No-Go` и сводку проверенных замеров.

> **Правило старта задачи для агентов:** любая новая задача начинается с чтения соответствующего главного спека ниже (+ при необходимости актуального YAML в [`specs/`](../../specs/README.md) и журнала [`docs/plans/graph-log.md`](../plans/graph-log.md)). Новые предложения, альтернативы и итоги замеров вносятся прямо в главный спек и журнал, без создания параллельных датированных планов в `docs/plans/`. Шаблон для новых спеков — [`_template.md`](_template.md).

См. также: [Боевой метод (`docs/method/`)](../method/README.md) · [Мастер-дашборд проекта (`docs/plans/`)](../plans/README.md) · [Замороженные протоколы (`specs/`)](../../specs/README.md) · [Архив (`archive/`)](../../archive/README.md).

---

## Активные главные спецификации (10 направлений)

| № | Направление | Главный спек | Версия / статус | Оперативный журнал / протоколы |
|---|---|---|---|---|
| 1 | **Независимая проверка разметки и графа** | [`independent-verification.md`](independent-verification.md) | `v1.3` · принято частично (приёмка в `main`, классы A–D в работе) | [`graph-log.md`](../plans/graph-log.md) · [`biomedical-events.md`](../validation/biomedical-events.md) |
| 2 | **Внешние базы знаний и онтологии** | [`external-knowledge-integration.md`](external-knowledge-integration.md) | `v1.3` · принято частично (`kg-external.db` v1.2, привязка `study_id` в работе) | [`graph-log.md`](../plans/graph-log.md) · [`graph-pilot-2026-12-22.yaml`](../../specs/system/graph-pilot-2026-12-22.yaml) |
| 3 | **Нормализация и сопоставление текста** | [`normalization.md`](normalization.md) | `v1.1` · принято частично (`hyparena/normalization/`, `validate.py --evidence`) | [`normalization-benchmark.md`](../validation/normalization-benchmark.md) · [`normalization-2026-12-17.yaml`](../../specs/system/normalization-2026-12-17.yaml) |
| 4 | **Корпус статей, Tier 0–3, очередь и обмен с графом** | [`corpus-and-annotation.md`](corpus-and-annotation.md) | `v1.1` · в работе (Tier 0 манифест и `S2` закрыты, Tier 1 разметка по очереди) | [`graph-log.md`](../plans/graph-log.md) · `longevity-kg/pool/` |
| 5 | **Поиск литературы и специализированный ридер** | [`search-and-reading.md`](search-and-reading.md) | `v1.2` · принято частично (опц. Tier 0 + GPU DirectML + `MedCPT-CE` в коде; `MedGemma-2-E4B` готова к QLoRA) | [`benchmark-search-2026-11-12.yaml`](../../specs/search/benchmark-search-2026-11-12.yaml) · [`benchmark-reading-2026-11-12.yaml`](../../specs/reading/benchmark-reading-2026-11-12.yaml) |
| 6 | **Эволюция метода оценки (`v5 → v6 → v6.x`)** | [`method-evolution.md`](method-evolution.md#v62) | v6.1 по умолчанию, [кандидат v6.2 в pipeline и отчёт](method-evolution.md#v62-pipeline), [T15 и регрессия](method-evolution.md#v62-pipeline-order), [v6.2a](method-evolution.md#v62a-f5) в отдельном режиме. [Пороги и выбор исхода D6](method-evolution.md#v62a-boundaries) · [Проверка цитат P2a](method-evolution.md#v62a-interval-audit) · [Повтор D6](method-evolution.md#v62a-routes) · [Альтернативы и новизна](method-evolution.md#v62a-alternative-routes) · [Снятие публикации](method-evolution.md#v62a-publication-removal) | [Протокол v6.2](../../specs/scoring/v62-evidence-2026-12-29.yaml) · [Мануал](../method/manual.md) |
| 7 | **Генерация, эволюция гипотез и судейство** | [`generation-and-evolution.md`](generation-and-evolution.md) | `v1.0` · в работе (`v9` реализован, `Conjectures` и нейтральный судья в плане) | [`generation-arena.md`](../validation/generation-arena.md) · [`anthropic-conjectures-2026-12-18.yaml`](../../specs/data/anthropic-conjectures-2026-12-18.yaml) |
| 8 | **Непрерывный мониторинг и радар трендов** | [`monitoring-and-trends.md`](monitoring-and-trends.md) | `v1.6` · общая очередь кандидатов из реестров; **`M0 + M1 + M2` в коде**, отбор отчётов испытаний отдельно; 1/2 нед. `M2` проверена, `M3` (расписание) выключено | [`graph-log.md`](../plans/graph-log.md) · `longevity-kg/tools/monitor/` · `tools/tier0/delta.py` |
| 9 | **Связка системы знаний** | [`knowledge-system.md`](knowledge-system.md) | `v0.8` · K1–K6 в коде, выпуск `2026-12-25-r2` на ПК; далее миграция, второй чистый проход, решения из §5.8; хостинг выбран, не развёрнут | [`graph-log.md`](../plans/graph-log.md) · `longevity-kg/tools/kg/viewer.py` |
| 10 | **Прогноз по карточкам испытаний** | [`forecast-contour.md`](forecast-contour.md) | `v0.4` · протокол ждёт утверждения, прогонов не было | [`graph-log.md`](../plans/graph-log.md) |

---

## Стабильные и исторические справочники (Reference)

Эти файлы описывают базовые форматы, математику и каталоги источников. Они **не** заменяют актуальный боевой метод в [`docs/method/`](../method/README.md) и живые спеки выше.

| Файл | Статус | Что внутри |
|---|---|---|
| [`aggregation-spec.md`](aggregation-spec.md) | **Stable Reference** | Математическая спецификация АСПИД/МРСП и SMAA (выборка весов, ограничения предпочтений). |
| [`hypothesis-card-spec.md`](hypothesis-card-spec.md) | **Legacy v2 Schema Reference** | Исходная схема карточки гипотезы и закрытый словарь отношений (актуальный скоринг — в [`method-evolution.md`](method-evolution.md) и [`docs/method/`](../method/README.md)). |
| [`data-sources.md`](data-sources.md) | **Catalog Reference** | Обзор внешних API/БЗ и классификация типов свидетельств `A–F` (правила подключения в граф — в [`external-knowledge-integration.md`](external-knowledge-integration.md)). |
