# Промпт генерации v7 · A7 и BS7

A7 и BS7 основаны на [v6](generation-prompt-v6-2026-11-30.md). Меняется один общий абзац о решающем эксперименте. Тематика и уточнения по-прежнему находятся в первом абзаце. Научные установки, ограничения по безопасности, методическая добавка BS и схема ответа сохранены.

## Абзац в задании

> Design an experiment that could distinguish the main prediction from a plausible alternative. Choose a system and comparison suited to the claim. State the independent experimental unit and the planned sample size for the decisive comparison. Choose a scale that supports the intended conclusion, whether exploratory or confirmatory. Consider which step is most likely to make the result inconclusive. Include a way to tell whether that step worked, so the result can distinguish failure of the test from evidence against the claim.

Величина выборки относится к независимым единицам решающего сравнения. Масштаб исследования следует из вывода, на который претендует эксперимент. Проверку самого ненадёжного шага выбирает автор. Она помогает интерпретировать нулевой результат. Эти требования допускают и поисковые, и подтверждающие эксперименты.

## Сравнение

A6, BS6, A7 и BS7 содержат по пять карточек. Условия общие: GPT‑6.2 Sol, веб-поиск выключен, предмет и дата среза совпадают. Сравнение A6 с A7 и BS6 с BS7 показывает эффект абзаца о дизайне. Проверяем, появились ли независимая единица и осмысленная выборка, согласован ли эксперимент с уровнем тезиса и помогает ли проверка отличить технический сбой от нулевого результата. Сохраняем 190 пар с прямым и обратным порядком для полного перебора пула.

```sh
export GEN_DIR=/path/to/private/pilot
for arm in a6 bs6 a7 bs7; do
  python -m scripts.argon.generation_tasks build --participant "$arm" --n 5 --as-of 2026-11-27
done
python -m scripts.evolution.generate_sol_pilot "$GEN_DIR" --pilot v6-v7 --dry-run
```

Дата в примере совпадает с предыдущим срезом. После согласованного запуска и получения ответов:

```sh
python -m scripts.evolution.build_sol_pilot_packages "$GEN_DIR" --out "$GEN_DIR/packages" --pilot v6-v7
```
