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


def test_fullmatch_is_a_regex_not_a_model_call():
    source = "re.fullmatch(rx, text)\nSTUDY.fullmatch(value)\ncall_llm(text)\n"
    hits = list(m.python_sites(source, {}))
    assert [line for line, _, op, _ in hits if op == "model_or_prompt"] == [3]
    assert [line for line, _, op, _ in hits if op == "regex_or_match"] == [1, 2]


def test_nested_vocabulary_paths_and_legacy_ids():
    source = """TERMS = {'en': {True: ('masked',)}}
def decide(value):
    table = TERMS
    flags = [v for lang, forms in table.items() for v, labels in forms.items() if value in labels]
    return flags, value in labels
"""
    hits = list(m.python_sites(source, {}, with_flow=True))
    assert [hit[:4] for hit in hits] == list(m.python_sites(source, {}))
    assert [(line, flow) for line, _, _, expr, flow in hits if expr == "value in labels"] == [
        (4, [("TERMS", 1, "literal/assign/items/[1]/items/[1]/right")]), (5, [])]


def test_dictionary_aliases_are_scoped_and_rebinding_abstains():
    source = """RULES = {'x': 'example'}
def one(raw):
    aliases = RULES
    aliases = incoming()
    return raw in aliases
def two(RULES, raw):
    return RULES.get(raw)
def three(raw):
    labels = {"en": "ex"}
    return labels.get(raw), re.search(RULES[raw], raw)
"""
    refs = [(line, op, names[0][0]) for line, _, op, _, names in m.python_sites(source, {}, with_flow=True)
            if names]
    assert sorted(refs) == [(10, "index", "RULES"), (10, "lookup", "three.labels"), (10, "regex_or_match", "RULES")]


def test_map_joins_site_key_and_vocabulary_without_source_snippets(monkeypatch, tmp_path):
    monkeypatch.setattr(m.subprocess, "check_output", lambda *a, **k: b"rules.py\0")
    (tmp_path / "rules.py").write_text("VALUES = {'private': 1}\ndef lookup(x): return x in VALUES\n")
    flows = []
    _, rows, _, _ = m.scan_tree(tmp_path, ["rules.py"], {}, flows=flows)
    row, = [r for r in rows if r[5] == "membership"]
    assert flows == [[*row[:7], "VALUES", 1, "literal/right"]]
    assert "private" not in repr(flows)
