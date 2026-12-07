"""Cross-check the October 2026 exploratory ITP snapshots against the archived change table."""
import csv
from pathlib import Path

from hyparena.whole_system import snapshot

DATA = Path(__file__).resolve().parents[1] / "data" / "itp2010"


EXPLORATORY = DATA / "itp2010_exploratory_snapshot.csv"


def test_exploratory_snapshot_agrees_with_the_ab_columns_of_the_changes_list():
    """The exploratory result after changes (a) and (b) of 2026-10-23 is published apart from the frozen reference; the
    list of changes carries both, and the two files must say the same."""
    changes = {r["id"]: r for r in csv.DictReader(open(snapshot.CHANGES, encoding="utf8"))}
    ex = {r["id"]: r for r in snapshot.read(EXPLORATORY)}
    assert set(ex) == set(changes) and len(ex) == 70
    for i, c in changes.items():
        assert ex[i]["main_status"] == c["main_status_ab"], i
        assert ex[i]["place"] == (c["place_ab"] if c["place_ab"] != "—" else ""), i
        assert ex[i]["p_topk"] == c["p_topk_ab"] and ex[i]["expected"] == c["expected_ab"], i
    assert any(c["changed_by_ab"].startswith("novelty") for c in changes.values())
    assert not any("robustness" in c["changed_by_ab"] for c in changes.values())      # (a) changed no value on this sample


EXPLORATORY2 = DATA / "itp2010_exploratory2_snapshot.csv"


def test_exploratory2_snapshot_agrees_with_the_abp_columns_of_the_changes_list():
    """After the three changes of 2026-10-23 and 2026-10-25 (novelty, robustness, path_to_human): its own snapshot, the
    `*_abp` columns of the list, and the frozen reference left as it was."""
    changes = {r["id"]: r for r in csv.DictReader(open(snapshot.CHANGES, encoding="utf8"))}
    ex = {r["id"]: r for r in snapshot.read(EXPLORATORY2)}
    assert set(ex) == set(changes) and len(ex) == 70
    for i, c in changes.items():
        assert ex[i]["main_status"] == c["main_status_abp"], i
        assert ex[i]["place"] == (c["place_abp"] if c["place_abp"] != "—" else ""), i
        assert ex[i]["p_topk"] == c["p_topk_abp"] and ex[i]["expected"] == c["expected_abp"], i
    assert sum("path_to_human" in c["changed_by_abp"] for c in changes.values()) > 0
    assert all(c["main_status_after"] == c["main_status_abp"] for c in changes.values())      # statuses unchanged by the three changes
