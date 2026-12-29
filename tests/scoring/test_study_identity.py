"""Frozen P1a controls. No replacement of the key, gate or scoring functions."""
import pytest

from hyparena import prespec
from hyparena.card.models import ClaimVerification, EvidenceRecord
from hyparena.scoring import rules_v3, rules_v32, rules_v5, study_identity
from scripts.validation import independence_grid as grid


OTHER = "NCT00000002"


def score(*claims, card=None, alternatives=None, **kw):
    return rules_v5.evaluate(card or grid.eg.make_base_card(), list(claims), alternatives,
                             policy_id="identity_only", **kw)


def background_card():
    card = grid.eg.make_base_card()
    bg = card.claims[0].model_copy(update=dict(id="c0", part="premise", role="premise", link=None,
                                               chain_role="background", chain_roles=["background"],
                                               primary=False, required_for_balance=False))
    card.claims.insert(0, bg)
    return card


def test_frozen_identity_pilot_and_legacy():
    spec = prespec.load(grid.SPEC)
    legacy = grid.run(spec["identity_pilot"])
    candidate = grid.run(spec["identity_pilot"], "identity_only")
    assert candidate["input_sha256"] == legacy["input_sha256"] == spec["identity_pilot"]["input_sha256"]
    assert legacy["failed_pairs"] == 12
    assert len(candidate["pairs"]) == 24 and not candidate["failed_pairs"]
    assert sum(k.endswith("/independent") for k in candidate["pairs"]) == 4
    for k, row in candidate["pairs"].items():
        for side in ("before", "after"):
            assert row[side]["version"] == spec["identity_only"]["emitted_version"]
            if side == "before" or not legacy["pairs"][k]["failures"]:
                assert all(row[side][f] == legacy["pairs"][k][side][f] for f in grid.FIELDS)


@pytest.mark.parametrize("a,b", [(grid.TRIAL, OTHER), (OTHER, grid.TRIAL)])
@pytest.mark.parametrize("finding", ["support", "null"])
def test_conflicting_ids_have_no_vote_or_pooled_n(a, b, finding):
    rec = dict(grid.pair(finding, 160, "copy")[0], reports_trial=a, cohort_or_trial_id=b)
    side = "evidence" if finding == "support" else "counterevidence"
    cv = ClaimVerification(id="c1", **{side: [rec]})
    before = cv.model_dump()
    result = score(cv)
    assert result.gate == "pass" and result.coverage == 0
    assert result.links["c1"][3:] == [0, 0]
    assert result.identity_trace[0]["reason"] == "id_conflict"
    assert result.identity_trace[0]["group_key"] is None
    assert cv.model_dump() == before and not getattr(cv, side)[0]._study_key
    direct = grid.pair("null", 160 if finding == "support" else 80, "copy")[0]
    cv.counterevidence.append(EvidenceRecord(**direct))
    assert score(cv).gate == ("filtered" if finding == "support" else "pass")


def test_conflicts_cannot_return_through_background_no_stance_or_alternatives():
    rec = dict(grid.pair("null", 160, "copy")[0], reports_trial=OTHER, relation_to_claim="direct_support")
    bg = ClaimVerification(id="c0", evidence=[rec])
    alt = ClaimVerification(id="alt", evidence=[rec])
    cv = ClaimVerification(id="c1", no_stance=[dict(rec, relation_to_claim="related")])
    main, alts, _ = study_identity.prepare([bg, cv], {"alt": alt})
    assert not main[0].evidence and not main[1].no_stance and not alts["alt"].evidence
    result = score(bg, cv, card=background_card(), alternatives={"alt": alt})
    assert not result.routed_contradicting_alt_pmids and result.coverage == 0
    assert [d["reason"] for d in result.identity_trace] == ["id_conflict"] * 3


