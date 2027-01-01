"""Synthetic CLI tests. No retrieval, paid client, stored runs or trial data."""
from __future__ import annotations

import json
from pathlib import Path
import socket
import sys

import pytest
import yaml

from hyparena import pipeline
from hyparena.card.models import ClaimVerification, HypothesisCard, Verification
from hyparena.scoring import aspid_v3, rules_v5, v62_candidate
from hyparena.tools import pubmed
from scripts.validation.evidence_grid import make_base_card
from scripts.validation.independence_grid import pair

CONFIG = Path("configs/runs/v5-flash.yaml")


def _forbidden(*args, **kwargs):
    pytest.fail("unexpected network, live client or wrong scoring path")


@pytest.fixture
def cli(tmp_path, monkeypatch):
    def verify(client, families, writer, card, **kwargs):
        records = pair("support", 160, "independent")[1]
        # Only the first synthetic record states its comparator. Keep the second incomplete.
        records[0]["qualifiers_match"] = {**records[0]["qualifiers_match"], "comparator": "yes"}
        records[0]["fields"] = {"result_ref": "synthetic_primary"}
        return Verification(card_id=card.id, claims=[ClaimVerification(id="c1", evidence=records)])

    monkeypatch.setattr(socket.socket, "connect", _forbidden)
    monkeypatch.setattr(pipeline, "build_client", _forbidden)
    monkeypatch.setattr(pipeline, "verify", verify)
    monkeypatch.setattr(pubmed, "fetch", lambda *args, **kwargs: {})
    monkeypatch.setattr(pipeline.proximity, "relations", lambda *args: [])

    def invoke(*args, settings=None, flags=(False, True, False), html=False, reuse=True):
        cfg = CONFIG
        if settings:
            cfg = tmp_path / "run.yaml"
            cfg.write_text(yaml.safe_dump({**yaml.safe_load(CONFIG.read_text()), **settings}))
        cards = []
        for i, unsafe in enumerate(flags, start=1):
            card = make_base_card()
            card.id = f"H-{i:04d}"
            card.decisive_experiment.n_planned = 120 * i
            if unsafe:
                card.decisive_experiment.safety_flags = ["irreversible_no_ltfu"]
            cards.append({"card": card.model_dump(by_alias=True)})
        inputs = tmp_path / "cards.json"
        inputs.write_text(json.dumps({"items": cards}))
        paste = tmp_path / "texts.txt"
        paste.write_text("\n\n".join(f"Example {i} <synthetic>" for i in range(len(flags))))
        output = tmp_path / "run.json"
        report = tmp_path / "diagnostics" / "report.html"
        argv = ["hyparena.pipeline", "--config", str(cfg), "--fake",
                "--paste", str(paste), "--K", "128", "--k-top", "1", "--out", str(output), *args]
        if reuse:
            argv.extend(["--cards-from", str(inputs)])
        if html:
            argv.extend(["--uncertainty-html", str(report)])
        monkeypatch.setattr(sys, "argv", argv)
        pipeline.main()
        return json.loads(output.read_text()), report.read_text() if html else None
    return invoke


def test_default_is_legacy_and_cli_can_restore_it(cli, monkeypatch):
    monkeypatch.setattr(v62_candidate, "evaluate_candidate", _forbidden)
    monkeypatch.setattr(v62_candidate, "rank_candidate", _forbidden)
    default, _ = cli()
    explicit, _ = cli("--policy-id", "legacy", settings={"policy_id": "v62_candidate"})
    assert default["meta"]["method_version"] == "v6.0"
    assert "v62_uncertainty" not in default
    assert all("v62_input_positions" not in item for item in default["items"])
    assert "v5" in default["items"][0] and "v62_candidate" not in default["items"][0]
    assert default["ranking"]
    for key in ("items", "ranking", "robust", "filtered"):
        assert default[key] == explicit[key]


