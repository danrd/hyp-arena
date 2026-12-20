import unittest

from hyparena.tools import jats


JATS = b"""<article article-type="research-article" xmlns:xlink="http://www.w3.org/1999/xlink">
<front><article-meta>
<article-id pub-id-type="pmid">123</article-id><article-id pub-id-type="pmc">456</article-id>
<article-id pub-id-type="doi">10.1234/fiction</article-id>
<title-group><article-title>Synthetic strength study</article-title></title-group>
<abstract><p>A synthetic abstract.</p></abstract>
<permissions><license xlink:href="https://creativecommons.org/licenses/by/4.0/"/></permissions>
</article-meta></front>
<body>
<sec sec-type="results"><title>Measured outcomes</title><p id="outcome">Grip improved by 2 N.
<xref ref-type="bibr" rid="r1">1</xref> Scale: 10<sup>2</sup> units.</p>
<table-wrap><label>Table 1</label><caption><p>Grip strength</p></caption><table>
<thead><tr><th rowspan="2">Group</th><th colspan="2">Grip (N)</th></tr>
<tr><th>Before</th><th>After</th></tr></thead>
<tbody><tr><td>Test</td><td>4</td><td>6</td></tr></tbody>
</table><table-wrap-foot><fn><p>Values are means.</p></fn></table-wrap-foot></table-wrap>
<fig><label>Figure 1</label><caption><p>Change in strength</p></caption></fig>
</sec></body><back><ref-list><ref id="r1"><mixed-citation>Example
<pub-id pub-id-type="pmid">789</pub-id></mixed-citation></ref></ref-list></back>
</article>"""
IDS = {"pmid": "123", "pmcid": "PMC456", "doi": "10.1234/fiction"}
PUBMED = {"title": "Synthetic strength study", "abstract": "A synthetic abstract."}


def parse(data=JATS, **kwargs):
    return jats.parse(data, kwargs.get("ids", IDS), kwargs.get("pubmed", PUBMED),
                      kwargs.get("license", "cc-by"), "PMC456.1", minimum_body=10)


class TestJATS(unittest.TestCase):
    def test_multipart_tables_and_nested_figure_legends(self):
        changed = JATS.replace(b"</table><table-wrap-foot>",
                               b"</table><table><tr><td>Second result panel</td></tr></table><table-wrap-foot>")
        changed = changed.replace(b"</caption></fig>",
                                  b"</caption><p><fig><label>Panel B</label><caption><p>Child legend</p></caption></fig></p></fig>")
        changed = changed.replace(b"<fig><label>Figure 1", b"<fig-group><caption><p>Group legend</p></caption><fig><label>Figure 1")
        changed = changed.replace(b"</fig>\n</sec>", b"</fig></fig-group>\n</sec>")
        old, old_text = parse(changed)
        doc, rendered = jats.parse(changed, IDS, PUBMED, "cc-by", "PMC456.1", minimum_body=10,
                                   parser_version=jats.MULTIPART_VERSION)
        self.assertNotIn("Second result panel", old_text)
        self.assertEqual(old["parser_version"], jats.VERSION)
        table = next(x for x in doc["blocks"] if x["type"] == "table")
        self.assertEqual(table["panel_row_counts"], [3, 1])
        self.assertIn("Second result panel", rendered)
        self.assertIn("Group legend", rendered)
        self.assertIn("Panel B Child legend", rendered)

    def test_figure_statements_preserve_results_outside_the_caption(self):
        changed = JATS.replace(b"</caption></fig>",
                               b"</caption><statement><p>The means were 4 N and 6 N.</p></statement></fig>")
        _, prior = jats.parse(changed, IDS, PUBMED, "cc-by", "PMC456.1", minimum_body=10,
                              parser_version=jats.MULTIPART_VERSION)
        doc, rendered = jats.parse(changed, IDS, PUBMED, "cc-by", "PMC456.1", minimum_body=10,
                                   parser_version=jats.FIGURE_STATEMENTS_VERSION)
        self.assertNotIn("The means were", prior)
        self.assertIn("The means were 4 N and 6 N.", rendered)
        self.assertEqual(doc["parser_version"], jats.FIGURE_STATEMENTS_VERSION)

    def test_tables_structure_references_and_reproducibility(self):
        doc, rendered = parse()
        self.assertEqual(parse(), (doc, rendered))
        table = next(x for x in doc["blocks"] if x["type"] == "table")
        self.assertEqual(table["rows"], [["Group", "Grip (N)", "Grip (N)"], ["Group", "Before", "After"], ["Test", "4", "6"]])
        self.assertIn("Values are means.", rendered)
        self.assertIn("Figure 1 Change in strength", rendered)
        self.assertIn("[ref:1]", rendered)
        self.assertIn("10^2", rendered)
        self.assertIn("## Measured outcomes", rendered)
        self.assertEqual(doc["qc"], "pass")
        self.assertTrue(doc["blocks"][1]["block_id"].startswith("outcome#h:"))
        self.assertEqual(doc["references"], [{"pmid": "789"}])
        self.assertEqual(doc["text_sha256"], jats.digest(rendered.encode()))

    def test_rejects_mismatched_identity_and_open_license(self):
        for kwargs, status in [
            (dict(ids=IDS | {"pmid": "124"}), "identity_mismatch"),
            (dict(pubmed=PUBMED | {"title": "Another paper"}), "identity_mismatch"),
            (dict(license="cc-by-nc"), "license_blocked"),
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(jats.Rejected) as error:
                parse(**kwargs)
            self.assertEqual(error.exception.outcome, status)

    def test_nontextual_table_fails_quality(self):
        data = JATS.replace(b"<table>", b"<graphic><table>").replace(b"</table>", b"</table></graphic>").replace(b"<table>", b"<other>").replace(b"</table>", b"</other>")
        doc, _ = parse(data)
        self.assertEqual(doc["qc"], "fail")
        self.assertIn("table_without_text_rows", doc["qc_reasons"])


if __name__ == "__main__":
    unittest.main()
