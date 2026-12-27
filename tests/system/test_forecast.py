"""The forecast contour on synthetic cards: no model, no network, no real trial."""
import json
import sys

import numpy as np
import pytest

from hyparena.llm.client import Reply
from hyparena.search import knowledge
from hyparena.system import forecast as F, forecast_reword as W, leakage

SERVICE = '''
import json, sys
a = sys.argv
get = lambda k, d=None: a[a.index(k) + 1] if k in a else d
mode, as_of, release = a[1], get("--as-of"), get("--release", "R1")
code = get("--forecast")
if mode == "one" and code != "F003":
    print(json.dumps({"error": "no such forecast"}), flush=True); sys.exit(2)
print(json.dumps({"ready": release, "as_of": as_of, "tools": [], **({} if mode == "old" else {"forecast": code})}), flush=True)
for line in sys.stdin:
    q = json.loads(line)
    row = {"key": "k1", "title": "Other study NCT01234567", "intervention": q.get("intervention"), "against": "placebo", "outcome": "pain", "shows": "decrease",
           "comparison": "between_groups", "admission": "accepted", "evidence": True, "voice": "full_text", "open_fields": None, "quote": "see https://x.org", "pmid": "11", "date": {"future": "2026", "same_day": as_of}.get(mode, "2019")}
    row.update({"flagged": {"admission": "flagged", "evidence": False}, "held": {"admission": "held", "evidence": False}, "claims": {"admission": "flagged"}, "unmarked": {"evidence": None}}.get(mode, {}))
    near = [{"pmid": p, "title": "Near article " + p, "date": "2018"} for p in ("11", "12")]
    ans = {"rows": [] if mode == "empty" else [row]} if q["tool"] == "search_rows" else {"status": "searched" if mode == "both" else "not_loaded", "articles": near if mode == "both" else []}
    print(json.dumps({"error": "refused"} if mode == "refuses" else {"release": release, "as_of": as_of, "answer": ans}), flush=True)
'''


def case(i, late=True, **more):
    card = dict(code=f"F{i:03d}", population=dict(conditions=["back pain"]), interventions=[dict(name=f"compound {i}")], comparison=dict(tested=f"compound {i}", comparator="placebo"),
                target_outcome=dict(measure="pain"))
    return dict(dict(code=f"F{i:03d}", card=card, card_version="v0.1", basis=dict(kind="snapshot", date="2024-10-01" if late else "2020-01-01"),
                     first_result="2025-06" if late else "2021-03-04", identity=dict(title=f"The NAME{i} study", sponsor=f"Sponsor{i}", registry_id=f"NCT{i:08d}")), **more)


def sheet(n=4):
    """n late and n early pairs: codes 2i (benefit) and 2i+1."""
    cases = [case(i, late=i < 2 * n) for i in range(4 * n)]
    return cases, [dict(code=f"F{i:03d}", label=1 - i % 2, pair=f"P{i // 2}", part="late" if i < 2 * n else "early") for i in range(4 * n)]


FOUR = ("base", "graph", "tier0", "graph_tier0")


@pytest.fixture
def connect(tmp_path):
    path = tmp_path / "service.py"
    path.write_text(SERVICE)
    return lambda mode="ok": lambda code, day, release: knowledge.Knowledge(day, release, cmd=[sys.executable, str(path), mode], forecast=code)


# ---- what may be asked

@pytest.mark.parametrize("change, why", [
    (dict(basis=dict(kind="current record", date=None)), "undated_card"), (dict(basis=dict(kind="s", date="2025-06-01")), "card_not_before_first_result"),
    (dict(basis=dict(kind="s", date="2025")), "undated_card"), (dict(first_result=None), "no_date_of_first_result"), (dict(first_result="2024"), "card_not_before_first_result"),
    (dict(label=1), "foreign_field"), (dict(pair="P1"), "foreign_field"), (dict(card=dict(additional_facts=["see NCT 01234567"])), "identifier_in_card"),
    (dict(card=dict(additional_facts=["www.trial.org"])), "identifier_in_card"), ({}, None)])
def test_a_card_must_precede_the_first_result_and_name_nothing(change, why):
    assert F.refusal(case(1, **change)) == why


def test_the_prompt_holds_the_same_card_and_only_what_the_variant_adds():
    c = case(3, masked=case(3)["card"], reworded=case(3)["card"])
    base = F.prompt(c, "card")
    for hidden in ("F003", "NAME3", "Sponsor3", "NCT0", "2024", "2025", "late", "early", "v0.1"):
        assert hidden not in base
    has = lambda v: tuple(w in F.prompt(c, v) for w in ("NAME3", "Sponsor3", "NCT00000003"))      # noqa: E731
    assert {v: has(v) for v in F.VARIANTS} == dict(card=(0, 0, 0), with_title=(1, 0, 0), with_all=(1, 1, 1), all_but_title=(0, 1, 1), all_but_sponsor=(1, 0, 1), all_but_id=(1, 1, 0), masked=(0, 0, 0),
                                                 with_id=(0, 0, 1), with_sponsor=(0, 1, 0), only_identity=(1, 0, 1), layout=(0, 0, 0), reworded=(0, 0, 0))


def full(i=3, **design):
    c = case(i)
    c["card"].update(arms=[dict(label="a"), dict(label="b")], design=dict(dict(model="parallel", planned_enrollment=100), **design))
    return c


def some(kind, i=0):
    return {k: v[i] for k, v in F.LEVELS[kind].items()}


def test_the_summary_is_the_only_difference_and_the_two_are_equally_long():
    base = F.prompt(full(), "card")
    neutral, method = (F.prompt(full(), "card", arm=a, levels=some(a)) for a in ("neutral", "method"))
    head, tail = base.split("\n\nGive a probability")
    block = {a: x[len(head):-len(tail)].split("<<<SUMMARY\n")[1].split("\nSUMMARY>>>")[0] for a, x in dict(neutral=neutral, method=method).items()}
    assert all(x.startswith(head) and x.endswith(tail) and x.replace(block[a], "#") == neutral.replace(block["neutral"], "#") for a, x in dict(neutral=neutral, method=method).items())
    assert [len(x.split("\n")) for x in block.values()] == [8, 8]
    for i in (0, -1):
        n, m = (len(F.summary(full()["card"], k, some(k, i))) for k in ("neutral", "method"))
        assert abs(n - m) < .07 * m
    assert not any(w in neutral for w in ("bias", "80% power")) and F.prompt(full(), "card", arm="method_tier0", levels=some("method")) == method      # nothing found: the same words
    assert "reason" not in base.lower() and base.rstrip().endswith('{"probability": 0.00}')
    with pytest.raises(F.Refused, match="no fields"):
        F.prompt(full(), "card", arm="method")


