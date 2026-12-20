import gzip
import json

from scripts.data import ctgov_aact_versions as A

H = {"design_outcomes": ["id", "nct_id", "outcome_type", "measure", "time_frame", "population", "description"],
     "design_groups": ["id", "nct_id", "group_type", "title", "description"],
     "design_group_interventions": ["id", "nct_id", "design_group_id", "intervention_id"],
     "interventions": ["id", "nct_id", "intervention_type", "name", "description"],
     "eligibilities": ["id", "nct_id", "gender", "minimum_age", "maximum_age", "healthy_volunteers", "criteria"],
     "designs": ["id", "nct_id", "allocation", "intervention_model", "masking", "primary_purpose"]}


def write(path, rows):
    with gzip.open(path, "wt") as f:
        for t, v, *ok in rows:
            f.write(json.dumps({"t": t, "h": H[t], "v": v, "ok": ok[0] if ok else len(v) == len(H[t])}) + "\n")


def test_clean_keeps_tilde_inside_words():
    assert A.clean('"~  Inclusion:~    1. adults"') == "Inclusion:\n    1. adults"
    assert A.clean("~6 months") == "~6 months" and A.clean("Day 1 (~20 mg)") == "Day 1 (~20 mg)"
    assert A.clean('"Inclusion Criteria:~Adults~1. aged 18"') == "Inclusion Criteria:\nAdults\n1. aged 18"
    assert A.clean("") is None
    assert A.code("Non-Randomized") == "NON_RANDOMIZED" and A.code("Active Comparator") == "ACTIVE_COMPARATOR"
    assert A.label("DIETARY_SUPPLEMENT") == "Dietary Supplement"


def test_build_meta_row(tmp_path):
    p = tmp_path / "2019-03-01.jsonl.gz"
    write(p, [("design_outcomes", ["2", "NCT90000001", "secondary", "Pain score", "Week 4", "", ""]),
              ("design_outcomes", ["1", "NCT90000001", "primary", "Walking distance", "", "", "metres"]),
              ("design_outcomes", ["3", "NCT90000001", "other", "Sleep", "Week 4", "", ""]),
              ("design_groups", ["10", "NCT90000001", "Experimental", "Compound A", "daily"]),
              ("design_groups", ["11", "NCT90000001", "Placebo Comparator", "Placebo", ""]),
              ("interventions", ["20", "NCT90000001", "Drug", "Compound A", ""]),
              ("design_group_interventions", ["30", "NCT90000001", "10", "20"]),
              ("eligibilities", ["40", "NCT90000001", "All", "18 Years", "N/A", "No", "~ Inclusion:~ adults"]),
              ("designs", ["50", "NCT90000001", "Randomized", "Parallel Assignment", "Double", "Treatment"])])
    by, bad = A.rows_by_trial(p)
    m = A.build("NCT90000001", by["NCT90000001"], "2019-03-01", 777)
    assert m["timestamp"] == "20190301000000" and m["source"].endswith("/777#aact=20190301000000")
    assert m["primary_outcomes"] == [{"measure": "Walking distance", "timeFrame": None, "description": "metres",
                                      "time_frame_missing": True}]
    assert [o["measure"] for o in m["secondary_outcomes"]] == ["Pain score"]
    assert [o["measure"] for o in m["other_outcomes"]] == ["Sleep"]
    assert m["arms"][0] == {"label": "Compound A", "type": "EXPERIMENTAL", "description": "daily",
                            "interventions": ["Drug: Compound A"]}
    assert m["arms"][1]["interventions"] == [] and m["arms"][1]["description"] is None
    assert m["eligibility"]["criteria"] == "Inclusion:\n adults"
    assert m["design"]["allocation"] == "RANDOMIZED"


def test_ambiguous_outcome_row_gives_no_version(tmp_path):
    p = tmp_path / "2019-03-01.jsonl.gz"
    write(p, [("design_outcomes", ["1", "NCT90000002", "primary", "A", "B", "|", "", "x"], False),
              ("design_groups", ["10", "NCT90000002", "Other", "X", "a", "b"], False)])
    by, bad = A.rows_by_trial(p)
    m = A.build("NCT90000002", by["NCT90000002"], "2019-03-01", None)
    assert m["parse_error"] == "aact_outcome_row_ambiguous" and "primary_outcomes" not in m
    assert bad == {"design_outcomes": 1, "design_groups": 1}
