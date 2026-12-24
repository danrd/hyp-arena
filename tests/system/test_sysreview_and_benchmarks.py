"""Offline unit tests for `sysreview_harvest.py`, `rob_threats_bench.py`, and `search_bench.py`."""
from __future__ import annotations

from scripts.validation import rob_threats_bench as rtb
from scripts.validation import search_bench as sb
from scripts.validation import sysreview_harvest as srh

SAMPLE_JATS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<article>
  <front>
    <article-meta>
      <article-id pub-id-type="pmc">PMC9999001</article-id>
      <article-id pub-id-type="pmid">99990001</article-id>
      <article-id pub-id-type="doi">10.1000/synthetic.review</article-id>
      <title-group>
        <article-title>Effects of Resistance Training on Sarcopenia in Older Adults: A Systematic Review and Meta-Analysis</article-title>
      </title-group>
      <pub-date pub-type="epub"><year>2024</year><month>06</month><day>10</day></pub-date>
      <permissions>
        <license xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="https://creativecommons.org/licenses/by/4.0/">
          <license-p>Open Access CC BY 4.0</license-p>
        </license>
      </permissions>
      <abstract><p>We searched PubMed and Embase from inception up to March 15, 2024.</p></abstract>
    </article-meta>
  </front>
  <body>
    <sec>
      <title>Methods</title>
      <p>Electronic databases were searched up to March 15, 2024 for randomized controlled trials.</p>
    </sec>
    <table-wrap id="t1">
      <caption><title>Risk of bias assessment (RoB 2)</title></caption>
      <table>
        <thead>
          <tr>
            <th>Study</th>
            <th>Random-ization process</th>
            <th>Deviations from intended interventions</th>
            <th>Missing outcome data</th>
            <th>Measure-ment of the outcome</th>
            <th>Selection of the reported result</th>
            <th>Overall bias</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Alpha et al. (2020) <xref ref-type="bibr" rid="r1">[1]</xref></td>
            <td>Low</td><td>Low</td><td>Low</td><td>Low</td><td>Low</td><td>Low</td>
          </tr>
          <tr>
            <td>Beta et al. (2021) <xref ref-type="bibr" rid="r2">[2]</xref></td>
            <td>High</td><td>Some concerns</td><td>High</td><td>High</td><td>Some concerns</td><td>High</td>
          </tr>
          <tr>
            <td>Gamma (2022)</td>
            <td>Some concerns</td><td>Low</td><td>Low</td><td>Low</td><td>Low</td><td>Some concerns</td>
          </tr>
        </tbody>
      </table>
    </table-wrap>
  </body>
  <back>
    <ref-list>
      <ref id="r1"><element-citation><person-group><name><surname>Alpha</surname></name></person-group><year>2020</year><article-title>Alpha Trial</article-title><pub-id pub-id-type="pmid">31000001</pub-id></element-citation></ref>
      <ref id="r2"><element-citation><person-group><name><surname>Beta</surname></name></person-group><year>2021</year><article-title>Beta Trial</article-title><pub-id pub-id-type="pmid">32000002</pub-id></element-citation></ref>
      <ref id="r3"><element-citation><person-group><name><surname>Gamma</surname></name></person-group><year>2022</year><article-title>Gamma Trial</article-title><pub-id pub-id-type="pmid">33000003</pub-id></element-citation></ref>
    </ref-list>
  </back>