def test_the_factors_are_those_of_the_method_word_for_word():
    ours, theirs = ((F.PROMPTS_DIR / f).read_text() for f in ("plan_fields/v1.j2", "protocol_review/v1.j2"))
    factors = [x for x in theirs.splitlines() if x[:2] in [f"{i}." for i in range(1, 8)]]
    assert len(factors) == 7 and all(x.replace("primary outcome", "target outcome") in ours for x in factors)
    for kind in F.LEVELS:
        text = F.prompt(full(), "card", arm=f"fields_{kind}")
        assert all(f"{i}. {k}:" in text and all(f'"{x}"' in text for x in v) for i, (k, v) in enumerate(F.LEVELS[kind].items(), 1)) and list(F.SAY[kind]) == list(F.LEVELS[kind])
        assert not any(k in text for other in F.LEVELS if other != kind for k in F.LEVELS[other])
    a, b = (len(F.prompt(full(), "card", arm=f"fields_{k}")) for k in F.LEVELS)
    assert abs(a - b) < .05 * a


def test_fields_are_filled_in_first_and_a_card_without_them_is_not_asked(tmp_path):
    cases, key = sheet(3)

    class Vague(F.StandIn):
        """Never gives the seven levels of the method for one card."""
        def call(self, **kw):
            reply = super().call(**kw)
            if kw["role"] == "fields_method" and '"compound 1"' in kw["prompt"]:
                reply.text = '{"endpoint_snr": "high"}'
            return reply
    for n in range(F.ATTEMPTS):
        done = F.run(cases, tmp_path / "f", arms=tuple(F.FILL), client=Vague())
        assert (done["ok"], done["error"]) == (23, 1)
        if n < F.ATTEMPTS - 1:
            with pytest.raises(F.Refused, match="not complete: 1 of 24"):                                           # a later answer would make another run
                F.filled(cases, [tmp_path / "f"])
    got = F.filled(cases, [tmp_path / "f"])
    assert len(got["rows"]) == 23 and "no listed level" in F.read_rows(tmp_path / "f/forecasts.jsonl")[-1]["why"]
    kw = dict(arms=("base", "neutral", "method"), fields=got, repeats=2)
    done = F.run(cases, tmp_path / "r", **kw)
    assert (done["ok"], done["skipped"], done["why"]) == (70, 2, {"no_fields": 2})
    rows = F.read_rows(tmp_path / "r/forecasts.jsonl")
    assert json.loads((tmp_path / "r/manifest.json").read_text())["fields"] == {k: got["sha256"][k] for k in ("method", "neutral")}
    assert len({r["prompt_sha256"] for r in rows if r["status"] == "ok"}) == 35                                     # one summary serves all repeats
    assert all(set(r) & {"probability", "reason", "factors", "fields"} == {"probability"} for r in rows if r["status"] == "ok")
    v = F.score(cases, key, [*rows, *F.read_rows(tmp_path / "f/forecasts.jsonl")], repeats=2, cutoff="2024-09-30")
    assert set(v["late"]["runs"]) == {"base/card", "neutral/card", "method/card"} and "method/card minus neutral/card" in v["late"]["differences"]
    other = dict(got, rows={**got["rows"], ("F000", "method"): some("method", -1)}, sha256=dict(got["sha256"], method="0" * 64))
    with pytest.raises(F.Refused, match="other fields"):
        F.run(cases, tmp_path / "r", **dict(kw, fields=other))
    for bad, why in ((dict(arms=("method",)), "need the folder"), (dict(arms=("fields_method",), repeats=2), "once"), (dict(arms=("method",), fields=got, variants=("with_title",)), "card alone"),
                     (dict(arms=("method",), fields=got, model=dict(model="other")), "another model")):
        with pytest.raises(F.Refused, match=why):
            F.run(cases, tmp_path / "x", **bad)


@pytest.mark.parametrize("n, arms, model", [(100, 2, "parallel"), (45, 3, "parallel"), (24, 2, "crossover"), (400, 2, "parallel"), (20, 2, "parallel")])
def test_the_precision_is_that_of_the_method(n, arms, model):
    from types import SimpleNamespace as S
    from hyparena.scoring import v3_extra
    e = S(n_planned=n, arms=["x"] * arms, registry=dict(model=model), span="", system="human", primary_outcome="", primary_outcomes=[], precision_basis="", precision_status=None, experimental_unit="", design="rct",
          n_independent=None, n_per_arm=None)
    unit = n if model == "crossover" else n // arms
    v3_extra_parse = v3_extra._parse_independent_n
    try:
        v3_extra._parse_independent_n = lambda *_: (unit, "test")
        v = v3_extra._precision_for_pairing(S(decisive_experiment=e, pico=S(outcome=S(metric=""))), "", model == "crossover")
    finally:
        v3_extra._parse_independent_n = v3_extra_parse
    p = F.precision(full(planned_enrollment=n, model=model)["card"] | dict(arms=[{}] * arms))
    assert p["smallest"] == pytest.approx(v["d_min_80power"], abs=.006)
    assert p["grade"] == dict(underpowered_for_typical="low").get(v["precision_class"], v["precision_class"])


def test_a_plan_without_a_number_of_participants_says_so():
    assert F.precision(full(planned_enrollment="not stated")["card"]) is None and "not computable" in F.summary(full(planned_enrollment="not stated")["card"], "method", some("method"))


def test_another_layout_holds_the_same_strings():
    c = full()["card"]
    def flat(v):
        return [y for x in v.values() for y in flat(x)] if isinstance(v, dict) else [y for x in v for y in flat(x)] if isinstance(v, list) else [str(v)]
    text = F.layout(c)
    assert all(x in text for x in flat(c)) and "{" not in text and text.index("target outcome") < text.index("population")


def test_a_probe_is_a_request_of_its_own_and_never_a_forecast(tmp_path):
    cases, key = sheet(2)
    F.run(cases, tmp_path / "r", arms=("recognise", "recall"), variants=("card", "only_identity"))
    rows = F.read_rows(tmp_path / "r/forecasts.jsonl")
    assert len(rows) == 32 and not any("probability" in r for r in rows)
    assert "remember" not in F.prompt(cases[0], "card") and "recognis" not in F.prompt(cases[0], "card") and "compound" not in F.prompt(cases[0], "only_identity", arm="recall")
    assert not F.score(cases, key, rows, repeats=1, cutoff="2024-09-30")["late"]["runs"]