def test_candidate_config_cli_and_repeat_match_direct_interval_rank(cli, monkeypatch):
    monkeypatch.setattr(aspid_v3, "rank_v5", _forbidden)
    run, html = cli(settings={"policy_id": "v62_candidate"}, html=True)
    for settings in ({}, {"policy_id": "v62_candidate"}):
        other, other_html = cli("--policy-id", "v62_candidate", settings=settings, html=True)
        for key in ("items", "ranking", "filtered", "robust", "v62_uncertainty"):
            assert other[key] == run[key]
        assert other_html == html

    report = run["v62_uncertainty"]
    meta = report["meta"]
    assert meta["method_version"] == "v6.2-candidate" == run["meta"]["method_version"]
    assert meta["policy_id"] == "v62_candidate"
    assert meta["verify_version"] == "v24" and meta["normalize_version"] is None
    assert meta["cards_reused"] and meta["fake"]
    assert meta["smooth_config"]["default_margin_smd"] is None
    assert meta["indicators_sha256"] == run["meta"]["indicator_set"]["sha256"]
    assert (meta["seed"], meta["K"], meta["k_top"]) == (0, 128, 1)
    expected = {}
    for item in run["items"]:
        assert "v5" not in item
        card = HypothesisCard.model_validate(item["card"])
        verification = Verification.model_validate(item["verification"])
        score = rules_v5.evaluate(card, verification.claims, {}, policy_id="v62_candidate",
                                  include_sensitivity=True, experiment_text=item["text"])
        expected[card.id] = score
        assert item["v62_candidate"] == json.loads(json.dumps(score.as_dict()))
        assert set(item["indicators"]) == set(score.axes) == set(run["meta"]["indicator_set"]["ids"])
        hyp = report["hyps"][card.id]
        assert hyp["gate"] == score.gate
        assert hyp["sensitivity"]["n_units_tested"] == 2
        trace = hyp["layer1_summary"]["decision_trace"]
        assert trace["balanced"] and trace["n_inputs"] == sum(trace["counts"].values()) == 2
        assert trace["n_copies"] == 0 and all(row["reference"] for row in trace["rows"])
        assert trace["rows"][0]["reference"] == "PMID:95000001#synthetic_primary"
        assert trace["rows"][1]["outcome"] == "technical"
        assert "comparator:technical:missing" in trace["rows"][1]["details"]
        assert "comparator:technical:missing" in html
        link = hyp["links"]["c1"]
        for key in ("F", "A"):
            assert f"[{link[key + '_lo']:.4f}, {link[key + '_hi']:.4f}]" in html
    assert 'data-section="decision-trace"' in html and "seed=0" in html
    assert set(run["ranking"]["funding"]["order"]) == {"H-0001", "H-0003"}
    assert run["filtered"] == {"H-0002": "unsafe_protocol"}
    assert report["hyps"]["H-0002"]["aspid"] == {}
    assert "unsafe_protocol" in html and "&lt;synthetic&gt;" in html
    assert set(run["ranking"]) == {"evidence", "funding", "frontier"}
    for name, ranking in run["ranking"].items():
        direct = v62_candidate.rank_candidate(expected, name, K=128, seed=0, k_top=1)
        assert ranking["order"] == direct.order == report["ranks"][name]
        assert ranking["expected"] == direct.expected
        assert ranking["std"] == direct.std
        assert ranking["p_topk"] == direct.p_topk


@pytest.mark.parametrize("flags", [(), (True,)])
def test_candidate_empty_ranking(cli, flags):
    run, html = cli("--policy-id", "v62_candidate", flags=flags, html=True)
    assert run["ranking"] == {} and run["robust"] == []
    assert len(run["v62_uncertainty"]["hyps"]) == len(flags)
    assert f"hypotheses={len(flags)}" in html


@pytest.mark.parametrize("settings,args,html", [
    ({"policy_id": "v62_canddiate"}, [], False),
    ({"policy_id": None}, [], False),
    ({"method": "v4"}, ["--policy-id", "v62_candidate"], False),
    ({}, ["--policy-id", "v62a"], False),
    ({}, [], True),
])
def test_invalid_choice_fails_before_client(cli, monkeypatch, settings, args, html):
    monkeypatch.setattr(pipeline, "_client", _forbidden)
    with pytest.raises(SystemExit) as exc:
        cli(*args, settings=settings, html=html)
    assert exc.value.code == 2

