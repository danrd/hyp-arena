from copy import deepcopy
from pathlib import Path

import pytest

from scripts.validation import matching_map as m


def test_obligations_and_exact_routes():
    spec = m.read_yaml(m.SPEC)
    m.validate(spec)
    routes = m.routes_for(spec["topics"], "hyparena/")
    for path, functions in routes.items():
        scopes = {}
        list(m.python_sites((m.ROOT / path).read_text(), scopes))
        assert not functions.keys() - scopes.keys(), path
    for field in ("pilot", "cases"):
        bad = deepcopy(spec)
        bad["topics"]["scope"][field].pop()
        with pytest.raises(ValueError, match="coverage"):
            m.validate(bad)


def test_pattern_layers_and_scopes():
    source = """WORDS = ('paired', 'double blind')
def check(text, row):
    return any(tok in text.lower() for tok in WORDS) or row.get('kind') == 'active'
"""
    scopes = {}
    out = list(m.python_sites(source, scopes))
    assert scopes == {"check": 2}
    assert (3, "check", "text_membership", "tok in text.lower()") in out
    assert {m.layer(op) for _, _, op, _ in out} == {"context", "pattern", "indirect"}
    assert m.layer("literal_equality") == "indirect"
    assert m.layer("lookup") == "indirect"


def test_vocabulary_names_and_locations():
    refs = list(m.vocabulary_links({
        "a/v.py": "WORDS = ('abc', 'xyz')\nNOT_WORDS = 2\n",
        "a/b.py": "def check():\n    from a import v as ec\n    return ec.WORDS\n",
        "a/c.py": "from a.v import WORDS as words\nx = words\n",
    }))
    assert refs == [
        ["a.v.WORDS", "a/v.py", 1, 1, "a/b.py", 3, "check"],
        ["a.v.WORDS", "a/v.py", 1, 1, "a/c.py", 2, "<module>"],
    ]


def test_template_and_resource_are_not_executed():
    rows = list(m.other_sites(Path("x.j2"), "{% if user == 'a' %}{{ missing() }}{% endif %}"))
    assert {r[2] for r in rows} == {"template_condition", "template_compare"}
    assert list(m.other_sites(Path("x.yaml"), "top: hidden")) == [(1, "<resource>", "resource_key", "top")]


def test_registry_script_and_package_have_separate_paths():
    routes = m.routes_for(m.read_yaml(m.SPEC)["topics"], "hyparena/")
    assert routes["scripts/data/ctgov_outcome_rules.py"]["audit_visit"] == ["quantities"]
    assert "effect" in routes["hyparena/normalization/headers.py"]["compare"]
