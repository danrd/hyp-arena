import datetime as dt

from scripts.data.ctgov_failure_nores import classify, prior_stop_check, stop_evidence


def study(status, why=None, pc="2020-01", last="2021-03", first="2018-01"):
    return {"protocolSection": {"identificationModule": {"nctId": "NCT1"},
                                "statusModule": {"overallStatus": status, "whyStopped": why,
                                                 "primaryCompletionDateStruct": {"date": pc, "type": "ACTUAL"},
                                                 "lastUpdatePostDateStruct": {"date": last},
                                                 "studyFirstPostDateStruct": {"date": first}},
                                "designModule": {"enrollmentInfo": {"count": 40, "type": "ACTUAL"}}},
            "derivedSection": {"interventionBrowseModule": {"meshes": [{"term": "X"}]},
                               "conditionBrowseModule": {"meshes": [{"term": "Y"}]}}}


def test_stop_evidence_separates_confirmed_from_unknown():
    assert stop_evidence("COMPLETED", None) == ("not_stopped", None)
    assert stop_evidence("TERMINATED", "Slow accrual") == ("confirmed", "recruitment")
    assert stop_evidence("TERMINATED", "") == ("unknown", None)
    assert stop_evidence("TERMINATED", "PI decision") == ("stated_unclassified", None)


def test_no_results_is_never_an_outcome():
    r = classify(study("COMPLETED"), dt.date(2026, 12, 17))
    assert r["outcome"] == "not_posted" and r["status_group"] == "completed_no_results"
    assert r["results_overdue_12m"] is True and r["stop_known_by"] is None
    r = classify(study("TERMINATED", "Futility"), dt.date(2026, 12, 17))
    assert r["outcome"] == "not_posted" and r["stop_class"] == "efficacy_or_futility"
    assert r["stop_known_by"] == "2021-03"


def test_prior_stop_check_uses_only_earlier_public_status():
    first = [{"nct_id": "F", "first_post": "2022-01", "intervention_mesh": ["X"], "condition_mesh": ["Y"], "stop_class": "recruitment"}]
    second = [classify(study("TERMINATED", "Slow accrual", last="2021-03"), dt.date(2026, 12, 17)) | {"nct_id": "A"},
              classify(study("TERMINATED", "Low enrollment", last="2021-06"), dt.date(2026, 12, 17)) | {"nct_id": "B"},
              classify(study("TERMINATED", "Slow accrual", last="2023-01"), dt.date(2026, 12, 17)) | {"nct_id": "C"}]
    r = prior_stop_check(first, second)
    assert r["prior_often_stopped_confirmed"] == {"trials": 1, "stopped": 1, "share_stopped": 1.0}