# ---- the graph

def test_the_graph_is_asked_as_of_the_card_and_shows_no_date_or_number(connect):
    c = case(3)
    (g,) = F.context([c, case(4, basis=dict(kind="x", date=None))], connect(), "R1")                       # a card that may not be asked is not looked up either
    assert (g["status"], g["as_of"], g["release"]) == ("ok", "2024-10-01", "R1")
    text = F.prompt(c, "card", F.merged([g]))
    assert "compound 3 vs placebo" in text and not any(x in text for x in ("NCT0", "x.org", "2019", "PMID", "2024"))
    assert F.prompt(c, "card") in text.replace(text[text.index("\n\nOther studies"):text.index("\n\nGive a probability")], "")   # the rest of the prompt is the same


def test_every_card_has_a_service_of_its_own_and_one_refusal_does_not_stop_the_others(connect):
    asked, real = [], connect("one")
    rows = F.context([case(2), case(3)], lambda *a: asked.append(a) or real(*a), "R1", F.PARTS)
    assert asked == [("F002", "2024-10-01", "R1"), ("F003", "2024-10-01", "R1")]                         # the same day, yet two services
    assert {(r["code"], r["part"]): r["status"] for r in rows} == {("F002", "rows"): "error", ("F002", "literature"): "error", ("F003", "rows"): "ok", ("F003", "literature"): "error"}
    (old,) = F.context([case(3)], connect("old"), "R1")                                                   # a service that does not know the code
    assert old["status"] == "error" and "this forecast alone" in old["error"]


def test_what_appeared_on_the_day_of_the_card_is_not_earlier(connect):
    (g,) = F.context([case(3)], connect("same_day"), "R1")
    assert g["status"] == "error" and not g["items"]


def test_only_the_tested_intervention_is_asked_about():
    c = case(3)
    c["card"]["interventions"] += [dict(name=n) for n in ("Placebo oral tablet", "Usual care", "0.9 % saline", "COMPOUND 3", "Blorix")]
    k = type("K", (), {"call": lambda self, tool, **a: dict(answer=dict(rows=[]))})()
    assert [x["args"]["intervention"].lower() for x in F.ask_part(c, k, "rows")["calls"]] == ["compound 3", "blorix"]


@pytest.mark.parametrize("name, asked", [
    ("Study Group", []), ("Intervention", []), ("Treatment 1", []), ("Group K", []), ("Active Participants", []), ("Blorix Group", ["Blorix"]), ("Drug: Blorix", ["Blorix"]),
    ("Arm II (Blorix + Lumane)", ["Blorix + Lumane", "Blorix", "Lumane"]), ("Brief coaching and treatment as usual", ["Brief coaching"]), ("QX 80 mg + placebo", ["QX 80 mg"]),
    ("Placebo for QX", []), ("TEV-1 or placebo", ["TEV-1"]), ("DB Period: Blorix", ["Blorix"]), ("Vitamin B12", ["Vitamin B12"]), ("Art therapy", ["Art therapy"]),
    ("Group therapy", ["Group therapy"]), ("Vitamin D plus calcium", ["Vitamin D + calcium", "Vitamin D", "calcium"]), ("Standard of care", []), ("QX-12+Blorix", ["QX-12 + Blorix", "QX-12", "Blorix"]), ("Vitamin B6+", ["Vitamin B6+"]), ("Blorix 12", ["Blorix 12"])])
def test_the_label_of_an_arm_is_not_asked_for_but_what_it_gives_is(name, asked):
    assert F.cleaned(name) == asked


def test_what_the_comparator_gets_too_is_background():
    card = dict(comparison=dict(tested="Blorix 12 + calcium", comparator="Lumane + calcium"), interventions=[dict(name=n) for n in ("Blorix 12", "Lumane", "Calcium")])
    assert F.tested_names(card) == ["Blorix 12 + calcium", "Blorix 12"]


def test_the_arms_of_the_card_say_what_is_tested():
    card = dict(comparison=dict(tested="Study Group", comparator="Control Group"), interventions=[dict(name=n) for n in ("Saline spray", "Blorix", "Rescue mix", "Older drug X")],
                arms=[dict(label="Study Group", interventions=["Blorix", "Rescue mix"]), dict(label="Control Group", interventions=["Older drug X", "Rescue mix"])])
    assert F.tested_names(card) == ["Blorix"]                              # the drug of the other arm and what both arms get are not the question
    dose = dict(comparison=dict(tested="High", comparator="Low"), interventions=[dict(name="Blorix")], arms=[dict(label=x, interventions=["Blorix"]) for x in ("High", "Low")])
    assert F.tested_names(dose) == ["High"]


def test_every_part_fails_alone_and_a_failure_is_never_an_empty_answer(connect, tmp_path):
    for mode, bad in (("future", {"rows", "literature"}), ("refuses", {"rows", "literature"}), ("ok", {"literature"})):
        rows = F.context([case(3)], connect(mode), "R1", F.PARTS)
        assert {r["part"] for r in rows if r["status"] == "error"} == bad and not any(r["items"] for r in rows if r["part"] in bad)
        done = F.run([case(3)], tmp_path / mode, arms=FOUR, graph=rows, release="R1")
        assert done["ok"] == 4 - (3 if "rows" in bad else 2) and sum(done["why"].values()) == done["skipped"] == 4 - done["ok"]


def test_each_arm_gets_its_own_parts_and_nothing_of_the_others(connect, tmp_path):
    c = case(3)
    g = F.context([c], connect("both"), "R1", F.PARTS)
    seen = {}

    class Keep(F.StandIn):
        def call(self, **kw):
            seen[kw["prompt"]] = 1
            return super().call(**kw)
    F.run([c], tmp_path / "r", arms=FOUR, graph=g, release="R1", client=Keep())
    has = sorted(("compound 3 vs placebo" in p, "Near article 11" in p, "Near article 12" in p) for p in seen)
    assert has == [(False, False, False), (False, True, True), (True, False, False), (True, False, True)]      # article 11 is read: its title is not given twice
    rows = {r["arm"]: r for r in F.read_rows(tmp_path / "r/forecasts.jsonl")}
    assert {a: r["items"] for a, r in rows.items()} == dict(base=0, graph=1, tier0=2, graph_tier0=2) and len({r["prompt_sha256"] for r in rows.values()}) == 4
    assert rows["graph"]["context"]["rows"] == rows["graph_tier0"]["context"]["rows"] and rows["tier0"]["context"]["literature"] == rows["graph_tier0"]["context"]["literature"]
    assert "context" not in rows["base"]


