"""The client of the knowledge service against a small synthetic service: pins, failures, and a shadow pass that moves no score."""
import copy
import json
import sys

import pytest

from hyparena import pipeline
from hyparena.search import knowledge

SERVICE = '''
import json, sys
a = sys.argv
get = lambda k, d=None: a[a.index(k) + 1] if k in a else d
mode, as_of, release = a[1], get("--as-of"), get("--release", "R1")
if release != "R1":
    print(json.dumps({"error": "this machine holds R1"}), flush=True); sys.exit(2)
print(json.dumps({"ready": "R1", "as_of": as_of, "tools": ["x"], **({"forecast": get("--forecast")} if mode == "scoped" else {})}), flush=True)
for line in sys.stdin:
    q = json.loads(line)
    t, ans = q["tool"], {}
    if t == "search_literature": ans = {"status": "not_loaded" if mode == "empty" else "searched", "articles": [{"pmid": "11"}, {"pmid": None, "doi": "d"}, {"pmid": "12"}][:q["limit"]]}
    if t == "search_claim": ans = {"records": {"evidence": [{"linked_pmid": "11"}, {"linked_pmid": "13"}], "counterevidence": []}}
    if t == "pair_summary": ans = {"pairs": [{"papers": 2}]}
    if t == "search_registries": ans = {"trials": [{"trial": "NCT00000001"}]}
    if mode == "dies": sys.exit(1)
    print(json.dumps({"error": "refused"} if mode == "refuses" else {"release": "R2" if mode == "drifts" else "R1", "as_of": as_of, "answer": ans}), flush=True)
'''


@pytest.fixture
def service(tmp_path):
    path = tmp_path / "service.py"
    path.write_text(SERVICE)
    return lambda mode="ok", **kw: knowledge.Knowledge(kw.pop("as_of", "2022-01-01"), cmd=[sys.executable, str(path), mode], **kw)


def test_pins_date_and_release(service):
    with service() as k:
        assert (k.release, k.tier0_leads("q", as_of="2022-01-01", top_k=3)) == ("R1", ["11", "12"])
        with pytest.raises(knowledge.KnowledgeError, match="pinned"):
            k.tier0_leads("q", as_of="2024-01-01")
        assert len(k.meta()["errors"]) == 1
    with pytest.raises(knowledge.KnowledgeError, match="holds R1"):
        service(release="R0")


def test_a_forecast_is_served_only_by_a_service_that_says_so(service):
    with service("scoped", forecast="F001") as k:
        assert k.meta()["forecast"] == "F001"
    with pytest.raises(knowledge.KnowledgeError, match="this forecast alone"):
        service(forecast="F001")
    with service() as k:
        assert "forecast" not in k.meta()


@pytest.mark.parametrize("mode", ["drifts", "dies", "refuses", "empty"])
def test_a_wrong_or_missing_answer_is_an_error_not_an_empty_list(service, mode):
    with service(mode) as k:
        with pytest.raises(knowledge.KnowledgeError):
            k.tier0_leads("q")
        assert k.meta()["errors"]


def test_no_command_is_an_error(monkeypatch):
    monkeypatch.delenv("KNOWLEDGE_CMD", raising=False)
    with pytest.raises(knowledge.KnowledgeError, match="KNOWLEDGE_CMD"):
        knowledge.Knowledge("2022-01-01")


def test_shadow_compares_and_changes_nothing(service):
    result = {"meta": {"as_of": "2022-01-01"}, "items": [{"id": "H1", "card": {
        "claims": [{"id": "c1", "subject": {"label": "a"}, "relation": "r", "object": {"label": "b"}, "qualifiers": {}}],
        "pico": {"intervention": [{"label": "a"}], "outcome": {"label": "b"}}},
        "verification": {"searched_pmids": ["13"], "claims": [{"id": "c1", "evidence": [], "counterevidence": [{"linked_pmid": "13"}]}]}}, {"id": "H2", "card": None}]}
    before = copy.deepcopy(result)
    with service() as k:
        value = knowledge.shadow(result, k)
    assert result == before and set(value) == {"H1"}
    c = value["H1"]["claims"][0]
    assert (c["graph_new"], c["graph_never_read"], c["opposite"]) == (["11"], ["11"], ["13"])
    assert knowledge.summary(value) == {"hypotheses": 1, "claims": 1, "claims_known_to_graph": 1, "claims_with_new_papers": 1, "new_papers": 1, "opposite": 1, "errors": 0}
    with service("refuses") as k:
        assert knowledge.summary(knowledge.shadow(result, k))["errors"] == 2      # a refusal is counted, the run goes on


def test_a_run_with_the_shadow_has_the_same_scores(service, tmp_path, empty_literature):
    texts = ["Rapamycin extends lifespan in mice through mTORC1 inhibition.", "Metformin lowers fasting glucose in adults with type 2 diabetes."]
    plain = pipeline.run(texts, fake=True, K=200)
    config = tmp_path / "c.yaml"
    config.write_text(open("configs/runs/v2.yaml").read() + "\nknowledge: {shadow: true}\n")
    assert "knowledge" not in pipeline.run(texts, config=str(config), fake=True, K=200)["meta"]     # fake runs open nothing
    with service() as k:
        value = knowledge.shadow(plain, k)
    again = pipeline.run(texts, fake=True, K=200)
    assert plain["ranking"] == again["ranking"] and len(value) == len([x for x in plain["items"] if x["card"]])


def test_hand_over_reports_and_never_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("KNOWLEDGE_AFTER", raising=False)
    assert knowledge.hand_over(tmp_path / "r.json").startswith("no")
    monkeypatch.setenv("KNOWLEDGE_AFTER", f"{sys.executable} -c \"import sys; print('got', sys.argv[1][-6:])\"")
    assert knowledge.hand_over(tmp_path / "r.json") == "got r.json"
    monkeypatch.setenv("KNOWLEDGE_AFTER", f"{sys.executable} -c \"raise SystemExit('bad file')\"")
    assert knowledge.hand_over(tmp_path / "r.json") == "no: bad file"


def test_windows_paths_keep_their_backslashes():
    assert knowledge.split(r'"C:\Program Files\py\python.exe" -m tools.kg.access pipe --db build\skeleton.db', windows=True) == [
        r"C:\Program Files\py\python.exe", "-m", "tools.kg.access", "pipe", "--db", r"build\skeleton.db"]
    assert knowledge.split("python -m x 'a b'", windows=False) == ["python", "-m", "x", "a b"]
