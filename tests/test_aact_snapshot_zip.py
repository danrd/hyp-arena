import io
import zipfile

from scripts.data import aact_snapshot_zip as Z


def test_central_directory_and_stream(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("x/design_outcomes.txt", "id|nct_id|measure\n1|NCT90000001|Walk\n2|NCT90000002|Pain\n")
        z.writestr("x/studies.txt", "nct_id|title\nNCT90000001|A\n")
    data = buf.getvalue()
    monkeypatch.setattr(Z, "byte_range", lambda url, a, b: data[a:b + 1])

    class R:
        headers = {"Content-Range": f"bytes 0-0/{len(data)}"}
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(Z.urllib.request, "urlopen", lambda req, timeout=0: R())
    cd = Z.central_directory("https://example.invalid/s.zip")
    assert set(cd) == {"design_outcomes.txt", "studies.txt"}
    head, rows = Z.table_rows("https://example.invalid/s.zip", cd, "design_outcomes", {"NCT90000002"})
    assert head == ["id", "nct_id", "measure"] and list(rows) == [["2", "NCT90000002", "Pain"]]