def test_an_arm_does_not_depend_on_the_others_or_on_a_context_it_does_not_use(connect, tmp_path):
    """No key is shared: an arm asked alone has the prompts it has beside the others, and an unused part changes nothing."""
    cases = sheet(1)[0]
    g = F.context(cases, connect("both"), "R1", F.PARTS)
    F.run(cases, tmp_path / "f", arms=tuple(F.FILL))
    kw = dict(graph=g, release="R1", fields=F.filled(cases, [tmp_path / "f"]))
    bare = tuple(a for a in F.ARMS if a not in F.FIELDS and a not in F.FILL)
    for n, arms, variants in (("bare", bare, ("card", "with_title")), ("shown", tuple(F.FIELDS), ("card",))):
        F.run(cases, tmp_path / n, arms=arms, variants=variants, **kw)
        whole = F.latest(F.read_rows(tmp_path / n / "forecasts.jsonl"))
        for arm in arms:
            F.run(cases, tmp_path / arm, arms=(arm,), variants=variants, **kw)
            alone, m = F.latest(F.read_rows(tmp_path / arm / "forecasts.jsonl")), json.loads((tmp_path / arm / "manifest.json").read_text())
            assert len(alone) == 4 * len(variants) and all(whole[k]["prompt_sha256"] == r["prompt_sha256"] for k, r in alone.items())
            assert set((m["context"] or {}).get("sha256") or {}) == set(F.ARMS[arm]) and set(m["fields"] or {}) == ({F.FIELDS[arm]} if arm in F.FIELDS else set())


def test_nothing_found_is_the_prompt_of_the_base_word_for_word(connect, tmp_path):
    F.run([case(3)], tmp_path / "r", arms=("base", "graph"), graph=F.context([case(3)], connect("empty"), "R1"), release="R1")
    a, b = F.read_rows(tmp_path / "r/forecasts.jsonl")
    assert a["prompt_sha256"] == b["prompt_sha256"] and b["items"] == 0 and a["probability"] == b["probability"]


@pytest.mark.parametrize("mode", ["flagged", "held", "claims", "unmarked"])
def test_a_row_that_is_not_accepted_never_becomes_a_finding(connect, tmp_path, mode):
    row, = F.context([case(3)], connect(mode), "R1")
    assert row["status"] == "error" and "not evidence" in row["error"] and row["items"] == []
    F.run([case(3)], tmp_path / "r", arms=("base", "graph"), graph=[row], release="R1")
    assert {r["arm"]: r["status"] for r in F.read_rows(tmp_path / "r/forecasts.jsonl")} == dict(base="ok", graph="skipped")
    good, = F.context([case(3)], connect(), "R1")
    assert good["items"][0]["admission"] == "accepted" and good["items"][0]["voice"] == "full_text" and "accepted" not in F.context_text(good["items"])
    with pytest.raises(F.Refused, match="not accepted as evidence"):              # a context of an older version, or one that was changed
        F.run([case(3)], tmp_path / "old", arms=("graph",), graph=[dict(good, items=[{k: v for k, v in good["items"][0].items() if k != "admission"}])], release="R1")


def test_a_date_proves_only_what_it_says():
    assert [F.later(d, "2024-10-01") for d in ("2024-10-01", "2024-09", "2023", "2024-10-02", "2024-10", "2024", None, "")] == [False] * 3 + [True] * 5


def test_a_context_of_another_release_date_or_card_is_refused(connect, tmp_path):
    rows = F.context([case(3)], connect(), "R1")
    with pytest.raises(F.Refused, match="release"):
        F.run([case(3)], tmp_path / "a", arms=("graph",), graph=rows, release="R2")
    for change in (dict(as_of="2026-01-01"), dict(card_sha256="0")):
        with pytest.raises(F.Refused, match="another date or card"):
            F.run([case(3)], tmp_path / str(len(change["as_of"]) if "as_of" in change else 1), arms=("graph",), graph=[{**rows[0], **change}], release="R1")


# ---- running, starting again, failing

class Flaky(F.StandIn):
    def __init__(self, bad):
        self.bad, self.calls = bad, 0

    def call(self, **kw):
        reply = super().call(**kw)
        if self.calls in self.bad:
            return self.bad[self.calls] if isinstance(self.bad, dict) else Reply(text="", family="x", model_id="", error="timeout")
        return reply


def test_the_manifest_and_every_row_say_what_was_asked(connect, tmp_path):
    cases, _ = sheet(1)
    g = F.context(cases, connect(), "R1")
    F.run(cases, tmp_path / "r", arms=("base", "graph"), graph=g, release="R1")
    m = json.loads((tmp_path / "r/manifest.json").read_text())
    assert m["context"]["release"] == "R1" and m["card_versions"] == {"v0.1": 4} and m["model"] and [len(x) for x in m["prompt"].values()] == [64]
    rows = F.read_rows(tmp_path / "r/forecasts.jsonl")
    assert len(rows) == 8 and all(r["card_version"] == "v0.1" and r["card_sha256"] and r["prompt_sha256"] and r["as_of"] and r["model_id"] for r in rows)
    assert all(((r.get("context") or {}).get("rows") or {}).get("release") == ("R1" if r["arm"] == "graph" else None) for r in rows)
    assert not any(k in r for r in rows for k in ("label", "pair", "part"))


def test_a_second_start_asks_only_what_failed_and_gives_the_same_numbers(tmp_path):
    cases, key = sheet(3)
    F.run(cases, tmp_path / "whole")
    first = F.run(cases, tmp_path / "r", client=Flaky({2, 5}))
    assert (first["ok"], first["error"]) == (10, 2)
    again = Flaky(set())
    assert F.run(cases, tmp_path / "r", client=again)["ok"] == 12 and again.calls == 2
    assert F.run(cases, tmp_path / "r", client=again)["ok"] == 12 and again.calls == 2
    value = [F.score(cases, key, F.read_rows(tmp_path / d / "forecasts.jsonl"), repeats=1, cutoff="2024-09-30") for d in ("whole", "r")]
    assert value[0] == value[1]
    assert max(r["attempt"] for r in F.read_rows(tmp_path / "r/forecasts.jsonl")) == 2


def test_other_inputs_need_a_new_folder(tmp_path):
    F.run([case(1)], tmp_path / "r")
    for kw in (dict(variants=("with_title",)), dict(repeats=2), dict(model=dict(model="other"))):
        with pytest.raises(F.Refused, match="new folder"):
            F.run([case(1)], tmp_path / "r", **kw)
    changed = case(1)
    changed["card"]["keywords"] = ["new"]
    with pytest.raises(F.Refused, match="cases_sha256"):
        F.run([changed], tmp_path / "r")


