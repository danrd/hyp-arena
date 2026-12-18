from copy import deepcopy

import pytest

from scripts.validation import pair_outcomes as po

ABST = frozenset({None, "unparsed"})


def test_same_meaning_classes():
    c = lambda a, b, e=("x", "x"): po.classify("same", e, a, b, ABST)
    assert c("x", "x") == "kept_correct"
    assert c("y", "y") == "kept_wrong"
    assert c("x", "y") == "broken_lost"
    assert c("y", "x") == "broken_gained"
    assert c("y", "z") == "broken_both_wrong"
    assert c("x", None) == "abstain_partial"
    assert c(None, "z") == "broken_both_wrong"
    assert c(None, "unparsed") == "abstain_both"
    # an expected refusal value is a correct answer, not an abstention
    assert c(None, None, (None, None)) == "kept_correct"


def test_distinct_classes_expose_false_merges():
    c = lambda a, b: po.classify("distinct", ("x", "y"), a, b, ABST)
    assert c("x", "y") == "discriminated"
    assert c("x", "x") == "false_merge"
    assert c("y", "y") == "false_merge"
    assert c("x", "z") == "wrong_split"
    assert c(None, None) == "abstain_both"
    assert c("x", None) == "abstain_partial"
    with pytest.raises(ValueError):
        po.classify("distinct", ("x", "x"), "x", "x")


def test_guards():
    assert po.classify("reject", ("NCT01234567", None), "NCT01234567", None) == "rejected"
    assert po.classify("reject", ("NCT01234567", None), "NCT01234567", "NCT01234567") == "false_accept"
    assert po.classify("reject", ("NCT01234567", None), "NCT01234567", "NCT01234568") == "other_value"
    assert po.classify("reject", ("NCT01234567", None), None, None) == "anchor_wrong"
    assert po.classify("conflict", (None, "conflict"), None, "conflict", refs=["A", "B"]) == "conflict_flagged"
    assert po.classify("conflict", (None, "conflict"), None, "present") == "silent_pick"
    assert po.classify("collision", ("trial", "trail"), "trial", "trail") == "literal"
    assert po.classify("collision", ("trial", "trail"), "trial", "trial") == "recovered_unconfirmed"


def test_first_divergence_skips_uncomputed_and_finds_merge():
    order = ["S0", "S1", "S2", "S3", "S4", "S5", "S6"]
    left = {"S1": "neg", "S4": ("monitoring", "negated"), "S6": 0.5}
    right = {"S1": "-", "S4": ("monitoring", "affirmed"), "S6": 0.5}
    stage, trail = po.first_divergence(order, "distinct", "S4", left, right)
    assert stage == "S6"
    assert ("S5", "not_computed") in trail and ("S4", "differ") in trail
    stage, _ = po.first_divergence(order, "distinct", "S1", {"S1": "neg"}, {"S1": "neg"})
    assert stage == "S1"
    stage, trail = po.first_divergence(order, "same", "S3", {"S3": "c1", "S4": "v"}, {"S3": "c1", "S4": None},
                                       abstain=ABST)
    assert stage is None and trail[1] == ("S4", "abstain")
    with pytest.raises(ValueError):
        po.first_divergence(order, "same", "S9", {}, {})


def test_certification_needs_a_discriminated_contrast():
    rows = [dict(unit="u1", kind="invariance", outcome="kept_correct"),
            dict(unit="u1", kind="control", outcome="discriminated"),
            dict(unit="u2", kind="invariance", outcome="kept_correct"),
            dict(unit="u2", kind="control", outcome="false_merge"),
            dict(unit="u3", kind="invariance", outcome="kept_correct"),
            dict(unit="u3", kind="invariance", outcome="broken_lost")]
    credit = [r["credit"] for r in po.certify(rows)]
    assert credit == ["credited", "discriminated", "kept_uncertified", "false_merge", "no_control", "broken_lost"]


