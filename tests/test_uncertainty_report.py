"""Tests for v6.2 `(mu, [lo, hi], std, 4 sources of u)` JSON & HTML reporting."""
from __future__ import annotations

import json

from hyparena.card.models import (
    Claim,
    ClaimVerification,
    DecisiveExperiment,
    Entity,
    EvidenceRecord,
    HypothesisCard,
)
from hyparena.reports import report_html, uncertainty_report
from hyparena.scoring import v62_candidate


def _make_card(hid: str, n_planned: int | None = 200) -> HypothesisCard:
    return HypothesisCard(
        id=hid,
        title=f"Card {hid} <test>",
        hypothesis_type="interventional",
        claim_plain=f"Drug {hid} suppresses EndpointY",
        claims=[
            Claim(
                id="c1",
                subject=Entity(label=f"Drug{hid}", type="intervention"),
                relation="suppresses",
                object=Entity(label="EndpointY", type="outcome", hallmark="cellular_senescence"),
                role="outcome",
                link="outcome",
                part="chain",
            )
        ],
        decisive_experiment=DecisiveExperiment(
            design="rct",
            system="human",
            control="placebo",
            n_planned=n_planned,
            duration_class="months",
            tested_scope="direct",
        ),
    )


def test_uncertainty_json_and_standalone_html_render_mu_std_and_4u():
    c_solid = _make_card("H1", n_planned=240)
    c_sparse = _make_card("H2", n_planned=None)

    r_solid = v62_candidate.evaluate_candidate(
        c_solid,
        [
            ClaimVerification(
                id="c1",
                evidence=[
                    EvidenceRecord(
                        source="PubMed",
                        record_id="PMID:101",
                        design="rct",
                        n_total=200,
                        effect="decrease",
                        effect_class="medium",
                        effect_reported="SMD = -0.55",
                        relation_to_claim="direct_support",
                        qualifiers_match={"intervention_match": "exact", "species": "yes", "population": "yes", "comparator": "yes"},
                        outcome_match="same",
                        comparison="between_groups",
                        quote="Solid trial SMD = -0.55.",
                    )
                ],
            )
        ],
    )
    r_sparse = v62_candidate.evaluate_candidate(
        c_sparse,
        [
            ClaimVerification(
                id="c1",
                evidence=[
                    EvidenceRecord(
                        source="PubMed",
                        record_id="PMID:102",
                        design="rct",
                        n_total=None,
                        effect="decrease",
                        effect_class="unclear",
                        effect_reported="improved",
                        relation_to_claim="direct_support",
                        qualifiers_match={"intervention_match": "exact"},
                        outcome_match="same",
                        comparison="between_groups",
                        quote="Sparse trial improved.",
                    )
                ],
            )
        ],
    )

    results = {"H1": r_solid, "H2": r_sparse}
    rankings = {
        p: v62_candidate.rank_candidate(results, p, K=500, seed=0)
        for p in ("evidence", "funding", "frontier")
    }
    payload = uncertainty_report.build_uncertainty_json(
        results,
        rankings,
        titles={"H1": "Solid <Card>", "H2": "Sparse Card"},
        meta={"title": "Pool Test <v6.2>"},
    )

    # Strict JSON round-trip (no NaN, no non-serializable dataclasses)
    dumped = json.dumps(payload, allow_nan=False)
    reloaded = json.loads(dumped)
    assert reloaded["schema"] == "hyparena.v62_uncertainty.v1"
    assert reloaded["profiles"] == ["evidence", "funding", "frontier"]

    for hid in ("H1", "H2"):
        h = reloaded["hyps"][hid]
        assert set(h["uncertainty_summary"].keys()) == {"u_criterion", "u_search", "u_inputs", "u_dispersion"}
        for prof in ("evidence", "funding", "frontier"):
            ap = h["aspid"][prof]
            assert ap["rank"] in (1, 2)
            assert 0.0 <= ap["expected"] <= 1.0
            assert ap["std"] >= 0.0
            assert set(ap["quantiles"].keys()) == {"p05", "p50", "p95"}
        for ax_name in ("chain_state", "I", "adequacy", "feasibility", "W", "N"):
            ax = h["axes"][ax_name]
            assert ax["lo"] <= ax["mu"] <= ax["hi"]
            assert ax["width"] >= 0.0

    assert reloaded["hyps"]["H2"]["aspid"]["evidence"]["std"] > reloaded["hyps"]["H1"]["aspid"]["evidence"]["std"]
    assert reloaded["hyps"]["H2"]["uncertainty_summary"]["u_inputs"] >= 0.50

    html_doc = uncertainty_report.render_uncertainty_html(reloaded)
    assert "Pool Test &lt;v6.2&gt;" in html_doc
    assert "Solid &lt;Card&gt;" in html_doc
    assert "±" in html_doc
    for u_key in ("u_criterion", "u_search", "u_inputs", "u_dispersion"):
        assert f'data-u="{u_key}"' in html_doc


