# Документация `hyp-arena`

Карта документации проекта. Главная точка входа — [README.md](../README.md).

| Папка / файл | Что внутри |
|---|---|
| [`method/`](method/README.md) | Описание метода оценки гипотез: сводный мануал (`manual.md`), схема этапов (`steps.md`), поэтапные мануалы (`card`, `search`, `reading`, `evidence`, `novelty`, `alternatives`, `ranking`, `versions`), цены и модели (`cost-and-models.md`), инструкция судьи (`judge-instructions-v4.1.md`), журнал изменений (`changelog.md`) |
| [`spec/`](spec/README.md) | **Главные спецификации направлений (SSOT)** — единая точка старта для пользователя и агентов: верификация графа, внешние БЗ, нормализация, корпус/Tier 0–3 и обмен с графом, поиск и ридер, эволюция метода (`v5→v6`), генерация и судейство, мониторинг и тренды, плюс справочники (`aggregation-spec`, `hypothesis-card-spec`, `data-sources`) и шаблон [`_template.md`](spec/_template.md) |
| [`validation/`](validation/testing.md) | Протоколы валидации, арена генерации (`generation-arena.md`), инвариантность формулировок (`wording-invariance.md`), реестр этапных бенчмарков ([`benchmarks/README.md`](validation/benchmarks/README.md)) |
| [`plans/`](plans/README.md) | Мастер-дашборд проекта (срез «сделано / делается / дальше» по всем 8 направлениям) и оперативный журнал [`graph-log.md`](plans/graph-log.md) |
| [`presentation/`](presentation/README.md) | Актуальная презентация проекта (v5 PDF/PPTX) и скрипт сборки |
| [`site/`](site/) | Статическая сборка веб-страницы отчёта |
| [`commands.md`](commands.md) | Справочник CLI-команд запуска пайплайна, проверок и бенчмарков |
| [`backlog.md`](backlog.md) | Отложенные задачи и идеи будущей работы |

Устаревшие версии документов, планов, инструкций судьи и презентаций перенесены в [`archive/README.md`](../archive/README.md).
