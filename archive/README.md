# Archive

Historical methods, experiments, configs, presentations, scripts, and notes. The package ships code from `hyparena/`, and the default pytest run starts in `tests/`. The active suite includes checks against selected historical reference data.

See the [method index](../docs/method/README.md) for the current method, [project plans](../docs/plans/README.md) for active plans, [`specs/`](../specs/README.md) for verification specs (kept intact for `prespec` traceability), and [`scripts/`](../scripts/README.md) for active scripts. Private review packages and raw data live in `longevity-kg` (see its `archive/README.md` for archived review packages).

## Реестр архива

| Дата / эпоха | Путь в `archive/` | Прежний путь | Что внутри | Когда имеет смысл искать | Чем заменено |
|---|---|---|---|---|---|
| 2026-10 – 2026-11 | [`docs/`](docs/README.md) | `docs/` (ранние заметки и черновики) | Документы метода v2 и ранних правил v3, черновики спецификаций, заметки по Bio Arena и Co-Scientist, ноябрьский реестр бенчмарков (`stage-benchmarks-november-2026.md`), `registry-benchmark-v2.md`, `method-history.md` | Нужна история решений v2/v3, старые калибровочные таблицы (на `method-history.md` завязаны регрессионные тесты `tests/test_manual.py`) | [`docs/method/manual.md`](../docs/method/manual.md), [`docs/validation/benchmarks/README.md`](../docs/validation/benchmarks/README.md) |
| 2026-10-29 – 2026-11-15 | [`handoffs/`](handoffs/) | `handoffs/` | Передачи контекста между сессиями: хронология решений октября–ноября | Нужно восстановить контекст и мотивацию ранних правок октября–ноября | [`docs/method/changelog.md`](../docs/method/changelog.md), [`docs/plans/README.md`](../docs/plans/README.md) |
| 2026-10 – 2026-11 | [`code/`](code/README.md) | `hyparena/` (код v2) | Демо-страница и симуляция турнира метода v2, проверки и метрики v2 с тестами | Нужен референс по архитектуре v2 или воспроизведение ранних прогонов v2 | [`hyparena/`](../hyparena/README.md) (v4/v5/v6) |
| 2026-10 – 2026-11 | [`experiments/`](experiments/) | `experiments/` | Пакеты Argon 29–30, ноябрьский replay `novelty-cap`, тесты октябрьских снимков ITP | Нужно воспроизвести старые offline replay (`pytest archive/experiments/`) | [`docs/validation/benchmarks/README.md`](../docs/validation/benchmarks/README.md) |
| 2026-10 | [`data/itp2010/`](data/itp2010/) | `data/itp2010/` | Два исследовательских снимка ITP-2010 от октября 2026 | Нужны исходные таблицы ранних бэктестов ITP | `longevity-kg/DATA.md` |
| 2026-10 | [`data/demo/`](data/demo/) | `data/demo/` | Примеры входов и прогонов демо-страницы v2 | Нужны старые примеры демо-вывода | [`docs/site/`](../docs/site/) |
| 2026-11 | [`tasks/`](tasks/) | `tasks/` | Тексты заданий для внешних агентов (Jules): каталог LLM, части B/C извлечения графа знаний | Нужна формулировка старых заданий для внешних кодинг-агентов | `longevity-kg/tools/` |
| 2026-11-23 – 2026-11-25 | [`presentation/`](presentation/) | `docs/presentation/hyp-arena-v4-*` | 5 файлов промежуточных презентаций Method v4 (HTML, 3 PDF, PPTX) | Нужны слайды и формулировки периода v4 | [`docs/presentation/hyp-arena-v5-2026-11-27.pdf`](../docs/presentation/hyp-arena-v5-2026-11-27.pdf) и `.pptx` |
| 2026-11-20 – 2026-12-07 | [`docs/plans/`](docs/plans/) | `docs/plans/` | 6 завершённых/вытесненных планов: `biomni-tools-integration-2026-12-01.md`, `evaluation-annotation-tasks-2026-11-25.md`, `prompt-novelty-pilot-2026-11-20.md`, промпты генерации `v6`, `v7`, `v8` | Нужно сравнить эволюцию промптов генерации (v6–v8) или исходный дизайн интеграции Biomni / аннотации | [`docs/plans/generation-prompt-v9-2026-12-08.md`](../docs/plans/generation-prompt-v9-2026-12-08.md), [`docs/plans/README.md`](../docs/plans/README.md) |
| 2026-11 – 2026-12-03 | [`docs/method/`](docs/method/) | `docs/method/` | 13 файлов: инструкции судьи `v1`, `v2`, `v3-draft`, `v4`, черновик досье (`dossier-instructions-draft.md`), `novelty-link-testing.md`, отдельные журналы выпусков `changelog-v3.12.md` … `changelog-v4.4.md` | Нужно проверить точные формулировки старого парного судьи или детали конкретного релиза v3.12–v4.4 | [`docs/method/judge-instructions-v4.1.md`](../docs/method/judge-instructions-v4.1.md), [`docs/method/changelog.md`](../docs/method/changelog.md) |
| 2026-11 | [`docs/walkthrough/`](docs/walkthrough/) | `docs/walkthrough/` | Пошаговый разбор `H49.md` и `card_walkthrough.html` (эпоха v3.8–v3.11) | Нужен наглядный исторический пример прохождения одной гипотезы по правилам v3 | [`docs/method/steps.md`](../docs/method/steps.md) |
| 2026-10 – 2026-11 | [`configs/`](configs/) | `configs/` | 13 неиспользуемых YAML-конфигов v2 и v3 (`criteria-two-axes`, `neg-l0-deepseek`, `v2-agree-*`, `v2-flash-msearch`, `v2-gemma31free`, `v2-gpt4o`, `v3-flash-n9..n13`) *(4 v2-конфига, загружаемых юнит-тестами, оставлены в `configs/`)* | Нужно посмотреть параметры провайдеров/промптов для воспроизведения старых прогонов v2/v3 | [`configs/v5-flash.yaml`](../configs/v5-flash.yaml), [`configs/v4-flash.yaml`](../configs/v4-flash.yaml) |
| 2026-11-05 – 2026-11-21 | [`scripts/`](scripts/) | `scripts/{argon,alternatives,card,evolution,novelty,reading,scoring,search,whole_system}/` | 75 одноразовых ноябрьских скриптов (0 ссылок из `tests/`, `hyparena/` и активных скриптов): 30 скриптов сборки/разбора пакетов Argon (`pack5`–`pack28`, `compute_probe`, `fetch_probe`, `hydrogen_card_pack`, `relabel_compare`, `argon_check`), 5 `alternatives/`, 3 `card/`, 4 `evolution/`, 2 `novelty/`, 10 `reading/`, 13 `scoring/`, 4 `search/`, 4 `whole_system/` | Нужно повторить расчёт из старой ноябрьской спецификации в `specs/` (все файлы перенесены с сохранением подпапок `archive/scripts/<stage>/`) | Активные бенчмарки и инструменты в [`scripts/`](../scripts/README.md) и `scripts/validation/` |

## Replay checks

From the repository root, run the archived experiment tests explicitly:

```sh
python -m pytest archive/experiments/
```

The [review benchmark](../specs/whole-system/review-gold-2026-11-17.yaml) records the Pack 29 and 30 commands. The [novelty-cap specification](../specs/scoring/sample-size-and-novelty-cap-2026-11-19.yaml) records the offline replay command.