def test_programmatic_config_and_prompt_selection(cli, tmp_path):
    cfg = tmp_path / "candidate.yaml"
    cfg.write_text(yaml.safe_dump({**yaml.safe_load(CONFIG.read_text()), "policy_id": "v62_candidate",
                                   "normalize_version": "v21", "verify_version": "v25"}))
    run = pipeline.run([], config=str(cfg), fake=True, K=128, k_top=1)
    assert run["meta"]["policy_id"] == "v62_candidate"
    assert run["meta"]["normalize_version"] == "v21"
    assert run["meta"]["verify_version"] == "v25"


def test_prespec_policy_mismatch_precedes_client(cli, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "_client", _forbidden)
    spec = tmp_path / "synthetic.yaml"
    spec.write_text("policy_id: legacy\n")
    with pytest.raises(ValueError, match="policy_id"):
        pipeline.run([], config=str(CONFIG), fake=True, spec=str(spec), policy_id="v62_candidate")


def test_saved_report_replays_in_separate_process_and_rejects_legacy(cli, tmp_path):
    import subprocess
    from hyparena.reports import report_html

    candidate, html = cli("--policy-id", "v62_candidate", html=True)
    output = tmp_path / "replay.html"
    command = [sys.executable, "-m", "hyparena.reports.report_html", "--from-run",
               str(tmp_path / "run.json"), "--out", str(output)]
    subprocess.run(command, check=True, timeout=30)
    assert output.read_bytes() == html.encode("utf-8")
    with pytest.raises(ValueError, match="--from-run"):
        report_html.build({"H": candidate}, {}, [], {}, {"method": "v5"})

    cli()
    failed = subprocess.run(command, capture_output=True, text=True, timeout=30)
    assert failed.returncode == 2 and "v62_uncertainty.v1" in failed.stderr
    assert output.read_bytes() == html.encode("utf-8")

@pytest.mark.parametrize("normalize,verify", [("v20", "v24"), ("v21", "v25")])
def test_pasted_text_uses_configured_prompts(cli, monkeypatch, normalize, verify):
    from unittest.mock import Mock
    normalizer = Mock(wraps=pipeline.normalize)
    verifier = Mock(wraps=pipeline.verify)
    monkeypatch.setattr(pipeline, "normalize", normalizer)
    monkeypatch.setattr(pipeline, "verify", verifier)
    run, _ = cli("--policy-id", "v62_candidate", flags=(False,), reuse=False,
                 settings={"normalize_version": normalize, "verify_version": verify})
    assert normalizer.call_args.kwargs["version"] == normalize
    assert verifier.call_args.kwargs["template_version"] == verify
    assert run["items"][0]["outcome"] == "ranked"
    assert run["meta"]["normalize_version"] == normalize
    assert run["meta"]["verify_version"] == verify
    assert not run["meta"]["cards_reused"]


def _mixed_claim(order, flip=False):
    plus = pair("support", 160, "independent")[1]
    plus[0]["fields"] = {"result_ref": "a"}
    plus.append({**plus[0], "fields": {"result_ref": "b"}, "n_total": 85})
    minus = pair("null", 80, "independent")[1]
    for i, record in enumerate(minus, 3):
        record.update(record_id=f"PMID:9500000{i}", cohort_or_trial_id=f"NCT0000000{i}")
    return ClaimVerification(id="c1", evidence=[plus[i] for i in order],
                             counterevidence=minus[::-1] if flip else minus)


