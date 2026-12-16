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