def test_spec_is_consistent_and_checks_bite():
    spec, disputes = po.load(po.SPEC), po.load(po.DISPUTES)
    obligations = po.load(po.ROOT / spec["reuses"]["obligations_v1"])
    probes = po.load(po.ROOT / spec["reuses"]["probes_v1"])
    assert po.validate(spec, disputes, obligations, probes) == []
    bad = deepcopy(spec)
    del bad["crosswalk"]["obligations_v1"][41]
    bad["minimal_change"]["negation"]["may_merge"] = ["S0"]
    bad["same_meaning"]["synonym"]["merge_at"] = "S9"
    errs = po.validate(bad, disputes, obligations, probes)
    assert any("obligation index" in e for e in errs)
    assert any("may_merge" in e for e in errs)
    assert any("merge_at" in e for e in errs)


def test_reclassify_v1_shape():
    spec = po.load(po.SPEC)

    def row(group, case, lang, adapter, a, b, exp):
        return dict(group=group, case=case, language=lang, adapter=adapter, expected=exp,
                    left={"output": {"target": a}}, right={"output": {"target": b}})
    report = {"rows": [
        row("delete", "monitor", "ru", "safety", 0.0, 0.0, [0.5, 0.5]),
        row("delete", "no_monitor", "ru", "safety", 0.0, 0.0, [0.0, 0.0]),
        row("contrast", "monitor/no_monitor", "ru", "safety", 0.0, 0.0, [0.5, 0.0]),
        row("delete", "paired", "en", "pairing", "paired", "paired", ["paired", "paired"]),
        row("contrast", "paired/parallel", "en", "pairing", "paired", "parallel", ["paired", "parallel"]),
        row("delete", "count", "en", "size", 50, 50, [50, 50]),
        row("identifier", "registry-7", "shared", "registry", "NCT01234567", None, ["NCT01234567", None]),
    ]}
    out = po.reclassify(report, spec)
    credit = {(r["case"], r["language"]): r["credit"] for r in out["rows"]}
    assert credit[("no_monitor", "ru")] == "kept_uncertified"     # right by constant output, not by reading
    assert credit[("monitor", "ru")] == "kept_wrong"
    assert credit[("paired", "en")] == "credited"
    assert credit[("count", "en")] == "no_control"
    assert credit[("registry-7", "shared")] == "rejected"


def test_equivalence_is_a_relation_not_a_grouping_key():
    profile = "ctgov-visit-window-10pct"
    assert po.classify("equivalent", (30.44, 30), 30.44, 30, profile=profile) == "kept_correct"
    assert po.classify("equivalent", (30.44, 30), 30, 30, profile=profile) != "kept_correct"
    assert po.equivalent(90, 100, profile)
    assert not po.equivalent(89, 100, profile)
    assert po.equivalent(2, 3, profile)
    with pytest.raises(ValueError):
        po.equivalent(1, 1, None)
    assert not po.exact({"value": 0}, {"value": False})


def test_permitted_merge_requires_fact_and_guard_failures_are_independent():
    for left, hit in [({"S4": "neg", "S6": 0}, None), ({"S6": 0}, "S6")]:
        result, _ = po.first_divergence(["S4", "S6"], "distinct", "S4", left,
                                        {"S4": "pos", "S6": 0}, may_merge=["S6"])
        assert result == hit
    assert po.guard_flags(("id", None), "wrong", "id") == ["anchor_wrong", "false_accept"]
    assert po.classify("conflict", (None, "conflict"), None, "conflict",
                       refs=["a", "a"]) == "unverified_conflict"
    assert po.classify("conflict", (None, "conflict"), None, "conflict") == "unverified_conflict"


def test_all_mandatory_controls_must_pass():
    rows = [dict(unit="u", kind=k, outcome=o) for k, o in [
        ("invariance", "kept_correct"), ("control", "discriminated"), ("control", "false_merge")]]
    assert po.certify(rows)[0]["credit"] == "kept_uncertified"