def test_report_html_renders_optional_v62_uncertainty_and_keeps_legacy_clean():
    sample_u = {
        "uncertainty_summary": {
            "u_criterion": 0.30,
            "u_search": 0.50,
            "u_inputs": 0.60,
            "u_dispersion": 0.25,
        },
        "axes": {
            "chain_state": {
                "mu": 0.45, "lo": 0.20, "hi": 0.70, "width": 0.50,
                "u_criterion": 0.30, "u_search": 0.50, "u_inputs": 0.60, "u_dispersion": 0.25,
                "reasons": ["missing_n_total"],
            }
        },
        "aspid": {
            "evidence": {"rank": 1, "expected": 0.612, "std": 0.048, "quantiles": {"p05": 0.530, "p50": 0.612, "p95": 0.690}, "p_topk": 0.99}
        },
        "layer1_summary": {"shared_units_across_links": {"u_shared_0001": ["c1", "c2"]}},
        "sensitivity": {"n_units_tested": 2, "max_abs_delta_chain_state": 0.35, "max_abs_delta_I": 0.05, "single_unit_dependent": True},
        "warnings": ["outweighed_without_refutation:c1"],
    }

    def _base_rep(with_v62: bool) -> dict:
        hyp = {
            "id": "H1",
            "title": "Test Hypothesis",
            "type": "drug/supplement",
            "outcome": "ranked",
            "gate": "pass",
            "P": 0.85, "P_lo": 0.75, "P_hi": 0.92,
            "I": 0.40, "N": "new_context", "scope": "hallmark",
            "plain": "Plain claim text.",
            "values": {"P": 0.85, "I": 0.40},
            "aspid": {"evidence": 0.612},
            "p_top5": {"evidence": 0.99},
            "rank": {"evidence": 1},
            "contrib": {"evidence": {"up": [], "down": []}},
            "pct": {"P": 0.5, "I": 0.5},
            "chain": [
                {"id": "c1", "link": "outcome", "text": "Outcome", "hallmark": None, "S": 0.85, "lo": 0.75, "hi": 0.92,
                 "F": 0.6, "A": 0.0, "R": 1.0, "records": [], "checked": True}
            ],
            "weakest": "c1",
            "strongest": "c1",
            "alts": [],
        }
        if with_v62:
            hyp["aspid_std"] = {"evidence": 0.048}
            hyp["v62_uncertainty"] = sample_u
        return {
            "meta": {
                "pool": "unit-test", "date": "2026-12-30", "sha": "abc123", "method": "v6.2-candidate",
                "n": 1, "n_scored": 1, "outcomes": {"ranked": 1},
                "title_ru": "Тест", "title_en": "Test", "about_ru": "О", "about_en": "About",
                "profiles": {"evidence": [["P"], ["I"]]},
            },
            "ranks": {"evidence": ["H1"]},
            "hyps": {"H1": hyp},
        }

    legacy_html = report_html.render(_base_rep(with_v62=False))
    assert 'data-section="v62-uncertainty"' not in legacy_html
    assert "± 0.048" not in legacy_html

    v62_html = report_html.render(_base_rep(with_v62=True))
    assert 'data-section="v62-uncertainty"' in v62_html
    assert "± 0.048" in v62_html
    assert 'data-u="u_criterion"' in v62_html
    assert 'data-u="u_search"' in v62_html
    assert 'data-u="u_inputs"' in v62_html
    assert 'data-u="u_dispersion"' in v62_html
    assert 'data-flag="shared-units"' in v62_html
    assert 'data-flag="sensitivity"' in v62_html
    assert "missing_n_total" in v62_html


def test_unknown_sample_size_and_escaped_decision_paths():
    layer = {
        "exclusion_claims": [{
            "claim_id": "c<&>", "blocked": True, "outcome": "not_excluded",
            "blocking": [{"path": "plus<script>", "n_total": None}],
            "refuting": [{"path": "minus", "n_total": 150}],
        }]
    }
    payload = uncertainty_report.build_uncertainty_json({"H": {"layer1_summary": layer}})
    html = uncertainty_report.render_uncertainty_html(payload)
    assert "N=?" in html and "N=150" in html and "N=0" not in html
    assert "plus&lt;script&gt;" in html and "c&lt;&amp;&gt;" in html
    assert "<script>" not in html
