# Конфигурации (`configs/`)

Рабочие YAML-файлы, которые код читает в рантайме (в отличие от [`specs/`](../specs/README.md), где лежат пререгистрации проверок и бенчмарков).

## 1. Конфиги запусков и провайдеры
- **Актуальные:** [`v5-flash.yaml`](v5-flash.yaml) (Method v5/v6 основной), [`v4-flash.yaml`](v4-flash.yaml), [`muse-ember-11-max.yaml`](muse-ember-11-max.yaml), [`muse-ember-11-minimal.yaml`](muse-ember-11-minimal.yaml), [`judges-generation-r5.yaml`](judges-generation-r5.yaml), [`judges-generation.yaml`](judges-generation.yaml), [`paid-test.yaml`](paid-test.yaml)
- **Модели и цены:** [`models.yaml`](models.yaml), [`prices.yaml`](prices.yaml), [`model_cutoffs.yaml`](model_cutoffs.yaml)
- **Исторические (оставлены для совместимости с тестами):** `v2.yaml`, `v2-direct.yaml`, `v2-flash.yaml`, `v2-flash-deepseek-norm.yaml`, `v2-flash-gemini-nothink.yaml`, `v2-gemini31pro.yaml`, `v2-gpt5.yaml`, `v2-gpt51.yaml`, `v3-flash.yaml`, `v3-flash-n10.yaml` *(остальные неиспользуемые v2/v3 перенесены в [`archive/configs/`](../archive/README.md#реестр-архива))*

## 2. Профили ранжирования и критерии
- [`profiles_v5.yaml`](profiles_v5.yaml) — профили Method v5/v6
- [`profiles_v3.yaml`](profiles_v3.yaml), [`profiles.yaml`](profiles.yaml) — профили v3/v2
- [`criteria.yaml`](criteria.yaml), [`criteria-coscientist.yaml`](criteria-coscientist.yaml), [`card.yaml`](card.yaml)

## 3. Справочники домена
- [`disease_models.yaml`](disease_models.yaml) — модели заболеваний и прогероидные линии
- [`lifespan_medians.yaml`](lifespan_medians.yaml) — медианные продолжительности жизни для расчёта `late_start`
- [`compound_aliases.yaml`](compound_aliases.yaml) — синонимы соединений
