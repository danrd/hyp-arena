import unittest

from hyparena.tools import jats


SYNTHETIC = b"""<article article-type="research-article"><front><article-meta>
<article-id pub-id-type="pmid">123</article-id><title-group><article-title>Fictional results</article-title></title-group>
<abstract><p>A synthetic abstract.</p></abstract>
</article-meta></front><body><sec sec-type="results"><title>Results</title><p>Main result.</p>
<disp-quote><p>First quoted result.</p><p>Second quoted result.</p></disp-quote>
<fig><caption><p>Fictional caption.</p></caption><abstract><p>Extended figure result.</p></abstract></fig>
</sec></body></article>"""


class TestQuoteAndFigureBlocks(unittest.TestCase):
    def test_retains_quoted_results_and_figure_abstract(self):
        ids = {"pmid": "123"}
        pubmed = {"title": "Fictional results", "abstract": "A synthetic abstract."}
        def render(version):
            return jats.parse(SYNTHETIC, ids, pubmed, "cc-by", "PMC456.1", minimum_body=10,
                              parser_version=version)[1]
        old = render(jats.FIGURE_STATEMENTS_VERSION)
        revised = render(jats.QUOTE_BLOCKS_VERSION)
        for text in ("First quoted result.", "Second quoted result.", "Extended figure result."):
            self.assertNotIn(text, old)
            self.assertIn(text, revised)


if __name__ == "__main__":
    unittest.main()
