"""Legacy CT.gov page parsing on synthetic pages (no real records)."""
import gzip

from scripts.data.ctgov_record_meta import arms_from_table, decode_body, is_spa_shell, meta_from_legacy

NEW_LAYOUT = """<html><body>
<table><tr><th>Condition or disease</th><th>Intervention/treatment</th><th>Phase</th></tr></table>
<div>Primary Outcome Measures :</div><div>Score X [ Time Frame: 12 weeks ]</div>
<table><tr><th><span>Arm</span> <i></i></th><th>Intervention/treatment <i></i></th></tr>
<tr><td>Experimental: Group A<br/>Takes compound Q</td><td>Drug: Compound Q<br/>10 mg daily</td></tr>
<tr><td>Placebo Comparator: Group B</td><td>Drug: Placebo &amp; vehicle</td></tr></table>
</body></html>"""

OLD_LAYOUT = """<html><body><table><tr><th></th><th></th><th>Arms</th><th>Assigned Interventions</th></tr>
<tr><td>Active Comparator: Arm 1</td><td>Behavioral: Program</td></tr>
<tr><td>No Intervention: Arm 2</td><td></td></tr></table></body></html>"""


def test_arms_table_both_layouts():
    a = arms_from_table(NEW_LAYOUT)
    assert [x["label"] for x in a] == ["Group A", "Group B"]
    assert a[0]["type"] == "EXPERIMENTAL" and a[0]["description"] == "Takes compound Q"
    assert a[1]["interventions"] == ["Drug: Placebo & vehicle"]
    b = arms_from_table(OLD_LAYOUT)
    assert [(x["label"], x["type"]) for x in b] == [("Arm 1", "ACTIVE_COMPARATOR"), ("Arm 2", "NO_INTERVENTION")]
    assert meta_from_legacy(NEW_LAYOUT)["arms"][0]["label"] == "Group A"


def test_gzip_body_and_spa_shell():
    assert decode_body(gzip.compress(NEW_LAYOUT.encode())) == NEW_LAYOUT
    assert is_spa_shell('<html><app-root ng-version="17"></app-root></html>')
    assert not is_spa_shell(NEW_LAYOUT)


# ---------- outcome sections of legacy pages (2026-12-17) ----------

CLASSIC_NO_TIME_FRAME = """<html><body><table>
<tr><th>Primary Outcome Measures:</th></tr><tr><td><ul><li>Hemoglobin change [ Designated as safety issue: No ]</li></ul></td></tr>
<tr><th>Secondary Outcome Measures:</th></tr><tr><td><ul><li>Fatigue score [ Time Frame: 8 weeks ]</li></ul></td></tr>
<tr><th>Enrollment:</th><td>120</td></tr></table></body></html>"""

TABULAR_VIEW = """<html><body><table>
<tr><th>Current Primary Outcome Measures ICMJE</th><td><div>(submitted: May 1, 2009)</div>
<ul><li>Score A [ Time Frame: 12 weeks ]</li></ul></td></tr>
<tr><th>Original Primary Outcome Measures ICMJE</th><td><div>(submitted: March 2, 2007)</div><ul><li>Score A0</li></ul></td></tr>
<tr><th>Change History</th><td>Complete list of historical versions of study NCT00000000 on ClinicalTrials.gov Archive Site</td></tr>
<tr><th>Current Secondary Outcome Measures ICMJE</th><td><div>(submitted: May 1, 2009)</div><ul><li>Score B [ Time Frame: 24 weeks ]</li></ul></td></tr>
<tr><th>Original Secondary Outcome Measures ICMJE</th><td>Same as current</td></tr>
<tr><th>Brief Title ICMJE</th><td>A study</td></tr></table></body></html>"""

DAGGER_HEADINGS = """<html><body><dl>
<dt>Primary Outcome Measure †</dt><dd>Change in walking distance [ Time Frame: 6 months ]</dd>
<dt>Secondary Outcome Measure †</dt><dd>Quality of life [ Time Frame: 6 months ]</dd>
<dt>Study Design</dt><dd>Randomized</dd></dl></body></html>"""

WRAPPED_NO_TIME_FRAME = """<html><body><table>
<tr><th>Primary Outcome Measures:</th></tr><tr><td>1) Overall survival<br/>2) Disease-free survival in patients<br/>
treated per protocol<br/>Not Provided</td></tr>
<tr><th>Eligibility</th></tr></table></body></html>"""


def test_outcome_without_time_frame_is_kept_with_missing_time_frame():
    m = meta_from_legacy(CLASSIC_NO_TIME_FRAME)
    assert m["primary_outcomes"] == [{"measure": "Hemoglobin change", "timeFrame": None, "time_frame_missing": True}]
    assert m["secondary_outcomes"] == [{"measure": "Fatigue score", "timeFrame": "8 weeks"}]
    assert m["outcome_parse"] == "sections"