def test_a_line_cut_by_a_crash_is_asked_again_and_a_broken_middle_stops(tmp_path):
    cases, path = sheet(1)[0], tmp_path / "r/forecasts.jsonl"
    F.run(cases, tmp_path / "r")
    text = path.read_text()
    path.write_text(text[:-30])
    assert F.run(cases, tmp_path / "r")["ok"] == 4 and len(F.read_rows(path)) == 4
    path.write_text("{broken\n" + text)
    with pytest.raises(F.Refused, match="line 1"):
        F.run(cases, tmp_path / "r")


@pytest.mark.parametrize("text, model", [("no json", "stand-in"), ('{"probability": 1.2}', "stand-in"), ('{"probability": null}', "stand-in"), ('{"probability": true}', "stand-in"),
                                         ('{"probability": 0.5}', "another"), ('Sure: {"probability": 0.5}', "stand-in"), ('{"probability": 0.5}{"probability": 0.6}', "stand-in"),
                                         ('{"probability": "0.5"}', "stand-in"), ('{"probability": 0.5, "probability": 0.6}', "stand-in"), ('{"probability": 65}', "stand-in"), ('[0.5]', "stand-in")])
def test_an_unreadable_answer_or_another_model_is_an_error_and_never_a_number(tmp_path, text, model):
    done = F.run([case(1)], tmp_path / "r", client=Flaky({1: Reply(text=text, family="x", model_id=model)}))
    assert done["error"] == 1 and "probability" not in F.read_rows(tmp_path / "r/forecasts.jsonl")[0]


def test_the_parser_forgives_a_fence_and_nothing_else():
    assert F.read_answer('```json\n{"probability": 0.4, "reason": "x"}\n```') == dict(probability=.4)
    said = some("method")
    assert F.read_answer(json.dumps(said), "fields_method") == dict(fields=said)
    for bad in (dict(said, delivery="maybe"), {k: v for k, v in said.items() if k != "delivery"}, dict(said, delivery=["likely"])):
        with pytest.raises(ValueError, match="delivery"):
            F.read_answer(json.dumps(bad), "fields_method")


def test_after_three_failures_the_point_stays_missing(tmp_path):
    bad = Flaky(set(range(1, 9)))
    for _ in range(5):
        F.run([case(1)], tmp_path / "r", client=bad)
    assert bad.calls == F.ATTEMPTS and F.read_rows(tmp_path / "r/forecasts.jsonl")[-1]["attempt"] == 3


def test_requests_in_flight_together_give_the_same_file(tmp_path):
    cases = sheet(4)[0]
    for n in (1, 5):
        assert F.run(cases, tmp_path / str(n), arms=("base", "fields_method"), workers=n)["ok"] == 32
    a, b = ([{k: v for k, v in r.items() if k not in ("at", "seconds")} for r in F.read_rows(tmp_path / n / "forecasts.jsonl")] for n in ("1", "5"))
    assert a == b


def test_the_cost_cap_leaves_the_rest_for_the_next_start(tmp_path):
    class CallCapExceeded(RuntimeError):
        pass

    class Capped(F.StandIn):
        def call(self, **kw):
            if self.calls == 3:
                raise CallCapExceeded("cap")
            return super().call(**kw)
    cases = sheet(2)[0]
    done = F.run(cases, tmp_path / "r", client=Capped())
    assert (done["ok"], done["not_asked"], done["stopped"]) == (3, 5, "cap")
    assert F.run(cases, tmp_path / "r")["ok"] == 8


def test_a_missing_title_skips_the_control_and_an_undated_card_skips_all(tmp_path):
    a, b = case(1, identity=dict(title=None, sponsor="S", registry_id="NCT1")), case(2, basis=dict(kind="x", date=None))
    done = F.run([a, b], tmp_path / "r", variants=("card", "with_title"))
    assert done["ok"] == 1 and done["why"] == {"no_title": 1, "undated_card": 2}


def test_the_masked_card_is_a_variant_of_its_own(tmp_path):
    a, b, c = case(1), case(2), case(3, masked=dict(case(3)["card"], keywords=["NCT01234567"]))
    a["card"]["population"]["eligibility"] = "seen at Hill Hospital in 2016"
    a["masked"] = dict(a["card"], population=dict(eligibility="seen at [place] in [year]"))
    assert "Hill" in F.prompt(a, "card") and "Hill" not in F.prompt(a, "masked") and F.refusal(c) == "identifier_in_card"
    assert F.run([a, b], tmp_path / "r", variants=("card", "masked"))["why"] == {"no_masked_card": 1}


# ---- counting

def rows_of(values, arm="base", variant="card", repeat=0, found=()):
    return [dict(code=c, arm=arm, variant=variant, repeat=repeat, status="ok", probability=p, items=int(c in found), prompt_sha256=c + arm * (c in found)) if p is not None else dict(code=c, arm=arm, variant=variant, repeat=repeat, status="error")
            for c, p in values.items()]


def count(values, more=(), **kw):
    cases, key = sheet(4)
    return F.score(cases, key, rows_of(values) + list(more), **{**dict(repeats=1, cutoff="2024-09-30"), **kw})


def test_pairs_are_counted_by_hand_and_parts_stay_apart():
    late = dict(F000=.9, F001=.1, F002=.5, F003=.5, F004=.2, F005=.6, F006=.8, F007=None)
    v = count({**late, "F008": .3, "F009": .7})
    r = v["late"]["runs"]["base/card"]
    assert (r["asked"], r["pairs"], r["pairs_right"], r["ties"], r["points_missing"]) == (4, 3, .5, 1, dict(benefit=0, no_benefit=1))
    assert r["auroc"] == pytest.approx((3 + 1.5 + 1) / 9, abs=1e-4)              # .9 beats 3; .5 beats .1 and ties .5; .2 beats .1
    assert r["brier"] == pytest.approx((.01 + .25 + .64 + .01 + .25 + .36) / 6, abs=1e-4)
    assert (v["early"]["runs"]["base/card"]["pairs"], v["early"]["runs"]["base/card"]["pairs_right"]) == (1, 0)
    assert "not a forecast" in v["early"]["meaning"] and set(v) == {"late", "early"}


