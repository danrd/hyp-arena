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


def test_local_text_bindings_and_reassignments():
    source = """
def normalize(value) -> str:
    raise RuntimeError("never called")

def inspect(a, b, raw: str, values):
    x, y = normalize(a), normalize(b)
    z = x
    q = re.sub('x', '', a)
    items = a.split()
    old = a.strip()
    old = values
    return (x in y or y not in z or x in raw or y in q or x in items or y in old)
"""
    hits = {expr for _, _, op, expr in m.python_sites(source, {}) if op == "derived_text_membership"}
    assert hits == {"x in y", "y not in z", "x in raw", "y in q"}
    assert m.layer("derived_text_membership") == "pattern"


def test_binding_does_not_cross_function_or_lambda():
    source = """
def outer(s):
    v = s.strip()
    def inner(v):
        return item in v
    return lambda v: item in v
def other(v):
    return item in v
"""
    assert not any(op == "derived_text_membership" for _, _, op, _ in m.python_sites(source, {}))


def test_strain_containment_is_visible():
    source = (m.ROOT / "hyparena/scoring/rules.py").read_text()
    expressions = {expr for _, scope, op, expr in m.python_sites(source, {})
                   if scope == "strain_match" and op == "derived_text_membership"}
    assert {"a in b", "b in a"} <= expressions
