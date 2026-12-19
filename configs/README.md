# Конфигурации (`configs/`)

Рабочие YAML-файлы, которые код читает в рантайме (в отличие от [`specs/`](../specs/README.md), где лежат пререгистрации проверок и бенчмарков).

## 1. Конфиги запусков и провайдеры
- **Актуальные:** [`runs/v5-flash.yaml`](runs/v5-flash.yaml) (Method v5/v6 основной), [`runs/v4-flash.yaml`](runs/v4-flash.yaml), [`runs/muse-ember-11-max.yaml`](runs/muse-ember-11-max.yaml), [`runs/muse-ember-11-minimal.yaml`](runs/muse-ember-11-minimal.yaml), [`runs/judges-generation-r5.yaml`](runs/judges-generation-r5.yaml), [`runs/judges-generation.yaml`](runs/judges-generation.yaml), [`runs/paid-test.yaml`](runs/paid-test.yaml)
- **Модели и цены:** [`runs/models.yaml`](runs/models.yaml), [`runs/prices.yaml`](runs/prices.yaml), [`runs/model_cutoffs.yaml`](runs/model_cutoffs.yaml)
- **Исторические (оставлены для совместимости с тестами):** `runs/v2.yaml`, `runs/v2-direct.yaml`, `runs/v2-flash.yaml`, `runs/v2-flash-deepseek-norm.yaml`, `runs/v2-flash-gemini-nothink.yaml`, `runs/v2-gemini31pro.yaml`, `runs/v2-gpt5.yaml`, `runs/v2-gpt51.yaml`, `runs/v3-flash.yaml`, `runs/v3-flash-n10.yaml` *(остальные неиспользуемые v2/v3 перенесены в [`archive/configs/`](../archive/README.md#реестр-архива))*

## 2. Профили ранжирования и критерии
- [`profiles/profiles_v5.yaml`](profiles/profiles_v5.yaml) — профили Method v5/v6
- [`profiles/profiles_v3.yaml`](profiles/profiles_v3.yaml), [`profiles/profiles.yaml`](profiles/profiles.yaml) — профили v3/v2
- [`profiles/criteria.yaml`](profiles/criteria.yaml), [`profiles/criteria-coscientist.yaml`](profiles/criteria-coscientist.yaml), [`profiles/card.yaml`](profiles/card.yaml)

## 3. Справочники домена
- [`reference/disease_models.yaml`](reference/disease_models.yaml) — модели заболеваний и прогероидные линии
- [`reference/lifespan_medians.yaml`](reference/lifespan_medians.yaml) — медианные продолжительности жизни для расчёта `late_start`
- [`reference/compound_aliases.yaml`](reference/compound_aliases.yaml) — синонимы соединений