def test_arms_are_compared_on_common_pairs_only():
    v = count(dict(F000=.4, F001=.6, F002=.7, F003=.1, F004=.9, F005=.1), rows_of(dict(F000=.8, F001=.6, F002=.7, F003=.1, F004=.9, F005=None), arm="graph", found={"F000"}))["late"]
    d = v["differences"]["graph/card minus base/card"]["as_asked"]
    assert (d["pairs"], d["difference"], d["better"], d["worse"], d["same"], d["interval"]) == (2, .5, 1, 0, 1, None)
    assert {a: r["pairs"] for a, r in v["common_pairs"].items()} == dict(base=2, graph=2) and {a: r["pairs"] for a, r in v["runs"].items()} == {"base/card": 3, "graph/card": 2}


def test_a_second_answer_to_the_same_prompt_is_noise_and_not_the_effect_of_the_source():
    """Pair 0 has findings and gets worse; pairs 1 and 2 have none and only the model wavers, once each way; pair 3 has findings for one point."""
    base = dict(F000=.9, F001=.1, F002=.4, F003=.6, F004=.9, F005=.1, F006=.3, F007=.5)
    graph = dict(F000=.1, F001=.2, F002=.6, F003=.4, F004=.2, F005=.6, F006=.6, F007=.7)
    v = count(base, rows_of(graph, arm="graph", found={"F000", "F001", "F006"}))["late"]
    d = {k: (x["pairs"], x["difference"]) for k, x in v["differences"]["graph/card minus base/card"].items()}
    assert d == dict(as_asked=(4, -.25), one_answer_per_prompt=(4, 0), prompt_changed=(2, -.5), prompt_the_same=(2, 0))
    assert v["coverage"] == dict(graph=dict(pairs=4, both_points=1, one_point=1, nothing=2, points=dict(benefit=2, no_benefit=1)))


def test_a_point_with_a_lost_repeat_is_missing_and_a_later_answer_replaces_an_error():
    a = dict(F000=.9, F001=.1)
    v = count(a, rows_of(dict(F000=.7, F001=None), repeat=1), repeats=2)
    assert v["late"]["runs"]["base/card"]["pairs"] == 0
    v = count(a, rows_of(dict(F000=.7, F001=None), repeat=1) + rows_of(dict(F001=.3), repeat=1), repeats=2)
    assert v["late"]["runs"]["base/card"]["pairs"] == 1


@pytest.mark.parametrize("code, change, why", [("F000", dict(part="early"), "called early"), ("F008", dict(part="late"), "called late"), ("F000", dict(label=0), "pair P0"),
                                               ("F000", dict(label=True), "label or part"), ("F000", dict(pair="P1"), "pair P")])
def test_a_key_that_mixes_parts_or_labels_stops_the_count(code, change, why):
    cases, key = sheet(4)
    with pytest.raises(F.Refused, match=why):
        F.score(cases, [{**k, **change} if k["code"] == code else k for k in key], [], repeats=1, cutoff="2024-09-30")


def test_a_late_point_that_the_model_may_know_stops_the_count():
    cases, key = sheet(4)
    with pytest.raises(F.Refused, match="may know"):
        F.score(cases, key, [], repeats=1, cutoff="2025-08-31")


def test_a_point_whose_result_the_model_knows_takes_its_pair_out():
    v = count(dict(F000=.9, F001=.1, F002=.1, F003=.9), drop={"F002"})
    assert (v["late"]["runs"]["base/card"]["asked"], v["late"]["runs"]["base/card"]["pairs_right"]) == (1, 1)


def spreadsheet(n, late, early, more=()):
    """n + n pairs with the same probabilities in every pair of a part: (benefit, no benefit)."""
    cases, key = sheet(n)
    of = lambda k, two: two[1 - k["label"]]      # noqa: E731
    return cases, key, [r for variant, l, e in (("card", late, early), *more) for r in rows_of({k["code"]: of(k, l if k["part"] == "late" else e) for k in key}, variant=variant)]


def test_the_measures_are_those_of_the_textbook():
    rng = np.random.default_rng(3)
    one, zero = rng.random(20).round(2), rng.random(20).round(2)
    m, auc = F.measures(one, zero), np.mean([(a > b) + (a == b) / 2 for a in one for b in zero])
    assert m["auroc"] == pytest.approx(auc) and m["brier"] == pytest.approx((sum((1 - one) ** 2) + sum(zero ** 2)) / 40)
    assert m["balanced_accuracy"] == pytest.approx((np.mean((one > .5) + (one == .5) / 2) + np.mean((zero < .5) + (zero == .5) / 2)) / 2)
    c = F.calibration([.7] * 7 + [.3] * 3, [.7] * 3 + [.3] * 7)
    assert c["expected_error"] == 0 and c["slope"] == pytest.approx(1, abs=.02) and c["intercept"] == pytest.approx(0, abs=.02)
    assert F.calibration([1.0] * 5, [0.0] * 5)["slope"] > 1                       # separated points stay finite


def test_the_difference_of_two_runs_is_drawn_on_the_same_pairs():
    cases, key, rows = spreadsheet(12, (.6, .4), (.6, .4), [("with_title", (.6, .4), (.9, .1))])
    v = F.score(cases, key, rows, repeats=1, cutoff="2024-09-30")
    same, moved = (v[p]["differences"]["base/with_title minus base/card"]["as_asked"]["measures"]["brier"] for p in ("late", "early"))
    assert same == dict(difference=0, interval=[0, 0]) and moved["difference"] == pytest.approx(.01 - .16) and moved["interval"] == [moved["difference"]] * 2


def test_what_a_name_adds_in_the_late_part_is_not_memory():
    even, better = (.5, .5), (.9, .1)
    of = lambda l, e: (lambda c, k, r: F.score(c, k, r, repeats=1, cutoff="2024-09-30")["memory"]["with_title"])(*spreadsheet(12, even, even, [("with_title", l, e)]))      # noqa: E731, E741
    assert (of(even, better)["early_beyond_late"], of(better, better)["early_beyond_late"]) == (.5, 0)


def test_early_results_after_the_cutoff_are_not_used_to_judge_memory():
    cases, key, rows = spreadsheet(12, (.6, .4), (.6, .4))
    cases[24]["first_result"] = "2024-11-05"
    v = F.score(cases, key, rows, repeats=1, cutoff="2024-09-30")
    assert (v["early"]["runs"]["base/card"]["pairs"], v["early_before_cutoff"]["runs"]["base/card"]["pairs"]) == (12, 11)
    only = F.score(cases, key, rows, repeats=1, cutoff="2024-09-30", only={"P0", "P1"})
    assert (only["late"]["runs"]["base/card"]["pairs"], only["early"]["runs"]) == (2, {"base/card": F.score(cases, key, rows, repeats=1, cutoff="2024-09-30", only={"P0"})["early"]["runs"]["base/card"]})


