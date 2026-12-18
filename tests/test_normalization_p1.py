import json
import socket
from collections import Counter

import pytest

from scripts.validation import p1_inputs as inputs
from scripts.validation import normalization_p1 as p1


def test_frozen_slots_and_controls():
    spec, pairs, _ = inputs.verified()
    assert len(pairs) == 464
    assert Counter(r["skip"] for r in pairs) == {
        None: 412, "no_editable_token": 37, "possible_real_word": 14, "identical_surface": 1}
    clean = [(r["family"], r["lang"]) for r in pairs if r["variant"] == "contrast"]
    assert len(set(clean)) == len(clean) == 56
    assert all(r["skip"] for r in pairs if r["family"] in {"dose", "time_point", "identifier_digit"}
               and "typo" in r["variant"])


def test_tampering_stops_run(tmp_path, monkeypatch):
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({}))
    monkeypatch.setattr(inputs, "LOCK", lock)
    with pytest.raises(ValueError, match="mismatch"):
        inputs.verified()


def test_no_fact_inferred_from_derived_diagnostic(monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("unexpected network")
    monkeypatch.setattr(socket.socket, "connect", offline)
    spec, pairs, _ = inputs.verified()
    rows = p1.run(spec, pairs)
    summary = p1.summarize(rows)
    assert len(summary["units"]) == 56
    for r in rows:
        if r["kind"] in {"guard", "skipped"}:
            continue
        if r["stages"]["S4"] == "not_computed":
            assert r["outcome"] == "not_computed" and r["credit"] != "credited"
    with pytest.raises(ValueError, match="missing clean"):
        p1.summarize([r for r in rows if r["variant"] != "contrast"])