def test_ordinal_strength_and_group_count_use_the_same_key():
    first, records = grid.pair("support", 300, "mixed_fields")
    records[1].update(reports_trial=" CT.gov: nct 00000001 ", cohort_or_trial_id=grid.TRIAL)
    cv = ClaimVerification(id="c1", evidence=records)
    single = ClaimVerification(id="c1", evidence=[first])
    (one, both), _, _ = study_identity.prepare([single, cv], {})
    claim = grid.eg.make_base_card().claims[0]
    assert rules_v3._independent(both.evidence) == 1
    assert len({rules_v32.group_key(r) for r in both.evidence}) == 1
    assert rules_v3.link_level(one, claim, "v3.1") == rules_v3.link_level(both, claim, "v3.1")
    assert score(single).links == score(cv).links
    records[1].update(reports_trial=OTHER, cohort_or_trial_id=OTHER, lab_or_cohort=first["lab_or_cohort"])
    independent = ClaimVerification(id="c1", evidence=records)
    (two,), _, _ = study_identity.prepare([independent], {})
    assert rules_v3._independent(two.evidence) == 2
    assert rules_v3.link_level(two, claim, "v3.1")[0] == "strong"
    assert score(independent).links["c1"][3] > score(single).links["c1"][3]


def test_background_pair_folds_before_gate():
    first, records = grid.pair("null", 80, "mixed_fields")
    card = background_card()
    single = ClaimVerification(id="c0", counterevidence=[first])
    duplicate = ClaimVerification(id="c0", counterevidence=records)
    (one, both), _, _ = study_identity.prepare([single, duplicate], {})
    with rules_v32.method(v36=True):
        weights = [rules_v32.side_weight(cv.counterevidence, card.claims[0], True, True, True) for cv in (one, both)]
    assert weights[0] == weights[1] > 0
    assert score(single, card=card).gate == score(duplicate, card=card).gate == "pass"
    assert rules_v5.evaluate(card, [duplicate]).gate_reason == "refuted_background"


def test_only_attributed_fields_are_normalized():
    rec = grid.pair("support", 80, "copy")[0]
    rec.update(cohort_or_trial_id="NCT123", quote=f"Other work: {grid.TRIAL}", _study_key="forged")
    original = EvidenceRecord.model_validate(rec)
    assert original._study_key is None
    group, trace = study_identity.resolve(original)
    assert group.startswith("fallback:") and trace["reason"] == "unresolved_registry"
    assert trace["fields"]["cohort_or_trial_id"]["status"] == "invalid"
    assert trace["fields"]["reports_trial"]["status"] == "missing"


def test_non_nct_registry_resolves_as_registry_match():
    rec = EvidenceRecord.model_validate(
        dict(grid.pair("support", 80, "copy")[0], reports_trial=" ISRCTN: isrctn 12345678 ", cohort_or_trial_id="")
    )
    group, trace = study_identity.resolve(rec)
    assert group == "registry:ISRCTN12345678" and trace["reason"] == "registry_match"
    rec_euctr = EvidenceRecord.model_validate(
        dict(grid.pair("support", 80, "copy")[0], reports_trial="EudraCT: 2020-001234-56", cohort_or_trial_id="2020-001234-56")
    )
    group2, trace2 = study_identity.resolve(rec_euctr)
    assert group2 == "registry:EUCTR2020-001234-56" and trace2["reason"] == "registry_match"


def test_policy_is_explicit_local_and_not_serialized_into_legacy():
    card = grid.eg.make_base_card()
    cv = ClaimVerification(id="c1", counterevidence=grid.pair("null", 80, "mixed_fields")[1])
    before = rules_v5.evaluate(card, [cv]).as_dict()
    candidate = score(cv, card=card).as_dict()
    assert before["gate"] == "filtered" and candidate["gate"] == "pass"
    assert candidate["policy_id"] == "identity_only" and "identity_trace" not in before
    assert before == rules_v5.evaluate(card, [cv], policy_id="legacy").as_dict()
    assert all(r._study_key is None and "_study_key" not in r.model_dump() for r in cv.counterevidence)
    with pytest.raises(ValueError, match="policy"):
        rules_v5.evaluate(card, [cv], policy_id="typo")


def test_d6_keeps_both_source_ids_but_only_one_trial_vote():
    first, pair = grid.pair("null", 80, "mixed_fields")
    card = background_card()

    def routed(records):
        bg = ClaimVerification(id="c0", evidence=[dict(r, relation_to_claim="direct_support") for r in records])
        return score(bg, ClaimVerification(id="c1"), card=card)

    single, duplicate = routed([first]), routed(pair)
    assert len(duplicate.routed_contradicting_alt_pmids["background_null"]) == 2
    assert duplicate.links["c1"][4] == single.links["c1"][4] > 0
    assert duplicate.chain_state == single.chain_state