def probe(code, arm, **said):
    return dict(code=code, arm=arm, variant="card", repeat=0, status="ok", **said)


def test_memory_is_what_the_answer_proves_and_not_what_the_model_says():
    cases, key = sheet(2)
    cases[5]["identity"]["title"] = "Effect of blorix on chronic back pain"
    none = dict(registry_id="", acronym="", title="", sponsor="")
    numbers = [dict(code="F004", estimate=-1.25, low=-2.1, high=-.4), dict(code="F005", estimate=.8, low=.6, high=1.1), dict(code="F000", estimate=3, low=1, high=5)]
    rows = [probe("F004", "recognise", recognised="yes", said=dict(none, registry_id="NCT 00000004")), probe("F005", "recognise", recognised="yes", said=dict(none, title="A study of pain")),
            probe("F000", "recognise", recognised="no", said=none),
            probe("F004", "recall", remembers="yes", direction="benefit", numbers=dict(estimate=1.3, low=.9, high=.4)), probe("F005", "recall", remembers="yes", direction="benefit", numbers=dict(estimate=.8, low=.5, high=1.3)),
            probe("F000", "recall", remembers="no", direction=None, numbers=dict(estimate=None, low=None, high=None))]
    v, known = F.probes(cases, key, rows, numbers, "2024-09-30")
    assert known == {"F004"}                                                      # F005 says yes, but the title and the interval are wrong
    r, m = v["recognise/card"]["early_before_cutoff"], v["recall/card"]["early_before_cutoff"]
    assert (r["asked"], r["says"], r["number"], r["title"]) == (2, 2, 1, 0) and (m["says"], m["numbers"], m["direction_right"]) == (2, 1, 1)
    assert v["recall/card"]["late"]["says"] == 0 and m["numbers_by_chance"] == 0


@pytest.mark.parametrize("x, truth, same", [(1.3, -1.25, True), (-1.25, 1.25, True), (1.2, -1.29, False), (.8, .8, True), (None, .8, False), (2, 2.4, True)])
def test_numbers_are_compared_at_the_decimals_of_the_rougher_one(x, truth, same):
    assert F.same_number(x, truth) is same


def test_the_noise_of_the_model_is_counted_from_its_repeats():
    _, key = sheet(1)
    v = F.spread(rows_of(dict(F000=.6, F001=.4)) + rows_of(dict(F000=.4, F001=.6), repeat=1), key)["base/card"]
    assert v == dict(points=2, mean_sd=round(.2 / 2 ** .5, 4), pairs_ordered_otherwise=1)


OLD = "Adults aged >= 18 years with chronic back pain for at least 12 weeks\nPatients who are not able to walk without help are excluded, HbA1c above 9%"
NEW = "People who have had lasting pain in the back for 12 weeks or longer and are aged >= 18 years\nExclusion: someone not able to go about without help, or whose HbA1c exceeds 9%"


@pytest.mark.parametrize("new, why", [(NEW, None), (OLD, "wording is the same"), (NEW.replace("12", "10"), "numbers"), (NEW.replace("not able", "able"), "negations"), (NEW.replace("\n", " "), "lines"),
                                      (NEW.replace(">=", ">"), "numbers"), (NEW + " and more" * 20, "length"), (NEW + " NCT01234567", "identifier")])
def test_a_reworded_text_keeps_numbers_negations_and_lines(new, why):
    got = W.faults(OLD, new)
    assert not got if why is None else any(why in x for x in got)


def test_only_free_text_is_reworded_and_only_whole_cards_are_admitted(tmp_path):
    c = case(1)
    c["card"]["population"]["eligibility"] = OLD
    assert W.texts(c["card"]) == {"population/eligibility": OLD}
    (good, none), bad = W.admit([c, case(2, card=c["card"])], {"F001": {"population/eligibility": NEW}, "F002": {}})
    assert good["reworded"]["population"]["eligibility"] == NEW and {k: v for k, v in good["reworded"].items() if k != "population"} == {k: v for k, v in c["card"].items() if k != "population"}
    assert "reworded" not in none and set(bad) == {"F002"} and F.refusal(good) is None and NEW.split("\n")[0] in F.prompt(good, "reworded")


def test_the_protocol_names_what_the_code_has_and_its_prompts_are_frozen():
    import yaml
    from pathlib import Path
    spec = yaml.safe_load((Path(F.__file__).parents[2] / "specs/system/forecast-cards-v1.yaml").read_text())
    assert all(set(r["arms"]) <= set(F.ARMS) and set(r["variants"]) <= set(F.VARIANTS) for r in spec["runs"]) and spec["parser"]["attempts"] == F.ATTEMPTS
    assert spec["frozen"]["prompts_sha256"] == {"/".join(x): F.sha((F.PROMPTS_DIR / x[0] / f"{x[1]}.j2").read_text()) for x in (F.TEMPLATE, F.FILL_TEMPLATE, *F.PROBES.values(), ("card_paraphrase", "v1"))}


def test_the_main_criterion_is_open_and_every_comparison_of_the_modes_is_printed():
    import yaml
    from pathlib import Path
    spec = yaml.safe_load((Path(F.__file__).parents[2] / "specs/system/forecast-cards-v1.yaml").read_text())
    assert spec["primary"]["chosen"] is None and {c["comparison"] for c in spec["primary"]["candidates"].values()} == {"method minus base", "method minus neutral"}
    assert all(any(a in r["arms"] and r["part"] == "all" and r["variants"] == ["card"] and r["stage"] == "1" for r in spec["runs"]) for a in ("base", "neutral", "method"))      # or one part has no comparison
    cases, key = sheet(12)
    v = F.score(cases, key, [r for i, a in enumerate(("base", "neutral", "method")) for r in rows_of({c["code"]: (j * (i + 3) % 10) / 10 for j, c in enumerate(cases)}, arm=a)], repeats=1, cutoff="2024-09-30")
    for part in spec["always_shown"]["parts"]:
        assert set(v[part]["differences"]) == {"/card minus ".join(x.split(" minus ")) + "/card" for x in spec["always_shown"]["comparisons"]}
        assert set(v[part]["runs"]) == {"base/card", "neutral/card", "method/card"} and all(d["as_asked"]["pairs"] == 12 for d in v[part]["differences"].values())


