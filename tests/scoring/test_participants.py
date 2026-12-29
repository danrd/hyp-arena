"""P1b integration controls. All membership declarations here are synthetic."""
from copy import deepcopy
from itertools import product

import pytest

from hyparena import prespec
from hyparena.card.models import ClaimVerification
from hyparena.scoring import rules_v3, rules_v5
from scripts.validation import participant_grid as grid, independence_grid as pilot


@pytest.fixture
def data():
    return grid.fixtures(prespec.load(grid.SPEC))


def run(data, *names, **options):
    records, plan = data
    cv = grid.verification(names, records)
    return rules_v5.evaluate(pilot.eg.make_base_card(), [cv], policy_id="participants",
                             participant_plan=plan, **options)


def test_p1b_full_manifest_and_deterministic_outputs():
    spec = prespec.load(grid.SPEC)
    report = grid.run(spec)
    assert report["failed_cases"] == 0
    assert len(report["cases"]) == 20
    assert report["baseline_differences"] > 0
    assert all(len(rows) == 2 for rows in report["cases"].values())
    assert report["cases"]["opposite_extractions"]["forward"]["candidate"]["main"]["reasons"] == ["extraction_conflict"]
    assert report["cases"]["independent_opposite"]["forward"]["candidate"]["main"]["reasons"] == ["selected"] * 2


def test_prior_identity_grid_with_explicit_memberships():
    plan = prespec.load(pilot.SPEC)["identity_pilot"]
    factors = plan["factors"]
    checks = []
    for sign, n, change in product(factors["finding"], factors["n_per_trial"], factors["transformation"]):
        first, records = pilot.pair(sign, n, change)
        side = "evidence" if sign == "support" else "counterevidence"
        assignments = {}
        for r in records:
            group = (r["reports_trial"] or r["cohort_or_trial_id"]).lower()
            assignments[r["record_id"]] = dict(source_ref="pilot", blocks=[group], observation=group, pool="walk")

        def measure(recs):
            result = rules_v5.evaluate(pilot.eg.make_base_card(), [ClaimVerification(id="c1", **{side: recs})],
                                       policy_id="participants", participant_plan=assignments)
            return dict(F=result.links["c1"][3], A=result.links["c1"][4], gate=result.gate,
                        chain_state=result.chain_state, coverage=result.coverage, scope=result.scope)

        checks.append(pilot.violations(sign, n, change, measure([first]), measure(records),
                                       plan["oracle"]["weight_rounding_tolerance"]))
    assert len(checks) == 24 and not any(checks)


def test_missing_membership_cannot_refute_or_block(data):
    records, plan = data
    cv = grid.verification(["large_unknown", "possible_blocker"], records)
    # Isolate the gate predicate: neither unresolved side can decide a gate.
    from hyparena.scoring import participants, study_identity
    (cv,), _, _ = study_identity.prepare([cv], {})
    reduction = participants.Reduction(plan)
    pos = reduction.reduce(cv.model_copy(update={"counterevidence": []}))
    neg = reduction.reduce(cv.model_copy(update={"evidence": []}))
    claim = pilot.eg.make_base_card().claims[0]
    assert not rules_v3.strong_refutation(neg, claim, "v3.1", 0.5)
    assert rules_v3._independent(pos.evidence) == 0
    known = grid.verification(["large"], records)
    known.evidence = pos.evidence
    assert rules_v3.strong_refutation(known, claim, "v3.1", 0.5)
    assert run(data, "large_unknown").gate == "pass"


def test_unknown_n_or_comparison_never_pools(data):
    records, plan = data
    records["b"]["n_total"] = None
    assert run(data, "a", "b").gate == "pass"
    records["b"]["n_total"] = 80
    plan[records["b"]["record_id"]]["pool"] = ""
    assert run(data, "a", "b").gate == "pass"