def test_record_permutations_keep_scores_provenance_rankings_and_html(cli, monkeypatch):
    from itertools import permutations, product

    def run(claim):
        def verify(client, families, writer, card, **kwargs):
            return Verification(card_id=card.id, claims=[claim.model_copy(deep=True)])

        monkeypatch.setattr(pipeline, "verify", verify)
        return cli("--policy-id", "v62_candidate", html=True)

    original = _mixed_claim((0, 1, 2))
    baseline, report = run(original)
    assert len(baseline["ranking"]) == 3 and baseline["filtered"] == {"H-0002": "unsafe_protocol"}
    for order, flip in product(permutations(range(3)), (False, True)):
        claim = _mixed_claim(order, flip)
        current, html = run(claim)
        for key in ("ranking", "ranking_autonomous", "filtered", "robust", "top_distinct"):
            assert current[key] == baseline[key], (order, flip, key)
        for item, before in zip(current["items"], baseline["items"], strict=True):
            assert item["v62_candidate"] == before["v62_candidate"], (order, flip)
            assert {k: v for k, v in item.items() if k != "v62_input_positions"} == {
                k: v for k, v in before.items() if k != "v62_input_positions"
            }
            positions = item["v62_input_positions"]
            for side in ("evidence", "counterevidence"):
                source_rows = getattr(claim, side)
                saved = item["verification"]["claims"][0][side]
                for i, record in enumerate(saved):
                    source = positions[f"claims[0].{side}[{i}]"]
                    j = int(source.rsplit("[", 1)[1][:-1])
                    assert source == f"claims[0].{side}[{j}]"
                    assert record["record_id"] == source_rows[j].record_id
                    assert record["fields"] == source_rows[j].fields
        assert current["v62_uncertainty"] == baseline["v62_uncertainty"]
        assert html == report
    smaller, smaller_html = run(_mixed_claim((0, 1)))
    assert smaller["v62_uncertainty"] != baseline["v62_uncertainty"]
    assert smaller_html != report


def test_candidate_live_novelty_v52_wires_into_n_axis(tmp_path, monkeypatch):
    """Non-fake pipeline run in v62_candidate calls assess_novelty_v52(policy_id='v62a')
    and passes smooth AxisEstimate into candidate scoring instead of leaving N unknown."""
    from types import SimpleNamespace
    from hyparena.alternatives import alternatives_v3
    from hyparena.novelty import novelty_v52
    from hyparena.reading import implementation as impl_mod

    called = {}

    class _DummyClient:
        calls = 0
        failures = 0

    def fake_verify(client, families, writer, card, **kwargs):
        records = pair("support", 160, "independent")[1]
        records[0]["qualifiers_match"] = {**records[0]["qualifiers_match"], "comparator": "yes"}
        return Verification(card_id=card.id, claims=[ClaimVerification(id="c1", evidence=records)])

    def fake_novelty(client, card, cvs, alt_ver, **kwargs):
        called["policy_id"] = kwargs.get("policy_id")
        return {
            "novelty_score": 0.62,
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "prior_system": "animal_in_vivo",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "early_same_level",
            },
            "biblio": {"biblio_novelty": 0.70, "n_xy": 5, "n_xy_rct": 0},
            "thin_packet": False,
        }

    monkeypatch.setattr(socket.socket, "connect", _forbidden)
    monkeypatch.setattr(pipeline, "build_client", lambda *a, **k: (_DummyClient(), [SimpleNamespace(family="google")], None))
    monkeypatch.setattr(pipeline, "verify", fake_verify)
    monkeypatch.setattr(pubmed, "fetch", lambda *a, **k: {})
    monkeypatch.setattr(pipeline.proximity, "relations", lambda *a: [])
    monkeypatch.setattr(impl_mod, "assess", lambda *a, **k: {})
    monkeypatch.setattr(alternatives_v3, "propose", lambda *a, **k: [])
    monkeypatch.setattr(novelty_v52, "assess_novelty_v52", fake_novelty)

    card = make_base_card()
    card.id = "H-0001"
    card.decisive_experiment.n_planned = 160
    cfg = tmp_path / "live_nov.yaml"
    cfg.write_text(yaml.safe_dump({**yaml.safe_load(CONFIG.read_text()), "external_sources": False}))
    res = pipeline.run(
        ["Example hypothesis"],
        config=str(cfg),
        fake=False,
        K=128,
        k_top=1,
        cards=[card.model_dump(by_alias=True)],
        policy_id="v62_candidate",
    )
    assert called["policy_id"] == "v62a"
    item = res["items"][0]
    assert item["novelty_v52"]["claim_system"] == "human_in_vivo"
    n_axis = item["v62_candidate"]["axes"]["N"]
    assert "novelty_unknown" not in n_axis["reasons"]
    assert item["v62_candidate"]["novelty_score"] == n_axis["mu"]
    assert 0.40 < n_axis["mu"] < 0.70
