"""Read-only view of engine records. Invented identifiers, no effects, no scores."""
from pathlib import Path

import pytest

from hyparena.card.models import ClaimVerification, EvidenceRecord
from hyparena.normalization.group_topology import Statement
from hyparena.scoring import participants, study_identity
from hyparena.scoring.record_topology import view
from scripts.validation import group_topology_grid as grid


def record(number, trial="", **kw):
    return EvidenceRecord(source="PubMed", record_id=f"PMID:{97000000 + number}", cohort_or_trial_id=trial,
                          quote=f"Invented row {number}.", **kw)


def states(v):
    ref = {p.path: p.reference for p in v.places}
    name = {u.key: frozenset(ref[p] for p in u.parents) for u in v.topology.index.units}
    return {frozenset((name[r.a], name[r.b])): r.state for r in v.topology.relations}


def test_one_record_for_two_claims_is_one_unit_with_two_places():
    used = record(1, relation_to_claim="direct_support", qualifiers_match={"species": "yes"}, outcome_match="same")
    other = used.model_copy(update=dict(relation_to_claim="related", qualifiers_match={"species": "no"}, outcome_match="other"))
    v = view([ClaimVerification(id="c0", evidence=[used]), ClaimVerification(id="c1", no_stance=[other])],
             {"alt": ClaimVerification(id="alt", counterevidence=[used])})
    (unit,) = v.topology.index.units
    assert [(p.path, p.claim_id, p.side) for p in v.places] == [
        ("alternatives[alt].counterevidence[0]", "alt", "counterevidence"),
        ("claims[0].evidence[0]", "c0", "evidence"), ("claims[1].no_stance[0]", "c1", "no_stance")]
    assert unit.parents == tuple(p.path for p in v.places)
    _, _, trace = study_identity.prepare([ClaimVerification(id="c0", evidence=[used])], {})
    assert trace[0]["path"] == v.places[1].path
    # Any difference of the reading itself keeps the rows apart.
    changed = used.model_copy(update=dict(quote="Another invented row."))
    assert len(view([ClaimVerification(id="c0", evidence=[used, changed])]).topology.index.units) == 2


def test_d6_copy_stays_with_its_origin():
    origin = record(1, "NCT00000001", relation_to_claim="direct_support")
    routed = origin.model_copy(update=dict(relation_to_claim="related", flags=["routed_from_background_null"]))
    routed._routed_from_background = True
    v = view([ClaimVerification(id="c0", evidence=[origin]), ClaimVerification(id="c1", counterevidence=[routed])])
    assert len(v.topology.index.units) == 1


def test_two_registrations_are_linked_here_and_quarantined_in_p1a():
    cv = ClaimVerification(id="c1", evidence=[record(1, "NCT00000001", reports_trial="NCT00000002")])
    (unit,) = view([cv]).topology.index.units
    assert unit.study_ids == ("NCT00000001", "NCT00000002")
    main, _, trace = study_identity.prepare([cv], {})
    assert not main[0].evidence and trace[0]["reason"] == "id_conflict"


@pytest.mark.parametrize("name", ["K1", "K5", "K11"])
def test_p1b_plan_gives_the_frozen_relations(name):
    case = grid.manifest(grid.load())["revision_1/" + name]
    data = {n: (f"PMID:{97000000 + d[0]}", d) for n, d in case["data"].items()}
    records = [record(d[0], f"NCT{d[2][0]:08d}") for _, d in data.values()]
    plan = {ref: dict(source_ref=f"table {n}", observation=d[1], blocks=d[3]) for n, (ref, d) in data.items()}
    v = view([ClaimVerification(id="c1", evidence=records)], participant_plan=plan)
    want = {frozenset(frozenset([data[n][0]]) for n in pair.split("/")): state for pair, (state, _) in case["pairs"].items()}
    assert states(v) == want and not v.unmatched


def test_two_results_of_one_paper_are_separate_and_unknown():
    rows = [record(1, "NCT00000001", fields={"result_ref": i}) for i in (1, 2)]
    v = view([ClaimVerification(id="c1", evidence=rows)])
    (relation,) = v.topology.relations
    assert relation.state == "unknown"
    assert [r.kind for r in relation.reasons] == ["membership_missing", "same_publication", "shared_study"]


def test_statements_and_unmatched_references():
    rows = [record(1), record(2)]
    a, b = (r.record_id for r in rows)
    cv = ClaimVerification(id="c1", evidence=rows)
    plan = {"PMID:99999999": dict(source_ref="table", observation="o9")}
    v = view([cv], participant_plan=plan, statements=[Statement(a, b, "disjoint", "text"), Statement(a, "PMID:88888888", "overlap", "text")])
    assert [r.state for r in v.topology.relations] == ["disjoint"]
    assert v.unmatched == ("PMID:88888888", "PMID:99999999")
    with pytest.raises(ValueError):
        view([cv], statements=[Statement(a, a, "disjoint", "text")])


def test_view_changes_nothing_and_no_policy_uses_it():
    rows = [record(1, "NCT00000001"), record(1, "NCT00000001"), record(2)]
    cv = ClaimVerification(id="c1", evidence=rows)
    plan = {rows[0].record_id: dict(source_ref="table", observation="o1", blocks=["A"])}
    before, private = cv.model_dump(), [dict(r.__pydantic_private__) for r in cv.evidence]
    assert view([cv], participant_plan=plan) == view([cv], participant_plan=plan)
    assert cv.model_dump() == before and [r.__pydantic_private__ for r in cv.evidence] == private
    assert plan == {rows[0].record_id: dict(source_ref="table", observation="o1", blocks=["A"])}
    users = [p.name for p in Path(participants.__file__).parents[1].rglob("*.py")
             if "record_topology" in p.read_text(encoding="utf-8") or "group_topology" in p.read_text(encoding="utf-8")]
    # combined and v62_candidate are experimental, which no policy imports either (test_combined.py, test_v62_candidate.py).
    assert sorted(users) == ["combined.py", "record_topology.py", "v62_candidate.py"]
