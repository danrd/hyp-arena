import pytest

from hyparena.normalization.evidence import Window, digest


def test_source_offsets_and_hash():
    text = "🧪 End. Сила выросла. Safety unclear."
    a, b = text.index("Сила"), text.index(" Safety")
    frame = Window((0, len(text)), (a, b), (0, a-1), (b+1, len(text)))
    meta = frame.verify(text, text[a:b])
    assert meta["window_sha256"] == digest(text)
    assert frame.locate(text, "Сила") == dict(status="local", start=a, end=a+4)
    assert frame.locate(text, "Safety")["status"] == "next"
    assert frame.locate(text, "End")["status"] == "previous"
    with pytest.raises(ValueError):
        frame.verify(text, "Сила")
    with pytest.raises(ValueError):
        Window((0, b), (a, b), (0, a+1)).verify(text, text[a:b])


@pytest.mark.parametrize("text,part", [
    ("female", "male"), ("15", "5"), ("0,5", "5"), ("0.5", "0"),
    ("−5", "5"), ("<5", "5"), ("5%", "5"), ("e\u0301", "e"),
    ("нет", "не"), ("１５", "５"),
])
def test_substrings_cannot_supply_a_field(text, part):
    assert Window((0, len(text)), (0, len(text))).locate(text, part)["status"] == "fragment"


def test_repeated_and_invisible_support():
    frame = Window((0, 3), (0, 3))
    assert frame.locate("aaa", "aa")["status"] == "ambiguous"
    assert Window((0, 2), (0, 2)).locate("５５", "５")["status"] == "ambiguous"
    assert frame.locate("aaa", "a\u200ba")["status"] == "unsafe"
    assert frame.locate("aaa", " ")["status"] == "unbound"
