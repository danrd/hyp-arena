from hashlib import sha256
from xml.etree import ElementTree as ET

import pytest

from hyparena.normalization.xml_blocks import audit


def test_complete_block_with_inline_tails_and_canonical_equivalence():
    node = ET.fromstring("<tr><td>A</td><td><p>E<italic>\u0301</italic>tude.</p></td></tr>")
    before = ET.tostring(node)
    assert audit(node, "Étude.") == dict(status="exact", matches=[
        dict(path=[1, 0], sha256=sha256("Étude.".encode()).hexdigest())])
    assert ET.tostring(node) == before
    for quote in ("Étude", "AÉtude.", "A Étude.", "", None):
        assert audit(node, quote) == dict(status="missing", matches=[])


@pytest.mark.parametrize("xml", [
    "<p>A<break/>B</p>", "<p>A<xref>B</xref></p>", "<p>A<sup>B</sup></p>",
    "<caption>Not <p>AB</p></caption>", "<caption><p>AB</p> only</caption>",
    "<p>A<bold><p>B</p></bold></p>", "<p xmlns='urn:unknown'>AB</p>",
    "<tr><td>AB</td><td><unknown/></td></tr>",
])
def test_abstain_when_layout_is_uncertain(xml):
    assert audit(ET.fromstring(xml), "AB") == dict(status="unsupported", matches=[])


def test_do_not_deduplicate_equal_blocks():
    result = audit(ET.fromstring("<caption><title>A</title><p>A</p></caption>"), "A")
    assert result["status"] == "ambiguous"
    assert [m["path"] for m in result["matches"]] == [[0], [1]]
