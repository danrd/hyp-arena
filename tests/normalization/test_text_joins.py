from scripts.validation.text_joins import inventory
from scripts.validation.lexical_inventory import ROOT


def scan(source):
    return [(row[4], row[5], row[6]) for row in inventory(source, "module.py")]


def test_inputs_are_distinct_from_patterns_and_replacements():
    items = scan('''def verify(a, b):
    text = " ".join((a, b)).lower()
    alias = text
    re.sub("x" + a, f"{b}!", alias)
    return re.search(pattern=f"{a}+", string=alias)
''')
    assert items == [("verify", "join", "search@5,sub@4"), ("verify", "add", "pattern@4"),
                     ("verify", "fstring", "-"), ("verify", "fstring", "pattern@5")]


def test_shadowing_and_rebinding_do_not_transfer():
    items = scan('''def outer(a, b):
    label = f"{a} {b}"
    def inner(label):
        return "word" in label
    return any("word" in label for label in other)
def other(x):
    v = " ".join(x)
    v = x
    return v.startswith("z")
''')
    assert items == [("outer", "fstring", "-"), ("other", "join", "-")]


def test_partial_evidence_and_untyped_operations_are_kept():
    items = scan('''def f(a, b):
    x = a + b
    x += "foo"
    y = "%s %s" % (a, b)
    return rx.search("{}".format(y)) and x % 2
raise AssertionError()
''')
    assert [row[1] for row in items] == ["add_uncertain", "add_assign", "percent", "format", "percent_uncertain"]
    assert items[2][2] == items[3][2] == "possible_search@5"


def test_multiple_joins_at_same_location_and_production_sinks():
    rows = list(inventory("x = ' '.join([' '.join(y), ' '.join(y)])", "x.py"))
    assert len({row[0] for row in rows}) == 3
    assert [row[0] for row in rows] == [row[0] for row in inventory("\nx = ' '.join([' '.join(y), ' '.join(y)])", "x.py")]
    actual = scan((ROOT / "hyparena/scoring/v3_extra.py").read_text())
    assert sum(scope == "is_human_ex_vivo" and "membership@" in op for scope, _, op in actual) == 4
    assert sum(scope == "_precision_for_pairing" and "search@" in op for scope, _, op in actual) == 2