def test_tabular_view_sections_do_not_run_into_each_other():
    m = meta_from_legacy(TABULAR_VIEW)
    prim = m["primary_outcomes"]
    assert prim[0] == {"measure": "Score A", "timeFrame": "12 weeks"}
    assert prim[1] == {"measure": "Score A0", "timeFrame": None, "time_frame_missing": True, "original": True}
    assert len(prim) == 2
    assert [o["measure"] for o in m["secondary_outcomes"]] == ["Score B"]
    assert not any("History" in o["measure"] or "Secondary" in o["measure"] or "submitted" in o["measure"]
                   for o in prim + m["secondary_outcomes"])


def test_dagger_headings_end_the_primary_section():
    m = meta_from_legacy(DAGGER_HEADINGS)
    assert [o["measure"] for o in m["primary_outcomes"]] == ["Change in walking distance"]
    assert [o["measure"] for o in m["secondary_outcomes"]] == ["Quality of life"]


def test_numbered_and_wrapped_lines_without_time_frame():
    m = meta_from_legacy(WRAPPED_NO_TIME_FRAME)
    assert [o["measure"] for o in m["primary_outcomes"]] == ["Overall survival",
                                                             "Disease-free survival in patients treated per protocol"]
    assert all(o["time_frame_missing"] and o["timeFrame"] is None for o in m["primary_outcomes"])


def test_not_provided_is_not_an_outcome():
    m = meta_from_legacy(CLASSIC_NO_TIME_FRAME.replace("Hemoglobin change [ Designated as safety issue: No ]", "Not Provided"))
    assert m["primary_outcomes"] == []


def test_plan_gate_legacy_parser_is_the_same():
    from scripts.data.ctgov_plan_gate import legacy_primary_outcomes
    assert legacy_primary_outcomes(TABULAR_VIEW) == meta_from_legacy(TABULAR_VIEW)["primary_outcomes"]
    assert legacy_primary_outcomes(CLASSIC_NO_TIME_FRAME)[0]["time_frame_missing"] is True


def test_an_outcome_named_like_a_label_does_not_end_the_section():
    page = """<html><body><div>Primary Outcome Measures :</div><ul><li>Enrollment rate [ Time Frame: 6 months ]</li>
<li>Retention [ Time Frame: 6 months ]</li></ul><div>Enrollment:</div><div>40</div></body></html>"""
    assert [o["measure"] for o in meta_from_legacy(page)["primary_outcomes"]] == ["Enrollment rate", "Retention"]


def test_heading_colon_on_the_next_line_is_not_part_of_the_measure():
    page = """<html><body><div>Primary Outcome Measures</div><div>: Overall survival [ Time Frame: 5 years ]</div>
<div>Other Outcome Measures</div><div>: Pain score [ Time Frame: 3 days ]</div><div>Eligibility Criteria</div></body></html>"""
    m = meta_from_legacy(page)
    assert m["primary_outcomes"] == [{"measure": "Overall survival", "timeFrame": "5 years"}]
    assert m["secondary_outcomes"] == []      # other outcomes are neither primary nor secondary


DESCRIBED_ITEMS = """<html><body><div class="body3">Primary Outcome Measures:
<ul><li>Score A [&nbsp;Time&nbsp;Frame:&nbsp;7 hours&nbsp;] [&nbsp;Designated&nbsp;as&nbsp;safety&nbsp;issue:&nbsp;No&nbsp;]<div class="indent2">Measured as the area of panel X</div><br/>
<li>Score B [&nbsp;Time&nbsp;Frame:&nbsp;7 hours&nbsp;] [&nbsp;Designated&nbsp;as&nbsp;safety&nbsp;issue:&nbsp;No&nbsp;]<div class="indent2">Change over the fasting value</div><br/>
<li>1. 4-week continuous rate [&nbsp;Time&nbsp;Frame:&nbsp;Weeks 9-12&nbsp;]</li>
<li>2) 6 minute walk distance [&nbsp;Time&nbsp;Frame:&nbsp;Week 12&nbsp;]</li></ul></div>
<div class="body3">Secondary Outcome Measures:
<ul><li>Score C [&nbsp;Time&nbsp;Frame:&nbsp;7 hours&nbsp;]</li></ul></div>
</body></html>"""


def test_description_stays_with_its_own_item():
    prim = meta_from_legacy(DESCRIBED_ITEMS)["primary_outcomes"]
    assert [o["measure"] for o in prim] == ["Score A", "Score B", "4-week continuous rate", "6 minute walk distance"]
    assert prim[0]["description"] == "Measured as the area of panel X"
    assert prim[1]["description"] == "Change over the fasting value"
    assert "description" not in prim[2]


