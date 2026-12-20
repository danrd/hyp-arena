"""docs/method/manual.md section 12 states the constants of the rules; they must equal the code."""
import math
import re
from pathlib import Path

import yaml

from hyparena.scoring import rules_v3 as r3
from hyparena.scoring import v3_levels as lv
from hyparena.reading.effect_class import from_phrase
from hyparena.scoring import aspid_v3, rules_v32 as r32

MANUAL = Path(__file__).resolve().parents[2] / "docs" / "method" / "manual.md"
HISTORY = Path(__file__).resolve().parents[2] / "archive" / "docs" / "method-history.md"   # earlier versions


def _weights_before_2026_11_15(monkeypatch):
    """History rows were computed with the record weights in force before 2026-11-15 (weight-sources F2, F7, F8, F9)."""
    from hyparena.scoring import v3_levels as lv
    monkeypatch.setattr(r32, "LOGLR_LAMBDA", 2 * math.atanh(2 / 3) / 0.6)
    monkeypatch.setattr(r32, "FOLD_REST", 0.25)
    monkeypatch.setattr(r32, "CLASS_WEIGHT", 1.0)
    monkeypatch.setattr(lv, "PRECLINICAL_REVIEW", 2 / 3)


def _with_history() -> str:
    return MANUAL.read_text() + "\n" + HISTORY.read_text()


def _constants() -> dict:
    text = MANUAL.read_text()
    block = re.search(r"## 14\. Constants.*?```yaml\n(.*?)```", text, re.S).group(1)
    return yaml.safe_load(block)


def test_manual_constants_equal_the_code():
    c = _constants()
    assert c["link_thresholds"] == {"moderate": r3.MODERATE, "strong": r3.STRONG, "strong_min_independent": 2}
    assert c["informativeness_cap"] == r3.I_CAP
    assert c["effect_unclear_weight"] == lv.weight("effect", "unclear")
    assert [lv.precision_band(n) for n in (29, 30, 99, 100, 299, 300)] == \
        ["lt30", "30_99", "30_99", "100_299", "100_299", "ge300"] and c["precision_bands"] == [30, 100, 300]
    assert {k: list(v) for k, v in c["scales"].items()} == {k: list(v) for k, v in lv.SCALES.items()}


def test_manual_rule_a_thresholds_equal_the_code():
    a = _constants()["effect_class_rule_a"]
    assert from_phrase(f"OR {a['odds_ratio']['large']}") == "large" and from_phrase(f"OR {a['odds_ratio']['medium']}") == "medium"
    assert from_phrase("OR 1.5") == "small" and from_phrase("3-fold") == "large"
    assert from_phrase(f"RR {a['risk_ratio']['large']}") == "large" and from_phrase(f"HR {a['risk_ratio']['medium']}") == "medium"
    assert from_phrase("RR 1.3") == "small" and from_phrase("IRR 0.67") == "medium"
    assert r32.RISK_RATIO_LINE == a["risk_ratio"]["medium"]
    sd = a["standardised_difference"]
    assert from_phrase(f"d = {sd['large']}") == "large" and from_phrase(f"d = {sd['medium']}") == "medium"
    assert "percent" not in a and from_phrase("35% increase") == "unclear"     # a percent without its variability has no class


def test_manual_v32_constants_and_profiles_equal_the_code():
    c = _constants()
    v = c["v32"]
    assert abs(v["c_anchor"] - r32.C_ANCHOR) < 1e-5 and v["fold_rest"] == r32.FOLD_REST and v["p_floor_aspid"] == aspid_v3.P_FLOOR
    assert r32.precision(None) == v["precision"]["floor"] and r32.precision(v["precision"]["full_at_n"]) == 1.0
    assert r32.precision(v["precision"]["full_at_n"] - 1) < 1.0
    assert {k: p.tiers for k, (p, _) in aspid_v3.load().items()} == c["profiles"]
    from hyparena.novelty import novelty_v34 as nv
    assert c["v34"] == {"preclinical_precision": r32.PRECLINICAL_PRECISION, "novelty_levels": list(nv.LEVELS)}
    from hyparena.reading import review_kind as rk
    assert c["meta_certainty"] == {**rk.CERTAINTY_WEIGHT, "not_reported": rk.NOT_REPORTED}
    from hyparena.scoring import v3_extra as vx                   # feasibility, written out after an outside report (2026-11-11)
    f = c["feasibility"]
    assert f["system"] == vx.SYSTEM_COST
    assert {k: round(v, 6) for k, v in vx.DURATION_COST.items()} == f["duration"]
    for bound, score in f["n_bands"]:
        assert abs(vx._n_score(bound - 1) - score) < 1e-6 and vx._n_score(bound) < score
    assert vx._n_score(1000) == 0.0


