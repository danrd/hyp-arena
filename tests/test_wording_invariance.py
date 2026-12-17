import json
import socket
from pathlib import Path

import pytest
import yaml

from scripts.validation import lexical_inventory as inv
from scripts.validation import wording_invariance as bench
from scripts.validation import wording_token_loss as loss


def test_edits_preserve_context():
    rows = list(bench.edits("No [speed] 5 mg."))
    assert rows[0] == ("clean", "No speed 5 mg.")
    assert len(rows) == len(set(rows)) == 1 + 4 + 3
    assert ("swap", "No pseed 5 mg.") in rows
    assert ("delete", "No sped 5 mg.") in rows
    assert all(text.startswith("No ") and text.endswith(" 5 mg.") for _, text in rows)
    assert ("delete", "скрость") in list(bench.edits("[скорость]"))
    with pytest.raises(ValueError):
        list(bench.edits("[NCT01234567]"))


def test_equal_errors_and_spurious_changes_fail():
    def compare(group, a, b, targets):
        return bench.compare(group, "case", "en", "test",
                             {"output": {"target": a}}, {"output": {"target": b}}, targets)["passed"]
    assert not compare("translate", "unknown", "unknown", ["paired", "paired"])
    assert not compare("contrast", "unreported", "violated", ["addressed", "violated"])
    assert not compare("query", "", "xyz", "distinct nonempty")
    assert compare("identifier", "NCT01234567", None, ["NCT01234567", None])
    assert compare("contrast", 50, 25, [50, 25])
    assert compare("delete", None, None, [None, None])


def test_offline_suite(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("unexpected network call")
    monkeypatch.setattr(socket.socket, "connect", offline)
    out = tmp_path / "report.json"
    code = bench.main(["--out", str(out), "--strict"])
    report = json.loads(out.read_text())
    assert code == int(not report["passed"])
    assert report["passed"] == all(row["passed"] for row in report["rows"])
    assert {k: v["n"] for k, v in report["summary"].items() if "/" not in k} == {
        "clean": 68, "translate": 51, "delete": 644, "swap": 576, "contrast": 21,
        "identifier": 2, "format": 6, "query": 1,
    }
    assert all(r["passed"] for r in report["rows"] if r["case"] == "fixed_mask")
    assert all(r["passed"] for r in report["rows"] if r["group"] == "identifier")


def test_token_probe(monkeypatch):
    spec = yaml.safe_load(loss.SPEC.read_bytes())
    assert set(spec["paths"]) == set(loss.PATHS)
    assert len(loss.diagnose(spec)) == 24
    monkeypatch.setitem(loss.PATHS, "toy", lambda text: [text] if text else [])
    result, = loss.diagnose(dict(paths=["toy"], languages=["en"],
                                  concepts={"a": [""], "b": [""], "c": ["z"], "d": ["z"]}))
    assert result["lost"] == ["a", "b"]
    assert result["collisions"] == [["c", "d"]]


def test_inventory():
    rows = inv.scan("def parse(x):\n return 'paired' in x.span.lower() or re.search('[a-z]', x.name)\n")
    assert {r[3] for r in rows} == {"literal_membership", "field", "string_op",
                                   "regex_or_match", "ascii_range_candidate"}
    assert all(r[0] == 2 and r[2] == "parse" for r in rows)
    assert inv.eligible(Path("tools/normalize.py"))
    assert not inv.eligible(Path("tools/holdout/normalize.py"))
    assert not inv.eligible(Path("tools/compare_gold.py"))