def test_list_numbering_is_removed_but_a_leading_number_of_the_measure_is_kept():
    from scripts.data.ctgov_record_meta import _strip_numbering
    assert _strip_numbering("1. Overall survival") == "Overall survival"
    assert _strip_numbering("(2) Pain") == "Pain"
    assert _strip_numbering("b) Pain") == "Pain"
    assert _strip_numbering("• Pain") == "Pain"
    for keep in ("4-week abstinence", "6 minute walk", "1.5 mg dose response", "25(OH)D level", "12-lead ECG",
                 "a.m. cortisol", "-2 log change"):
        assert _strip_numbering(keep) == keep


WRAPPED_TIME_FRAME = """<html><body>Primary Outcome Measures:
<ul><li>Disease-free survival [&nbsp;Time&nbsp;Frame:&nbsp;from randomization to relapse or the date of
second primary cancer&nbsp;] [&nbsp;Designated&nbsp;as&nbsp;safety&nbsp;issue:&nbsp;No&nbsp;]</li>
<li>Score B [&nbsp;Time&nbsp;Frame:&nbsp;12 weeks&nbsp;] Description of B</li></ul>
Secondary Outcome Measures:
<ul><li>Survival [&nbsp;Time&nbsp;Frame:&nbsp;5 years&nbsp;]</li></ul>
</body></html>"""


def test_a_time_frame_that_wraps_over_lines_is_kept():
    prim = meta_from_legacy(WRAPPED_TIME_FRAME)["primary_outcomes"]
    assert [o["measure"] for o in prim] == ["Disease-free survival", "Score B"]
    assert prim[0]["timeFrame"] == "from randomization to relapse or the date of second primary cancer"
    assert prim[1]["description"] == "Description of B"


TABULAR_ELIGIBILITY = """<html><body><table>
<tr><th>Estimated Primary Completion Date</th><td>July 2010</td></tr>
<tr><th>Eligibility Criteria&nbsp;<sup>ICMJE</sup></th><td>Inclusion Criteria:<ul><li>Adult Q</li></ul>
Exclusion Criteria:<ul><li>Condition Z</li></ul></td></tr>
<tr><th>Sex/Gender&nbsp;<sup>ICMJE</sup></th><td>All</td></tr>
<tr><th>Ages&nbsp;<sup>ICMJE</sup></th><td>18 Years and older</td></tr>
</table></body></html>"""

ARMS_2008 = """<html><body><table>
<tr><td class="header3"><a>Arms</a></td><td class="header3"><a>Assigned Interventions</a></td></tr>
<tr><td class="body3">1: Experimental</td><td class="body3">Drug: agent Q <div>agent Q 10 mg</div></td></tr>
<tr><td class="body3">2: Active Comparator</td><td class="body3">Drug: agent Z <div>agent Z 10 mg</div></td></tr>
</table></body></html>"""


def test_tabular_view_eligibility_criteria_are_read_up_to_the_next_heading():
    crit = meta_from_legacy(TABULAR_ELIGIBILITY)["eligibility"]["criteria"]
    assert crit.startswith("Inclusion Criteria:") and "Condition Z" in crit
    assert "Sex/Gender" not in crit and "18 Years" not in crit


def test_2008_arms_table_with_td_headers():
    arms = arms_from_table(ARMS_2008)
    assert [(a["label"], a["type"]) for a in arms] == [("1", "EXPERIMENTAL"), ("2", "ACTIVE_COMPARATOR")]
    assert arms[0]["interventions"] == ["Drug: agent Q"]


CLASSIC_WITH_TOC = """<html><body><ul><li>Study Details</li><li>Eligibility Criteria</li><li>Contacts and Locations</li></ul>
<div>Ages Eligible for Study:</div><div>18 Years and older</div><div>Criteria</div>
<div>Inclusion Criteria:<ul><li>Adult Q</li></ul></div>
<div>Contacts and Locations</div></body></html>"""


def test_a_table_of_contents_entry_is_not_the_criteria_section():
    crit = meta_from_legacy(CLASSIC_WITH_TOC)["eligibility"]["criteria"]
    assert crit.startswith("Inclusion Criteria:") and "Contacts" not in crit


def test_heading_marker_on_its_own_line_and_not_provided_give_no_criteria():
    page = """<html><body><table><tr><th>Eligibility Criteria<br/><sup>ICMJE</sup></th><td>Not Provided</td></tr>
<tr><th>Sex/Gender<br/><sup>ICMJE</sup></th><td>All</td></tr></table></body></html>"""
    assert meta_from_legacy(page)["eligibility"]["criteria"] is None