def test_manual_worked_example_is_what_the_code_gives(monkeypatch):
    _weights_before_2026_11_15(monkeypatch)
    monkeypatch.setattr(r32, "EMPTY_SLOTS", "count")                     # history: v3.3-v3.6 averaged empty slots in
    monkeypatch.setattr(r32, "STEPS_SLOT", "separate")                   # history: each step was its own place until v3.10
    from hyparena.scoring import rules_v3 as r3
    from hyparena.card.models import ClaimVerification
    from tests.infra.test_analyze import _case
    from tests.scoring.test_rules_v3 import rec
    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)
    c, cvs, alts = _case()
    ev = lambda extra=(): r32.evaluate(c, cvs + list(extra), alts, fold=True, neutral_unverified=True)
    e = ev()
    text = _with_history()
    row = f"| v3.3 | S {e.links['c1'][0]:.3f} (F {e.links['c1'][3]:.3f}) | no record, not in P | S {e.links['c3'][0]:.3f} (F {e.links['c3'][3]:.2f}) | " \
          f"{e.P:.3f} [{e.P_lo:.3f}; {e.P_hi:.3f}] | {e.support_share:.3f} | {e.I:.3f} | {e.scope} | {e.V:.3f} |"
    assert row in text, row
    e2 = ev([ClaimVerification(id="c2", evidence=[rec(5, "animal", n=40, effect="large")])])
    assert f"| S {e2.links['c2'][0]:.3f} | | {e2.P:.3f} | {e2.support_share:.3f} | | {e2.scope} | {e2.V:.3f} |" in text
    e3 = ev([ClaimVerification(id="c2", counterevidence=[rec(6, "animal", n=40, effect="large")])])
    assert f"| S {e3.links['c2'][0]:.3f} | | {e3.P:.3f} | {e3.support_share:.3f} |" in text
    from hyparena.scoring import aspid_v3
    pts = {k: ({"P": x.P, "scope": x.scope, "I": x.I, "headroom_I": x.I, "gate": "pass"}, {"support_share": x.support_share, "chain_state": x.chain_state}) for k, x in (("a", e), ("b", e2))}
    for prof in ("evidence", "funding"):
        r = aspid_v3.rank(pts, prof, K=10000)
        assert r.expected["b"] > r.expected["a"]                     # support found: the score rises under every profile


def test_manual_worked_example_v34(monkeypatch):
    _weights_before_2026_11_15(monkeypatch)
    monkeypatch.setattr(r32, "EMPTY_SLOTS", "count")                     # history: v3.3-v3.6 averaged empty slots in
    monkeypatch.setattr(r32, "STEPS_SLOT", "separate")                   # history: each step was its own place until v3.10
    from hyparena.novelty import novelty_v34 as nv
    from hyparena.card.models import ClaimVerification
    from tests.infra.test_analyze import _case
    from tests.scoring.test_rules_v3 import rec
    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)
    c, cvs, alts = _case()
    ev = lambda extra=(): r32.evaluate(c, cvs + list(extra), alts, v34=True)
    e = ev()
    text = _with_history()
    row = f"| v3.4 | S {e.links['c1'][0]:.3f} (F {e.links['c1'][3]:.3f}) | no record, R 1 | S {e.links['c3'][0]:.3f} (F {e.links['c3'][3]:.2f}) | " \
          f"{e.P:.3f} | {e.support_share:.3f} | {e.I:.3f} | {e.scope} | {e.V:.3f} |"
    assert row in text, row
    e2 = ev([ClaimVerification(id="c2", evidence=[rec(5, "animal", n=40, effect="large")])])
    assert f"| v3.4, with one mouse study of 40 for c2 | | S {e2.links['c2'][0]:.3f} | | {e2.P:.3f} | {e2.support_share:.3f} | | {e2.scope} | {e2.V:.3f} |" in text
    e3 = ev([ClaimVerification(id="c2", counterevidence=[rec(6, "animal", n=40, effect="large")])])
    assert f"| v3.4, with one mouse study of 40 against c2 | | S {e3.links['c2'][0]:.3f} | | {e3.P:.3f} | {e3.support_share:.3f} |" in text
    assert nv.novelty(c, cvs, e) == "new_context" and "Novelty: new context" in text
    from hyparena.scoring import aspid_v3
    pts = {k: ({"P": x.P, "scope": x.scope, "I": x.I, "headroom_I": x.I, "gate": "pass"},
               {"support_share": x.support_share, "chain_state": x.chain_state, "N": "new_context"}) for k, x in (("a", e), ("b", e2))}
    for prof, (p, ids) in aspid_v3.load().items():
        if "support_share" not in ids and "chain_state" not in ids:
            continue
        r = aspid_v3.rank(pts, prof, K=10000)
        assert r.expected["b"] > r.expected["a"]                     # support found: the score rises


