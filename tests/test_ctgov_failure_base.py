from scripts.data.ctgov_failure_base import attrition, dated_similarity, failure_mode, precision_class, stop_class


def test_stop_class_order():
    assert stop_class("COMPLETED", "funding") is None
    assert stop_class("TERMINATED", "Futility at interim analysis; sponsor decision") == "efficacy_or_futility"
    assert stop_class("TERMINATED", "Slow accrual") == "recruitment"
    assert stop_class("TERMINATED", "Sponsor business decision") == "funding_or_sponsor"
    assert stop_class("TERMINATED", "") == "not_stated"
    assert stop_class("TERMINATED", "Nationwide drug shortage; enrolled subjects completed") == "drug_supply"


def test_attrition():
    flow = {"periods": [{"milestones": [
        {"type": "STARTED", "achievements": [{"groupId": "A", "numSubjects": "50"}, {"groupId": "B", "numSubjects": "50"}]},
        {"type": "NOT COMPLETED", "achievements": [{"groupId": "A", "numSubjects": "15"}, {"groupId": "B", "numSubjects": "10"}]}]}]}
    assert attrition(flow) == 0.25
    assert attrition(None) is None


def test_precision_class_matches_method():
    assert precision_class(400, 2, False)[0] == "high"      # 200 per arm: d80 0.28
    assert precision_class(60, 2, False)[0] == "coarse"     # 30 per arm: d80 0.72
    assert precision_class(None, 2, False) == (None, None)


def test_failure_mode_precedence():
    assert failure_mode("effect", "recruitment", 0.5, None, "coarse")[0] == "effect"
    assert failure_mode("insufficient", "efficacy_or_futility", None, None, "high")[0] == "futility_stop"
    assert failure_mode("informative_null", None, None, None, "high")[0] == "premise_refuted"
    assert failure_mode("insufficient", "recruitment", None, None, "high")[0] == "execution_failure"
    assert failure_mode("insufficient", None, 0.6, None, "high")[0] == "execution_failure"
    assert failure_mode("insufficient", None, 1.0, 0.05, "coarse")[0] == "design_failure"
    assert failure_mode("insufficient", None, 1.0, 0.05, "high")[0] == "insufficient_unexplained"
    assert failure_mode("no_basis", None, None, None, None)[0] == "unlabelled"


def test_dated_similarity_uses_only_earlier_results():
    rows = [
        {"nct_id": "A", "label": "insufficient", "mode": "design_failure", "first_post": "2005-01", "results_post": "2008-01", "k": ["x"]},
        {"nct_id": "B", "label": "insufficient", "mode": "design_failure", "first_post": "2006-01", "results_post": "2009-01", "k": ["x"]},
        {"nct_id": "C", "label": "insufficient", "mode": "design_failure", "first_post": "2010-01", "results_post": "2012-01", "k": ["x"]},
        {"nct_id": "D", "label": "effect", "mode": "effect", "first_post": "2007-01", "results_post": "2011-01", "k": ["x"]},
    ]
    r = dated_similarity(rows, "k")
    # only C has two earlier results (A, B; D posted 2011 > C first post? no: 2011-01 < 2010-01 is false)
    assert r["trials_with_prior"] == 1
    assert r["prior_mostly_insufficient"] == {"trials": 1, "insufficient": 1, "share_insufficient": 1.0}
