"""Harness checks and a narrow diagnostic intervention, not an engine acceptance test."""
from hyparena import prespec
from hyparena.normalization.keys import key
from hyparena.scoring import rules_v32
from scripts.validation import independence_grid as grid


def test_oracle_rejects_double_count_and_erased_replication():
    baseline = dict(F=0, A=0.4, gate="pass", chain_state=-0.2, scope="local", coverage=1)
    double = dict(baseline, A=0.8, gate="filtered", chain_state=-0.4)
    check = grid.violations
    assert "duplicate.gate" in check("null", 80, "mixed_fields", baseline, double, 0.001)
    assert "replication.weight" in check("null", 80, "independent", baseline, baseline, 0.001)
    assert not check("null", 80, "independent", baseline, double, 0.001)


def test_pilot_with_registry_key_only(monkeypatch):
    # Only the synthetic pilot guarantees that each identifier names the reporting trial.
    # This intervention does not resolve conflicting or merely cited IDs in real data.
    original = rules_v32.group_key

    def trial_key(record):
        raw = record.reports_trial or record.cohort_or_trial_id
        return key("registry", raw).value or original(record)

    monkeypatch.setattr(rules_v32, "group_key", trial_key)
    report = grid.run(prespec.load(grid.SPEC)["identity_pilot"])
    assert len(report["pairs"]) == 24
    assert report["failed_pairs"] == 0
