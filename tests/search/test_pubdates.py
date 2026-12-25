"""The date cut: a paper of November must not enter a run of March because its record says only "2016"."""
import pytest

from hyparena.tools import pubdates, pubmed


@pytest.mark.parametrize("text, day", [
    ("2016 Nov 14", "2016-11-14"), ("2016/11/15 06:00", "2016-11-15"), ("2016", "2016-12-31"), ("2016 Feb", "2016-02-29"), ("2016 Nov-Dec", "2016-12-31"),
    ("2016 Winter", "2016-12-31"), ("2016 Dec-Jan", "2017-01-31"), ("2016 Nov 14-20", "2016-11-20"), ("", None), ("in press", None)])
def test_an_incomplete_date_is_the_last_day_it_can_mean(text, day):
    assert pubdates._pubmed_date(text) == day


def test_the_day_padded_by_ncbi_is_not_believed(monkeypatch, tmp_path):
    rec = {"epubdate": "", "pubdate": "2016", "sortpubdate": "2016/01/01 00:00", "history": [{"pubstatus": "entrez", "date": "2016/11/14 06:00"}]}
    monkeypatch.setattr(pubdates, "DATES_CACHE", tmp_path / "d.json")
    monkeypatch.setattr(pubmed, "_get", lambda *a: type("R", (), {"json": lambda self: {"result": {"7": rec}}})())
    assert pubdates.pubdates(["7"]) == {"7": "2016-11-14"} == pubdates.pubdates(["7"])