def test_the_protocol_names_the_config_of_its_model():
    import yaml
    from pathlib import Path
    from hyparena.llm.providers import active_specs, load_config
    spec = yaml.safe_load((Path(F.__file__).parents[2] / "specs/system/forecast-cards-v1.yaml").read_text())
    cfg = load_config(str(Path(F.__file__).parents[2] / spec["model"]["config"]))
    (one,) = active_specs(cfg, allow_paid=True)
    assert one.tier == "paid" and one.generation["reasoning_effort"] == spec["model"]["effort"] and one.generation["max_completion_tokens"] == spec["model"]["max_completion_tokens"]


def test_the_plan_is_counted_on_real_prompts():
    plan = dict(price={"in": 1, "out": 10}, output_tokens=dict(low=100), context_tokens=50, runs=[dict(name="a", stage="1", part="late", arms=["base", "tier0"], variants=["card", "with_title"], repeats=2)])
    cases = [case(0), case(1, late=False), case(2, identity=dict(title=None))]
    v = F.estimate(cases, plan)["total"]
    tokens = 2 * sum(F.estimate_tokens(F.prompt(c, x)) + extra for c, x in ((cases[0], "card"), (cases[0], "with_title"), (cases[2], "card")) for extra in (0, 50))
    assert (v["requests"], v["tokens_in"]) == (12, tokens) and v["usd_low"] == round((tokens + 12 * 1000) / 1e6, 1)


def test_runs_of_one_plan_are_counted_together_and_others_are_refused(tmp_path):
    cases, _ = sheet(1)
    F.run(cases[:2], tmp_path / "late")
    F.run(cases[2:], tmp_path / "early")
    F.run(cases, tmp_path / "twice")
    F.run(cases[:2], tmp_path / "more", repeats=2)
    assert len(F.together(cases, [tmp_path / "late", tmp_path / "early"])[1]) == 4
    for other, why in (("twice", "asked also"), ("more", "repeats")):
        with pytest.raises(F.Refused, match=why):
            F.together(cases, [tmp_path / "late", tmp_path / other])
    changed = [dict(c, card=dict(c["card"], keywords=["new"])) for c in cases]
    with pytest.raises(F.Refused, match="other cards"):
        F.together(changed, [tmp_path / "late"])


# ---- the commands

def test_commands_from_check_to_score(tmp_path, monkeypatch, capsys):
    (tmp_path / "service.py").write_text(SERVICE)
    monkeypatch.setenv("KNOWLEDGE_CMD", f"{sys.executable} {tmp_path / 'service.py'} ok")
    cases, key = sheet(5)
    for n, rows in (("cases", cases), ("key", key)):
        (tmp_path / n).write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "codes").write_text("F000\nF001\nF010\nF011\n")
    c = ["--cases", str(tmp_path / "cases")]
    F.main(["check", *c])
    F.main(["context", *c, "--release", "R1", "--out", str(tmp_path / "ctx")])
    F.main(["run", *c, "--context", str(tmp_path / "ctx"), "--release", "R1", "--arms", "base,graph", "--variants", "card,with_title", "--out", str(tmp_path / "r"), "--codes", str(tmp_path / "codes")])
    capsys.readouterr()
    F.main(["score", *c, "--key", str(tmp_path / "key"), "--run", str(tmp_path / "r")])
    v = json.loads(capsys.readouterr().out)
    assert {n: r["asked"] for n, r in v["late"]["runs"].items()} == {"base/card": 1, "base/with_title": 1, "graph/card": 1, "graph/with_title": 1}
    assert set(v["early"]["differences"]) == {"graph/card minus base/card", "graph/with_title minus base/with_title", "base/with_title minus base/card", "graph/with_title minus graph/card"}


def test_the_commands_of_the_three_modes_run_one_after_the_other(tmp_path, capsys):
    cases, key = sheet(5)
    for n, rows in (("cases", cases), ("key", key)):
        (tmp_path / n).write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "late").write_text("\n".join(k["code"] for k in key if k["part"] == "late"))
    run = ["run", "--cases", str(tmp_path / "cases")]
    F.main([*run, "--arms", "fields_neutral,fields_method", "--out", str(tmp_path / "f")])
    F.main([*run, "--fields", str(tmp_path / "f"), "--arms", "base,neutral,method", "--repeats", "3", "--codes", str(tmp_path / "late"), "--out", str(tmp_path / "r")])
    capsys.readouterr()
    F.main(["score", "--cases", str(tmp_path / "cases"), "--key", str(tmp_path / "key"), "--run", str(tmp_path / "r")])
    v = json.loads(capsys.readouterr().out)
    assert {n: r["pairs"] for n, r in v["late"]["runs"].items()} == {"base/card": 5, "neutral/card": 5, "method/card": 5}
    with pytest.raises(F.Refused, match="need the folder"):
        F.main([*run, "--arms", "method", "--out", str(tmp_path / "x")])


def test_a_paid_model_is_refused_without_consent_and_without_a_cap(tmp_path, monkeypatch):
    (tmp_path / "cases").write_text(json.dumps(case(1)) + "\n")
    (tmp_path / "c.yaml").write_text("models:\n  - {family: openai, provider: openai, model: gpt-6-luna, tier: paid}\n")
    args = ["run", "--cases", str(tmp_path / "cases"), "--out", str(tmp_path / "r"), "--config", str(tmp_path / "c.yaml")]
    monkeypatch.delenv("ALLOW_PAID", raising=False)
    with pytest.raises(RuntimeError, match="ALLOW_PAID"):
        F.main(args)
    monkeypatch.setenv("ALLOW_PAID", "1")
    with pytest.raises(SystemExit, match="max-usd"):
        F.main(args)
    assert not (tmp_path / "r").exists()


def test_a_failed_leakage_probe_is_not_read_as_an_unknown_result(tmp_path):
    (tmp_path / "pool").write_text(json.dumps(dict(hypotheses=[dict(id=1, claim="a"), dict(id=2, claim="b")])))
    (tmp_path / "labels").write_text(json.dumps({"imp001": {"label": 1}, "imp002": {"label": 1}}))

    class Client:
        n = 0

        def call(self, **kw):
            self.n += 1
            return Reply(text="", family="x", model_id="", error="timeout") if self.n == 1 else Reply(text='{"result": "supported", "confidence": "high"}', family="x", model_id="m")
    v = leakage.probe(str(tmp_path / "pool"), str(tmp_path / "labels"), Client(), [type("J", (), {"family": "x"})()])
    assert v["summary"]["x"] == {"known": 0, "asked": 2, "errors": 2, "answers": {"error": 2}}