def test_ambiguous_block_choices_and_no_input_mutation(data):
    snapshot = deepcopy(data)
    main = run(data, "a", "bridge", "b")
    assert main.available_choices == [("c1", "oa"), ("c1", "ob")]
    assert main.participant_trace[0]["bridged_disjoint"]
    for choice in main.available_choices:
        alt = run(data, "a", "bridge", "b", choice=choice)
        assert alt.participant_trace[0]["target"] == choice[1]
    assert data == snapshot
    with pytest.raises(ValueError):
        run(data, "a", "bridge", "b", choice=("c1", "og"))
    with pytest.raises(ValueError):
        run(data, "a", "bridge", "b", choice=("c1", "oa"), separate_unknown=True)


def test_unknown_does_not_mean_different_ncts_are_independent(data):
    records, _ = data
    cv = grid.verification(["a", "b"], records)
    result = rules_v5.evaluate(pilot.eg.make_base_card(), [cv], policy_id="participants")
    assert result.gate == "pass" and result.coverage == 0
    assert result.participant_trace[0]["reason"] == "ambiguous_estimate"
    with pytest.raises(ValueError):
        rules_v5.evaluate(pilot.eg.make_base_card(), [cv], participant_plan={})


def test_same_document_can_supply_distinct_disjoint_partitions(data):
    records, plan = data
    first, second = records["a"], records["b"]
    old = second["record_id"]
    second["record_id"] = first["record_id"]
    second["fields"]["result_ref"] = "stratum2"
    plan[first["record_id"] + "#stratum2"] = plan.pop(old)
    assert run(data, "a", "b").gate == "filtered"


def test_numerical_disagreement_and_non_voting_target(data):
    records, plan = data
    records["copy"]["effect_d"] = 0.10
    assert run(data, "a", "copy").participant_trace[0]["reason"] == "extraction_conflict"
    cv = ClaimVerification(id="c1", no_stance=[dict(records["a"], relation_to_claim="insufficient")],
                           counterevidence=[records["shared"]])
    result = rules_v5.evaluate(pilot.eg.make_base_card(), [cv], policy_id="participants", participant_plan=plan)
    assert result.coverage == 0
    assert result.participant_trace[0]["reason"] == "target_without_vote"


def test_background_conflict_never_enters_d6(data):
    records, plan = data
    card = pilot.eg.make_base_card()
    bg = card.claims[0].model_copy(update=dict(id="c0", part="premise", role="premise", link=None,
                                               chain_role="background", chain_roles=["background"],
                                               primary=False, required_for_balance=False))
    card.claims.insert(0, bg)
    cv = ClaimVerification(id="c0", evidence=[dict(records["a"], relation_to_claim="direct_support")],
                           counterevidence=[records["copy"]])
    result = rules_v5.evaluate(card, [cv, ClaimVerification(id="c1")], policy_id="participants", participant_plan=plan)
    assert result.gate == "pass" and not result.routed_contradicting_alt_pmids
    assert result.participant_trace[0]["reason"] == "extraction_conflict"


def test_manifest_validation(data):
    records, plan = data
    plan[records["a"]["record_id"]]["blocks"] = ["?"]
    with pytest.raises(ValueError):
        run(data, "a")


def test_scenario_replays_do_not_override_fixed_dependencies(data):
    records, plan = data
    cv = grid.verification(["a", "tied"], records)
    orig = cv.model_dump()
    results = rules_v5.participant_scenarios(pilot.eg.make_base_card(), [cv], participant_plan=plan)
    assert [r.choice for r in results] == [None, None, ("c1", "oa"), ("c1", "ot")]
    assert results[0].coverage == results[1].coverage == 0
    assert results[2].chain_state < 0 < results[3].chain_state
    assert results[1].separate_unknown and not results[0].separate_unknown
    assert cv.model_dump() == orig