def test_manual_worked_example_v36(monkeypatch):
    _weights_before_2026_11_15(monkeypatch)
    monkeypatch.setattr(r32, "EMPTY_SLOTS", "count")                     # history: v3.3-v3.6 averaged empty slots in
    monkeypatch.setattr(r32, "STEPS_SLOT", "separate")                   # history: each step was its own place until v3.10
    from hyparena.card.models import ClaimVerification
    from tests.infra.test_analyze import _case
    from tests.scoring.test_rules_v3 import rec
    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)
    c, cvs, alts = _case()
    ev = lambda extra=(): r32.evaluate(c, cvs + list(extra), alts, v36=True)
    e = ev()
    text = _with_history()
    row = f"| v3.6 | S {e.links['c1'][0]:.3f} (F {e.links['c1'][3]:.3f}) | no record | S {e.links['c3'][0]:.3f} (F {e.links['c3'][3]:.3f}) | " \
          f"evidence balance {e.chain_state:.3f} | | {e.I:.3f} | {e.scope} | |"
    assert row in text, row
    e2 = ev([ClaimVerification(id="c2", evidence=[rec(5, "animal", n=40, effect="large")])])
    assert f"| v3.6, with one mouse study of 40 for c2 | | S {e2.links['c2'][0]:.3f} | | evidence balance {e2.chain_state:.3f} |" in text
    e3 = ev([ClaimVerification(id="c2", counterevidence=[rec(6, "animal", n=40, effect="large")])])
    assert f"| v3.6, with one mouse study of 40 against c2 | | S {e3.links['c2'][0]:.3f} | | evidence balance {e3.chain_state:.3f} |" in text


def test_manual_v36_constants_equal_the_code():
    import yaml
    block = MANUAL.read_text().split("## 14. Constants (checked against the code)")[1].split("```yaml")[1].split("```")[0]
    v = yaml.safe_load(block)["v36"]
    assert abs(v["loglr_lambda"] - r32.LOGLR_LAMBDA) < 1e-5 and abs(v["effect_full_from"] - r32.EFFECT_FULL_FROM) < 1e-9
    assert v["class_weight"] == r32.CLASS_WEIGHT and abs(v["preclinical_review"] - lv.PRECLINICAL_REVIEW) < 1e-5
    d = dict(v["design_grade3"])
    assert d.pop("other") == 0.25 and d == r32.DESIGN_GRADE3
    assert yaml.safe_load(block)["v37"]["empty_slots"] == r32.EMPTY_SLOTS


def test_manual_names_table_matches_code():
    """Section 10a lists every display name the code uses (user note 2026-11-09: outside reports must use the same names)."""
    from hyparena.reports import report_html as rh
    from hyparena.reports import report_v2 as r2
    text = (Path(__file__).resolve().parents[2] / "docs" / "method" / "manual.md").read_text(encoding="utf-8")
    sec = text[text.index("## 10a."):text.index("## 11.")]
    pairs = [(k, v[0]) for d in (rh.IND_NAMES, rh.LINK_NAMES, rh.DESIGN_NAMES, rh.DISC, r2.FLAG_NAMES) for k, v in d.items()]
    pairs += [(k or "unknown", v[0]) for k, v in rh.NOVELTY_NAMES.items()] + list(r2.PROFILE_LABEL.items())
    for code, ru in pairs:
        assert f"| `{code}` | {ru} |" in sec, (code, ru)


