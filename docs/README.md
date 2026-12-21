# Документация `hyp-arena`

Карта документации проекта. Главная точка входа — [README.md](../README.md).

| Папка / файл | Что внутри |
|---|---|
| [`method/`](method/README.md) | Описание метода оценки гипотез: сводный мануал (`manual.md`), схема этапов (`steps.md`), поэтапные мануалы (`card`, `search`, `reading`, `evidence`, `novelty`, `alternatives`, `ranking`, `versions`), цены и модели (`cost-and-models.md`), инструкция судьи (`judge-instructions-v4.1.md`), журнал изменений (`changelog.md`) |
| [`spec/`](spec/) | Технические спецификации форматов и контрактов: карточка гипотезы, обмен статьями (`paper-exchange.md`), нормализация (`normalization.md`), источники данных и агрегация; предложения v1.1 от 21.12 — независимая проверка разметки (`independent-verification.md`) и интеграция внешних баз знаний (`external-knowledge-integration.md`) |
| [`validation/`](validation/testing.md) | Протоколы валидации, арена генерации (`generation-arena.md`), инвариантность формулировок (`wording-invariance.md`), реестр этапных бенчмарков ([`benchmarks/README.md`](validation/benchmarks/README.md)) |
| [`plans/`](plans/README.md) | Актуальные планы работ и дизайн-документы (Method v5/v6, нормализация, аннотация полных текстов, промпт генерации v9) |
| [`presentation/`](presentation/README.md) | Актуальная презентация проекта (v5 PDF/PPTX) и скрипт сборки |
| [`site/`](site/) | Статическая сборка веб-страницы отчёта |
| [`commands.md`](commands.md) | Справочник CLI-команд запуска пайплайна, проверок и бенчмарков |
| [`backlog.md`](backlog.md) | Отложенные задачи и идеи будущей работы |

Устаревшие версии документов, планов, инструкций судьи и презентаций перенесены в [`archive/README.md`](../archive/README.md).