</article>
"""


def test_jats_parser_extracts_search_date_license_and_rob2_rows():
    parsed = srh.parse_jats_bytes(SAMPLE_JATS_XML, domain="aging_geroscience")
    assert parsed is not None
    assert parsed["safety"] == "ok"
    assert parsed["license"] == "cc-by"
    assert parsed["search_date"] == "2024-03-15"
    assert parsed["n_rob_trials"] == 3
    by_pmid = {r["pmid"]: r for r in parsed["rob_trials"]}
    assert set(by_pmid.keys()) == {"31000001", "32000002", "33000003"}
    assert by_pmid["32000002"]["domains"]["randomization_process"] == "high"
    assert by_pmid["32000002"]["domains"]["blinding_assessors"] == "high"
    assert by_pmid["33000003"]["domains"]["randomization_process"] == "some_concerns"


def test_jats_parser_excludes_infectious_reviews():
    inf_xml = SAMPLE_JATS_XML.replace(b"Sarcopenia in Older Adults", b"COVID-19 Pneumonia Treatment")
    parsed = srh.parse_jats_bytes(inf_xml, domain="other")
    assert parsed is not None and parsed["safety"] == "excluded"


def test_rob_domain_mapping_and_scorer():
    m = rtb.map_rob_to_apriori_domains(
        {
            "randomization_process": "high",
            "deviations": "some_concerns",
            "missing_outcome_data": "high",
            "blinding_assessors": "low",
            "selective_reporting": "low",
            "overall": "high",
        }
    )
    assert m["apriori_domains"] == {"control_allocation": "high", "blinding": "low", "multiplicity": "low"}
    assert m["post_hoc_domains"] == {"missing_outcome_data": "high", "deviations": "some_concerns"}
    assert m["design_worst_risk"] == "high"

    bench = {"cases": [{"case_id": "ROB-001", "domain": "cardiovascular", "expected": m}]}
    preds = {"predictions": {"ROB-001": {"domains_risk": {"control_allocation": "high", "blinding": "low", "multiplicity": "low"}, "worst_domain_risk": "high"}}}
    sc = rtb.score_benchmark(bench, preds)
    assert sc["domain_exact_rate"] == 1.0
    assert sc["high_risk_flagged_rate"] == 1.0
    assert sc["false_low_on_high_rate"] == 0.0


def test_search_bench_integrity_and_scoring():
    bench = {
        "targets": [
            {
                "target_id": "SRCH-001",
                "source_kind": "sysreview",
                "domain": "cardiovascular",
                "query": "SGLT2 inhibitors heart failure",
                "as_of": "2023-06-30",
                "gold_studies": [
                    {"pmid": "1001", "pub_date": "2020-01-01"},
                    {"pmid": "1002", "pub_date": "2021-06-01"},
                    {"pmid": "1003", "pub_date": "2022-03-01"},
                    {"pmid": "1004", "pub_date": "2023-01-01"},
                ],
            }
        ],
        "cutoff_grid": [
            {
                "target_id": "SRCH-001",
                "domain": "cardiovascular",
                "source_kind": "sysreview",
                "query": "SGLT2 inhibitors heart failure",
                "n_cutoffs": 4,
                "cutoffs": [
                    {"as_of": "2020-01-01", "expected_pmids": ["1001"], "n_expected": 1, "forbidden_after_T_pmids": ["1002", "1003", "1004"], "n_forbidden": 3},
                    {"as_of": "2021-06-01", "expected_pmids": ["1001", "1002"], "n_expected": 2, "forbidden_after_T_pmids": ["1003", "1004"], "n_forbidden": 2},
                    {"as_of": "2022-03-01", "expected_pmids": ["1001", "1002", "1003"], "n_expected": 3, "forbidden_after_T_pmids": ["1004"], "n_forbidden": 1},
                    {"as_of": "2023-01-01", "expected_pmids": ["1001", "1002", "1003", "1004"], "n_expected": 4, "forbidden_after_T_pmids": [], "n_forbidden": 0},
                ],
            }
        ],
        "n_cutoff_grid_cells": 4,
        "n_traps": 0,
    }
    ver = sb.verify_benchmark_integrity(bench)
    assert ver["errors"] == []
    assert ver["targets_date_clean"] == 1
    assert ver["cutoff_grid_strictly_monotone"] == 1

    preds = {
        "predictions": {
            "SRCH-001": [
                {"pmid": "9999", "pub_date": "2024-01-01"},  # post-T leak!
                {"pmid": "1001", "pub_date": "2020-01-01"},
                {"pmid": "1003", "pub_date": "2022-03-01"},
            ]
        }
    }
    sc = sb.score_search(bench, preds)
    assert sc["recall_at_20"] == 0.5
    assert sc["mrr"] == 0.5
    assert sc["post_T_leaks"] == 1