def test_manual_worked_example_v37(monkeypatch):
    """v3.7: a slot with no record is left out of the balance (history: each step its own place until v3.10)."""
    _weights_before_2026_11_15(monkeypatch)
    monkeypatch.setattr(r32, "STEPS_SLOT", "separate")
    from hyparena.card.models import ClaimVerification
    from tests.infra.test_analyze import _case
    from tests.scoring.test_rules_v3 import rec
    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)
    monkeypatch.setattr(r32, "EMPTY_SLOTS", "skip")
    c, cvs, alts = _case()
    e = r32.evaluate(c, cvs, alts, v36=True)
    text = _with_history()
    assert f"| v3.7 | S {e.links['c1'][0]:.3f} (F {e.links['c1'][3]:.3f}) | no record, not averaged | S {e.links['c3'][0]:.3f} (F {e.links['c3'][3]:.3f}) | evidence balance {e.chain_state:.3f} |" in text
    e2 = r32.evaluate(c, cvs + [ClaimVerification(id="c2", evidence=[rec(5, "animal", n=40, effect="large")])], alts, v36=True)
    assert f"| v3.7, with one mouse study of 40 for c2 | | S {e2.links['c2'][0]:.3f} | | evidence balance {e2.chain_state:.3f} |" in text


def test_manual_worked_example_current(monkeypatch):
    """v3.10: every step before the outcome is one place, by its weakest step with data (STEPS_SLOT = "min")."""
    from hyparena.card.models import ClaimVerification
    from tests.infra.test_analyze import _case
    from tests.scoring.test_rules_v3 import rec
    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)
    assert r32.STEPS_SLOT == "min" == _constants()["v310"]["steps_slot"] and r32.EMPTY_SLOTS == "skip"
    c, cvs, alts = _case()
    e = r32.evaluate(c, cvs, alts, v36=True)
    text = MANUAL.read_text()
    assert f"| as given | S {e.links['c1'][0]:.3f} (F {e.links['c1'][3]:.3f}) | no record | S {e.links['c3'][0]:.3f} (F {e.links['c3'][3]:.3f}) | evidence balance {e.chain_state:.3f} |" in text
    e2 = r32.evaluate(c, cvs + [ClaimVerification(id="c2", evidence=[rec(5, "animal", n=40, effect="large")])], alts, v36=True)
    assert f"| with one mouse study of 40 for c2 | | S {e2.links['c2'][0]:.3f} | | evidence balance {e2.chain_state:.3f} |" in text
    e3 = r32.evaluate(c, cvs + [ClaimVerification(id="c2", counterevidence=[rec(5, "animal", n=40, effect="none")])], alts, v36=True)
    assert f"| with one mouse study of 40 against c2 | | S {e3.links['c2'][0]:.3f} | | evidence balance {e3.chain_state:.3f} |" in text


def test_manual_threat_checklist_equals_the_code():
    """v3.11: the checklist of methodological threats per system and its support in I."""
    from hyparena.alternatives import threats
    c = _constants()["v311"]
    assert c["threat_checklist_support"] == threats.A_CHECKLIST
    assert {k: list(v) for k, v in c["threats"].items()} == {k: list(v) for k, v in threats.THREATS.items()}


def test_manual_worked_example_threat_checklist_line():
    """v3.11: the worked example's sentence on what the checklist would add."""
    from tests.alternatives.test_threats import BLIND_RCT, _card
    from hyparena.alternatives import threats
    k = threats.checklist(_card(registry=BLIND_RCT))["share"]
    add = threats.A_CHECKLIST * k / 1.5
    assert f"(share {k:.2f}) and add 0.5 · {k:.2f} / 1.5 = {add:.2f} to I." in MANUAL.read_text().replace("\n", " ")


def test_manual_v40_constants_equal_the_code():
    from hyparena import METHOD_V4_VERSION
    from hyparena.alternatives import alternatives_v3
    from hyparena.reading import implementation as impl_mod
    from hyparena.scoring import rules_v4, trend_genetics, v3_extra

    v40 = _constants()["v40"]
    assert v40["method_version"] == METHOD_V4_VERSION == "v4.4"
    assert v40["component_readiness_scores"] == impl_mod.COMPONENT_SCORE_V4
    ia = v40["v42_uncertainty_fees"]
    assert ia == {
        "translational_prereq_i_factor": rules_v4.TRANSLATIONAL_PREREQ_I_FACTOR,
        "ex_vivo_prereq_i_factor": rules_v4.EX_VIVO_PREREQ_I_FACTOR,
        "unclear_scope_i_factor": rules_v4.UNCLEAR_SCOPE_I_FACTOR,
        "unobtainable_model_i_factor": rules_v4.UNOBTAINABLE_MODEL_I_FACTOR,
        "unvalidated_component_i_factor": rules_v4.UNVALIDATED_COMPONENT_I_FACTOR,
        "preclinical_scale_fee": v3_extra.PRECLINICAL_SCALE_FEE,
        "readiness_floor_mult": v3_extra.READINESS_FLOOR_MULT,
    }
    assert v40["v43_informativeness_and_feasibility"] == {
        "i_trial_a_ref": alternatives_v3.I_TRIAL_A_REF,
        "i_trial_top_k": alternatives_v3.I_TRIAL_TOP_K,
        "arm_burden_mult": v3_extra.ARM_BURDEN_MULT,
        "ex_vivo_human_system_cost": v3_extra.EX_VIVO_HUMAN_SYSTEM_COST,
        "modality_cost": v3_extra.MODALITY_COST,
    }
    assert v40["attention_momentum"] == {
        "min_pubmed_base": trend_genetics.MIN_PUBMED_BASE,
        "min_preprint_base": trend_genetics.MIN_PREPRINT_BASE,
        "min_trials_base": trend_genetics.MIN_TRIALS_BASE,
    }
    cfg_v4 = yaml.safe_load((Path(__file__).resolve().parents[2] / "configs" / "runs" / "v4-flash.yaml").read_text(encoding="utf-8"))
    for key in ("normalize_version", "verify_version", "propose_alternatives_version", "implementation_version"):
        assert v40[key] == cfg_v4[key]


