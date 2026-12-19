"""Public unit tests with invented values and no registry client calls."""
from datetime import date
import hashlib
import json

import pytest

from hyparena.normalization.contrasts import ordered_pair, registry_means

PATH = "/resultsSection/outcomeMeasuresModule/outcomeMeasures/1/analyses/0"
REV = "2026-03-01"


def document():
    dates = dict(studyFirstPostDateStruct=dict(date="2026-01-01"),
                 resultsFirstPostDateStruct=dict(date="2026-02-01"),
                 lastUpdatePostDateStruct=dict(date=REV))
    measure = dict(type="PRIMARY", timeFrame="W4", unitOfMeasure="kg", paramType="MEAN",
                   groups=[dict(id="r"), dict(id="i")],
                   analyses=[dict(groupIds=["r", "i"], paramValue="-4.0", pValue="0.45")],
                   classes=[dict(categories=[dict(measurements=[
                       dict(groupId="r", value="1"), dict(groupId="i", value="5")])])])
    return dict(protocolSection=dict(identificationModule=dict(nctId="NCT00000012"), statusModule=dates),
                resultsSection=dict(outcomeMeasuresModule=dict(outcomeMeasures=[dict(type="SECONDARY"), measure])))


def run(study, **options):
    raw = json.dumps(study) if isinstance(study, dict) else study
    params = dict(nct="NCT00000012", revision=REV, cutoff=date.fromisoformat(REV), path=PATH,
                  expected_sha256=hashlib.sha256(raw.encode()).hexdigest(), index="i", time_frame="W4", unit="kg")
    return registry_means(raw, **{**params, **options})


@pytest.mark.parametrize("ids,index,error", [
    (["a", "a"], "a", "duplicate_group"),
    (["a", "b"], "c", "index_not_in_pair"),
    (["a", "b"], "", "missing_index"),
    (["a", "b", "c"], "a", "pair_required"),
    (["a", None], "a", "pair_required"),
    (["a", " b"], "a", "pair_required"),
    ("ab", "a", "pair_required"),
])
def test_pair_is_explicit(ids, index, error):
    assert ordered_pair(ids, index) == (error, None)


def test_source_pointers_use_original_indexes_and_explicit_roles():
    data = document()
    linked = run(data)
    assert linked["order"] == "higher" and run(data, index="r")["order"] == "lower"
    assert [r["group_id"] for r in linked["measurements"]] == ["i", "r"]
    for row in linked["measurements"]:
        node = data
        for key in row["path"].split("/")[1:]:
            node = node[int(key)] if isinstance(node, list) else node[key]
        assert node == row["raw"]
    assert run(data, path=PATH.replace("/1/", "/0/"))["status"] == "wrong_outcome_type"
    assert "pValue" not in linked and "direction" not in linked


@pytest.mark.parametrize("options", [
    {"path": PATH + "/pValue"}, {"path": PATH.replace("/1/", "/01/")},
    {"path": PATH.replace("/1/", "/2/")}, {"expected_sha256": None},
    {"cutoff": date(2026, 2, 28)}, {"revision": "2026-02-01"}, {"unit": None},
    {"nct": "NCT0000001２"}, {"time_frame": None},
])
def test_unverified_reference_does_not_yield_order(options):
    result = run(document(), **options)
    assert result["status"] != "linked" and "order" not in result


def test_bad_structure_and_duplicate_fields():
    assert run('{"id":1,"id":2}')["status"] == "invalid_record"
    doc = document()
    measure = doc["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"][1]
    measure["classes"].append(measure["classes"][0])
    assert run(doc)["status"] == "ambiguous_cell"
    measure["analyses"] = [None]
    assert run(doc)["status"] == "invalid_record"


def test_typed_registry_preserves_raw_labels_and_statistic_gate():
    doc = document()
    outcome = doc["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"][1]
    outcome.update(timeFrame="Неделя 4", unitOfMeasure="μg / l")
    opts = dict(time_frame="Week 4", unit="ug/L")
    assert run(doc, **opts)["status"] == "wrong_time"
    opts["normalize_headers"] = True
    result = run(doc, **opts)
    assert result["order"] == "higher" and result["scoring_eligible"] is False
    assert [row["observed"] for row in result["headers"]] == ["Неделя 4", "μg / l"]
    outcome["paramType"] = "MEDIAN"
    assert run(doc, **opts)["status"] == "unsupported_statistic"
    outcome["unitOfMeasure"] = "mg/L"
    assert run(doc, **opts)["status"] == "wrong_unit"
    assert run(doc, **opts, expected_sha256="bad")["status"] == "unverified"
