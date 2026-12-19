"""Public structural controls. No article fetches."""
import pytest

from hyparena.tools import jats, jats_tables as jt

SAMPLE = b"""<article><front><article-meta>
<article-id pub-id-type="pmid">123</article-id><article-id pub-id-type="pmcid">PMC456</article-id>
<permissions><license>CC BY</license></permissions></article-meta></front>
<body><table-wrap id="t"><table>
<thead><tr><th rowspan="2">Test</th><th colspan="2" id="v">Visit</th></tr>
<tr><th id="a">A</th><th id="b">B</th></tr></thead>
<tbody><tr><th id="x" rowspan="2">X</th><td headers="a x v">1</td><td>2</td></tr>
<tr><td>3</td><td>4</td></tr></tbody></table></table-wrap></body></article>"""


def project(data=SAMPLE, **changes):
    args = dict(expected_sha256=jats.digest(data), pmid="123", pmcid="PMC456", license_name="cc-by", table_id="t")
    return jt.project(data, **{**args, **changes})


def test_source_addresses_survive_spans():
    links = project()["links"]
    assert len(links) == 4 and links[0]["explicit"]
    assert links[0]["row_headers"] == links[3]["row_headers"]
    assert links[0]["column_headers"][0] == links[1]["column_headers"][0]
    assert links[0]["column_headers"][1] != links[1]["column_headers"][1]
    assert len({c["cell"]["path"] for c in links}) == 4
    wrap = jats.xml(SAMPLE).find("body/table-wrap")
    for link in links:
        for record in [*link["row_headers"], *link["column_headers"], link["cell"]]:
            assert jats.inline(wrap.find(record["path"])) == record["text"]


@pytest.mark.parametrize("before,after,reason", [
    (b'a x v', b'b x v', "header_conflict"),
    (b'a x v', b'a x x v', "header_conflict"),
    (b'<th id="b"', b'<th id="a"', "duplicate_id"),
    (b'<th id="b"', b'<th scope="row" id="b"', "unsupported_table"),
    (b'<td>2', b'<td rowspan="2">2', "merged_data"),
    (b'colspan="2"', b'colspan="0"', "invalid_grid"),
    (b'colspan="2"', b'colspan="251"', "invalid_grid"),
    (b'<td>4</td>', b'', "invalid_grid"),
    (b'</table>', b'<tfoot/></table>', "notes_require_review"),
    (b'<td>4', b'<td><xref rid="q" ref-type="fn"/>4', "unresolved_note"),
    (b'<article>', b'<!DOCTYPE article [<!ENTITY x "x">]><article>', "invalid_xml"),
    (b'<article>', b'<article article-type="retraction">', "retracted"),
    (b'CC BY', b'unknown', "license_blocked"),
    (b'CC BY', b'CC BY-NC', "license_blocked"),
    (b'</article-meta>', b'<article-id pub-id-type="pmid">123</article-id></article-meta>', "identity_mismatch"),
])
def test_malformed_or_unsupported_tables(before, after, reason):
    assert before in SAMPLE
    with pytest.raises(jt.TableError, match=reason):
        project(SAMPLE.replace(before, after))


def test_footnote_reference_kept_for_review():
    xml = SAMPLE.replace(b'<td>2', b'<td>2<xref ref-type="table-fn" rid="note">*</xref>')
    xml = xml.replace(b'</table-wrap>', b'<table-wrap-foot><fn id="note">Note</fn></table-wrap-foot></table-wrap>')
    report = project(xml)
    assert report["review_required"] and report["notes"] == ["Note"]
    assert report["links"][1]["cell"]["notes"] == ["note"]
    assert not report["links"][1]["plain"]


def test_source_identity_precedes_table_reading():
    with pytest.raises(jt.TableError, match="unverified"):
        project(b"not xml", expected_sha256=jats.digest(SAMPLE))
    with pytest.raises(jt.TableError, match="identity_mismatch"):
        project(b"<article-set>" + SAMPLE + SAMPLE + b"</article-set>")