def test_manual_v60_constants_and_profiles_equal_the_code():
    from hyparena import METHOD_V5_VERSION
    from hyparena.alternatives import alternatives_v3
    from hyparena.scoring import aspid_v3, rules_v5, trend_genetics, v3_extra

    v60 = _constants()["v60"]
    assert v60["method_version"] == METHOD_V5_VERSION == "v6.0"
    cfg_v5 = yaml.safe_load((Path(__file__).resolve().parents[2] / "configs" / "runs" / "v5-flash.yaml").read_text(encoding="utf-8"))
    for key in ("normalize_version", "verify_version", "propose_alternatives_version", "implementation_version", "novelty_version"):
        assert v60[key] == cfg_v5[key]
    assert v60["adequacy_levels"] == list(rules_v5.ADEQUACY_LEVELS)
    assert v60["feasibility_v5"] == {
        "tier_cost": v3_extra.TIER_COST_V5,
        "duration_cost": v3_extra.DUR_COST_V5,
        "modality_cost": v3_extra.MODALITY_COST,
    }
    assert v60["proposed_alternative_fallback"] == {
        "prior_a": alternatives_v3.I_TRIAL_PROPOSED_FALLBACK_A,
        "max_i": alternatives_v3.I_TRIAL_PROPOSED_FALLBACK_MAX,
    }
    assert v60["hype_momentum"] == {
        "clamp": trend_genetics.HYPE_CLAMP,
        "min_nih_base": trend_genetics.MIN_NIH_BASE,
        "min_hn_base": trend_genetics.MIN_HN_BASE,
        "min_wiki_baseline": trend_genetics.MIN_WIKI_BASELINE,
        "min_wiki_total": trend_genetics.MIN_WIKI_TOTAL,
    }
    assert {k: p.tiers for k, (p, _) in aspid_v3.load(aspid_v3.PROFILES_V5).items()} == v60["profiles_v5"]


def test_manual_worked_example_v60(monkeypatch):
    """Method v6.0 (`rules_v5.evaluate`) worked-example rows in section 13 must match the code."""
    from hyparena.card.models import ClaimVerification
    from hyparena.scoring import rules_v5 as r5
    from tests.infra.test_analyze import _case
    from tests.scoring.test_rules_v3 import rec

    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)
    c, cvs, alts = _case()
    text = MANUAL.read_text(encoding="utf-8")
    e = r5.evaluate(c, cvs, alts)
    assert f"| v6.0 as given | {e.chain_state:.3f} | {e.I:.3f} | {e.adequacy} | {e.feasibility:.3f} | {e.scope} | {e.gate} |" in text
    e2 = r5.evaluate(c, cvs + [ClaimVerification(id="c2", evidence=[rec(5, "animal", n=40, effect="large")])], alts)
    assert f"| v6.0 + mouse study of 40 for c2 | {e2.chain_state:.3f} | {e2.I:.3f} | {e2.adequacy} | {e2.feasibility:.3f} | {e2.scope} | {e2.gate} |" in text
    e3 = r5.evaluate(c, cvs + [ClaimVerification(id="c2", counterevidence=[rec(5, "animal", n=40, effect="none")])], alts)
    assert f"| v6.0 + mouse study of 40 against c2 | {e3.chain_state:.3f} | {e3.I:.3f} | {e3.adequacy} | {e3.feasibility:.3f} | {e3.scope} | {e3.gate} |" in text