def test_background_and_outcome_in_one_article_with_distinct_results(data):
    records, plan = data
    card = pilot.eg.make_base_card()
    bg = card.claims[0].model_copy(update=dict(id="c0", part="premise", role="premise", link=None,
                                               chain_role="background", chain_roles=["background"],
                                               primary=False, required_for_balance=False))
    card.claims.insert(0, bg)
    prior = dict(records["a"], relation_to_claim="direct_support", fields={"result_ref": "previous"})
    pos = dict(records["plus"], record_id=prior["record_id"], fields={"result_ref": "current"})
    plan = {prior["record_id"] + "#previous": plan[prior["record_id"]],
            prior["record_id"] + "#current": plan[records["plus"]["record_id"]]}
    cvs = [ClaimVerification(id="c0", evidence=[prior]), ClaimVerification(id="c1", evidence=[pos])]
    out = rules_v5.evaluate(card, cvs, policy_id="participants", participant_plan=plan)
    assert out.routed_contradicting_alt_pmids["background_null"]
    assert out.links["c1"][3] > 0 and out.links["c1"][4] > 0


def test_summary_substitution_retains_external_primary(data):
    records, plan = data
    cv = grid.verification(["a", "review", "b"], records)
    main, separate, summary = rules_v5.participant_scenarios(pilot.eg.make_base_card(), [cv], participant_plan=plan)
    assert main.reviews_deduplicated == separate.reviews_deduplicated == 1
    assert summary.reviews_deduplicated == 0
    assert {e["target"] for e in summary.participant_trace if e["reason"] == "selected"} == {"ob", "or"}
    assert summary.gate == "pass" and main.gate == "filtered"


def test_repeated_alternative_reports_keep_distinct_partitions(data):
    from hyparena.alternatives.alternatives_v3 import _merge_unique_records
    from hyparena.scoring import participants, study_identity

    records, plan = data
    a, b = records["a"], records["b"]
    plan[a["record_id"] + "#B"] = plan.pop(b["record_id"])
    b.update(record_id=a["record_id"], fields={"result_ref": "B"})
    cv = grid.verification(["a", "b"], records)
    _, alts, _ = study_identity.prepare([], {"c1": cv})
    selected = participants.Reduction(plan).reduce(alts["c1"]).counterevidence
    assert len(_merge_unique_records(selected * 2)) == 2
    assert len(_merge_unique_records(cv.counterevidence)) == 1


@pytest.mark.parametrize("changes", [
    dict(relation_to_claim="irrelevant"), dict(outcome_match="other"),
    dict(qualifiers_match={"intervention_match": "different"}),
])
def test_unrelated_no_stance_is_not_an_uninformative_target(data, changes):
    records, plan = data
    other = dict(records["a"], relation_to_claim="insufficient") | changes
    cv = ClaimVerification(id="c1", no_stance=[other], counterevidence=[records["shared"]])
    result = rules_v5.evaluate(pilot.eg.make_base_card(), [cv], policy_id="participants", participant_plan=plan)
    assert result.links["c1"][4] > 0 and result.coverage == 1


@pytest.mark.parametrize("different_n", [False, True])
def test_d6_generated_side_is_not_an_independent_reading(data, different_n):
    records, plan = data
    card = pilot.eg.make_base_card()
    bg = card.claims[0].model_copy(update=dict(id="c0", part="premise", role="premise", link=None,
                                               chain_role="background", chain_roles=["background"],
                                               primary=False, required_for_balance=False))
    card.claims.insert(0, bg)
    prior = dict(records["a"], relation_to_claim="direct_support")
    target = dict(records["copy"], relation_to_claim="direct_support")
    if different_n:
        target["n_total"] += 1
    cvs = [ClaimVerification(id="c0", evidence=[prior]), ClaimVerification(id="c1", evidence=[target])]
    result = rules_v5.evaluate(card, cvs, policy_id="participants", participant_plan=plan)
    assert result.routed_contradicting_alt_pmids["background_null"]
    decisions = [e["reason"] for e in result.participant_trace if e["claim_id"] == "c1"]
    if different_n:
        assert decisions == ["extraction_conflict"] and result.coverage == 0
    else:
        assert decisions == ["one_observation", "selected"] and result.links["c1"][3] > 0
        assert result.links["c1"][4] == 0
