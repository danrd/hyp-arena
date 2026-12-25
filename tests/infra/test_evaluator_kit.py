"""The kit for an outside evaluation is complete: the documents it names exist, also those moved to the archive."""
import json
import subprocess
import sys
import zipfile

from scripts.docs.build_evaluator_kit import build_kit

# No network and no waiting between retries: the example must be calculated from the files of the kit alone.
OFFLINE = """
import runpy, socket, sys, time
def refuse(*a, **k):
    raise OSError("no network in this test")
socket.getaddrinfo = socket.create_connection = refuse
time.sleep = lambda s: None
sys.path.insert(0, ".")
sys.argv = ["calculate.py", "example_cases.json", "--as-of", "2026-12-01"]
runpy.run_path("calculate.py", run_name="__main__")
"""


def test_the_kit_holds_every_document_its_readme_names(tmp_path):
    info = build_kit(tmp_path / "kit.zip", "2026-12-01")
    with zipfile.ZipFile(tmp_path / "kit.zip") as z:
        names = set(z.namelist())
        assert json.loads(z.read("example_cases.json"))
    assert info["n_files"] == len(names)
    assert {"README.md", "manual.md", "calculate.py", "make_report.py", "judge-instructions-v4.1.md", "dossier-instructions-draft.md",
            *(f"changelog-v4.{i}.md" for i in range(5))} <= names


def test_the_kit_calculates_its_own_example_away_from_the_repository(tmp_path):
    build_kit(tmp_path / "kit.zip", "2026-12-01")
    with zipfile.ZipFile(tmp_path / "kit.zip") as z:
        z.extractall(tmp_path / "kit")
    r = subprocess.run([sys.executable, "-c", OFFLINE], cwd=tmp_path / "kit", capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    assert json.loads(r.stdout)
