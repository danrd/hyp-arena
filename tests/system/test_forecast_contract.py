"""The benchmark is bound to the run and to the count. Synthetic cards, a model that is not one, no network."""
import json

import pytest

from hyparena.system import forecast as F, forecast_contract as C
from tests.system.test_forecast import connect, sheet  # noqa: F401

REAL = dict(model=dict(family="x", model="m-1"), accept=("m-1",))


class Model(F.StandIn):
    """Answers like a real one: under a name of its own."""
    def call(self, **kw):
        reply = super().call(**kw)
        reply.model_id = "m-1"
        return reply


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """The files of a small benchmark that is known under a name, and its cards and key."""
    cases, key = sheet(5)
    lines = lambda rows: "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)      # noqa: E731
    for n, text in (("cases", lines(cases)), ("key", lines(key)), ("sets", json.dumps(dict(few=["P0", "P1"]))), ("numbers", lines([dict(code="F000", estimate=1.5)]))):
        (tmp_path / n).write_text(text)
    value = {"toy-1": C.make(cases, **{n: tmp_path / n for n in ("key", "sets", "numbers")})}
    monkeypatch.setattr(C, "known", lambda: json.loads(json.dumps(value)))
    return tmp_path, cases, key


def ask(cases, out, **kw):
    return F.run(cases, out, client=Model(), **REAL, **kw)


def count(root, *runs, **files):
    args = {**dict(cases="cases", key="key", sets="sets", numbers="numbers"), **files}
    F.main(["score", *(x for n, p in args.items() for x in (f"--{n}", str(root / p))), "--run", *(str(root / r) for r in runs)])


def rewrite(path, change):
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in (change(rows) or rows)))


# ---- what is lawful goes through

def test_stages_and_parts_of_a_plan_are_counted_and_say_what_they_cover(bench, capsys):
    root, cases, _ = bench
    ask(cases[:3], root / "a")
    ask(cases[3:12], root / "b")
    count(root, "a", "b")
    v = json.loads(capsys.readouterr().out)
    assert v["counted_on"] == dict(benchmark=dict(id="toy-1", sha256=C.sha(C.known()["toy-1"])), cards_asked=12, cards=20, pairs_with_one_point_asked=0)
    count(root, "a")
    assert json.loads(capsys.readouterr().out)["counted_on"]["pairs_with_one_point_asked"] == 1


def test_an_added_wording_does_not_make_other_cards_but_is_bound_to_its_run(bench):
    root, cases, _ = bench
    more = [dict(c, reworded=dict(c["card"], keywords=["in other words"])) for c in cases]
    (root / "cases2").write_text("".join(json.dumps(c) + "\n" for c in more))
    ask(cases, root / "card")
    ask(more, root / "reworded", variants=("reworded",))
    count(root, "card", "reworded", cases="cases2")
    more[0]["reworded"]["keywords"] = ["again other words"]
    (root / "cases3").write_text("".join(json.dumps(c) + "\n" for c in more))
    with pytest.raises(F.Refused, match="another added wording.*F000"):
        count(root, "card", "reworded", cases="cases3")
    count(root, "card", cases="cases3")                                    # the run of the cards never used it


def test_nothing_of_the_contract_or_of_the_key_is_in_a_request_or_in_a_run(bench):
    root, cases, _ = bench
    seen = []

    class Keep(Model):
        def call(self, **kw):
            seen.append(kw["prompt"])
            return super().call(**kw)
    F.run(cases, root / "r", client=Keep(), **REAL)
    said = "\n".join(seen) + (root / "r/forecasts.jsonl").read_text() + (root / "r/manifest.json").read_text()
    known = C.known()["toy-1"]
    assert seen and not any(x in "\n".join(seen) for x in ("toy-1", *known["files"].values(), *known["rows"]))
    assert not any(known["files"][f] in said for f in ("key", "sets", "numbers")) and not any(f'"{k}"' in said for k in ("label", "pair", "part"))


# ---- substitution before the run

@pytest.mark.parametrize("change", [
    lambda c: c["card"]["target_outcome"].update(measure="death"), lambda c: c.update(card_version="v0.2"), lambda c: c["basis"].update(date="2019-01-01"), lambda c: c.update(first_result="2025-07"),
    lambda c: c["identity"].update(title="Another study"), lambda c: c["card"]["comparison"].update(tested="placebo", comparator="compound 1")])
def test_a_changed_target_version_date_name_or_side_stops_the_run_before_the_first_request(bench, change):
    root, cases, _ = bench
    change(cases[1])
    for some in (cases, cases[:2]):
        model = Model()
        with pytest.raises(F.Refused, match="1 of .* not those of toy-1.*F001"):
            F.run(some, root / "r", client=model, **REAL)
        assert model.calls == 0 and not (root / "r/forecasts.jsonl").exists()
    with pytest.raises(F.Refused, match="no known benchmark"):                    # nothing but the changed card
        F.run(cases[1:2], root / "r1", client=model, **REAL)
    with pytest.raises(F.Refused, match="not those of toy-1"):
        F.context(cases, None, "R1")


def test_a_real_model_needs_a_known_benchmark_and_a_card_once(bench):
    root, cases, _ = bench
    with pytest.raises(F.Refused, match="no known benchmark"):
        ask([dict(c, card_version="mine") for c in cases], root / "r")
    with pytest.raises(F.Refused, match="twice"):
        ask([cases[0], cases[0]], root / "r")


# ---- substitution after the run

@pytest.mark.parametrize("change", [
    lambda c: c["card"]["target_outcome"].update(measure="death"), lambda c: c.update(card_version="v0.2"), lambda c: c["basis"].update(date="2019-01-01"), lambda c: c.update(first_result="2025-07")])
def test_a_card_changed_after_the_run_is_not_counted(bench, change):
    root, cases, _ = bench
    ask(cases, root / "r")
    rewrite(root / "cases", lambda rows: change(rows[1]))
    with pytest.raises(F.Refused, match="not those of toy-1"):
        count(root, "r")
    with pytest.raises(F.Refused, match="other cards|differ from those that were asked"):       # and without the benchmark, by the run itself
        F.together(F.load(root / "cases"), [root / "r"])


def swap(rows, i, j, field):
    rows[i][field], rows[j][field] = rows[j][field], rows[i][field]


@pytest.mark.parametrize("name, change", [
    ("key", lambda rows: swap(rows, 0, 1, "label")), ("key", lambda rows: swap(rows, 0, 2, "pair")), ("key", lambda rows: [r.update(part="late") for r in rows] and None),
    ("key", lambda rows: rows[2:]), ("sets", lambda rows: rows[0]["few"].append("P2")), ("numbers", lambda rows: rows[0].update(estimate=2.5))])
def test_another_label_pair_part_set_or_number_is_not_the_frozen_key(bench, name, change):
    root, cases, _ = bench
    ask(cases, root / "r")
    count(root, "r")
    rewrite(root / name, change)
    with pytest.raises(F.Refused, match=f"not the frozen file of toy-1: {name}"):
        count(root, "r")


def test_the_count_needs_all_cards_and_the_same_benchmark(bench, monkeypatch):
    root, cases, _ = bench
    ask(cases[:4], root / "r")
    rewrite(root / "cases", lambda rows: rows[:4])
    with pytest.raises(F.Refused, match="whole file of cards"):
        count(root, "r")
    value = C.known()
    value["toy-1"]["files"]["key"] = "0" * 64
    monkeypatch.setattr(C, "known", lambda: value)
    with pytest.raises(F.Refused, match="not the benchmark that is known"):
        F.together(cases, [root / "r"])


def test_cards_without_a_key_are_not_counted(bench, monkeypatch):
    root, cases, _ = bench
    monkeypatch.setattr(C, "known", lambda: {"reserve": C.make(cases)})
    ask(cases, root / "r")
    with pytest.raises(F.Refused, match="has no key"):
        count(root, "r")


# ---- the context

def test_a_context_changed_after_it_was_made_is_refused_and_its_rows_are_bound(bench, connect):  # noqa: F811
    root, cases, _ = bench
    rows = F.context(cases[:2], connect(), "R1")
    kw = dict(arms=("base", "graph"), release="R1")
    for bad in ([dict(rows[0], items=[dict(rows[0]["items"][0], shows="increase")]), rows[1]], [{k: v for k, v in rows[0].items() if k != "seal"}, rows[1]]):
        with pytest.raises(F.Refused, match="context was changed.*F0"):
            ask(cases[:2], root / "bad", graph=bad, **kw)
    ask(cases[:2], root / "r", graph=rows, **kw)
    F.together(cases, [root / "r"])
    with pytest.raises(F.Refused, match="new folder"):                             # a second start with another context
        ask(cases[:2], root / "r", graph=F.context(cases[:2], connect("empty"), "R1"), **kw)

    def other(rows):
        next(r for r in rows if r["arm"] == "graph")["context"]["rows"]["sha256"] = "0" * 64
    rewrite(root / "r/forecasts.jsonl", other)
    with pytest.raises(F.Refused, match="another context"):
        F.together(cases, [root / "r"])


# ---- the three modes of the protocol: the card alone, eight neutral fields, eight fields of the method

def test_the_three_modes_go_through_the_binding_from_the_fields_to_the_count(bench, capsys):
    root, cases, _ = bench
    ask(cases, root / "f", arms=("fields_neutral", "fields_method"))
    got = F.filled(cases, [root / "f"])
    ask(cases[:10], root / "r", arms=("base", "neutral", "method"), fields=got, repeats=3)          # a stage: the fields may hold more cards
    count(root, "r")
    v = json.loads(capsys.readouterr().out)
    assert v["counted_on"]["benchmark"]["id"] == "toy-1" and v["counted_on"]["cards_asked"] == 10
    assert {n: (r["pairs"], r["asked"]) for n, r in v["late"]["runs"].items()} == {f"{a}/card": (5, 5) for a in ("base", "neutral", "method")}
    assert "method/card minus neutral/card" in v["late"]["differences"]
    with pytest.raises(F.Refused, match="another model"):                                           # fields of the stand-in are not fields of a model
        F.run(cases, root / "stand", arms=("fields_method",))
        ask(cases, root / "r2", arms=("method",), fields=F.filled(cases, [root / "stand"]))


@pytest.mark.parametrize("change, why", [(lambda rows: rows[:-1], "not complete: 1 of 40"), (lambda rows: rows[0].update(run_sha256="0" * 64), "a row of another run"),
                                         (lambda rows: rows[0].update(card_sha256="0" * 16), "other cards")])
def test_fields_that_are_missing_or_of_another_run_or_card_are_not_shown(bench, change, why):
    root, cases, _ = bench
    ask(cases, root / "f", arms=("fields_neutral", "fields_method"))
    rewrite(root / "f/forecasts.jsonl", change)
    with pytest.raises(F.Refused, match=why):
        F.filled(cases, [root / "f"])


# ---- the saved rows

@pytest.mark.parametrize("change, why", [
    (lambda rows: rows[:-1], "not complete: 1 of 20"),
    (lambda rows: [*rows, rows[0]], "attempts are not"),
    (lambda rows: [*rows, dict(rows[0], attempt=2, probability=.99)], "asked again after an answer"),
    (lambda rows: rows[0].update(run_sha256="0" * 64), "a row of another run"),
    (lambda rows: rows[0].update(repeat=1), "does not ask for it"), (lambda rows: rows[0].update(arm="recall"), "does not ask for it"),
    (lambda rows: rows[0].update(card_version="v9"), "another version or date"), (lambda rows: rows[0].update(as_of="2019-01-01"), "another version or date"),
    (lambda rows: rows[0].update(status="error"), "not complete: 1 of 20")])
def test_a_missing_repeated_or_foreign_row_is_not_counted(bench, change, why):
    root, cases, _ = bench
    ask(cases, root / "r")
    rewrite(root / "r/forecasts.jsonl", change)
    with pytest.raises(F.Refused, match=why):
        count(root, "r")


def test_a_changed_manifest_does_not_fit_its_rows(bench):
    root, cases, _ = bench
    ask(cases, root / "r")
    place = root / "r/manifest.json"
    place.write_text(json.dumps(dict(json.loads(place.read_text()), accept=["m-1", "m-2"])))
    with pytest.raises(F.Refused, match="a row of another run"):
        count(root, "r")


def test_a_point_that_failed_three_times_is_missing_and_the_stage_is_complete(bench):
    root, cases, _ = bench

    class Deaf(Model):
        def call(self, **kw):
            reply = super().call(**kw)
            reply.text = "" if "compound 3" in kw["prompt"] else reply.text
            return reply
    for n in range(F.ATTEMPTS):
        F.run(cases, root / "r", client=Deaf(), **REAL)
        if n < F.ATTEMPTS - 1:
            with pytest.raises(F.Refused, match="not complete: 1 of 20"):
                count(root, "r")
    count(root, "r")


def test_an_old_run_is_refused_and_left_as_it_was(bench):
    root, cases, _ = bench
    ask(cases, root / "r")
    place = root / "r/manifest.json"
    place.write_text(json.dumps({k: v for k, v in json.loads(place.read_text()).items() if k not in ("benchmark", "case_rows", "added", "context_rows")}))
    before = place.read_bytes(), (root / "r/forecasts.jsonl").read_bytes()
    with pytest.raises(F.Refused, match="not counted and not converted"):
        count(root, "r")
    with pytest.raises(F.Refused, match="new folder"):
        ask(cases, root / "r")
    assert before == (place.read_bytes(), (root / "r/forecasts.jsonl").read_bytes())


def test_probes_are_checked_like_the_forecasts(bench):
    root, cases, _ = bench
    ask(cases, root / "r")
    ask(cases, root / "p", arms=("recognise",))
    count(root, "r")
    F.main(["score", "--cases", str(root / "cases"), "--key", str(root / "key"), "--run", str(root / "r"), "--probes", str(root / "p")])
    rewrite(root / "p/forecasts.jsonl", lambda rows: rows[:-1])
    with pytest.raises(F.Refused, match="not complete"):
        F.main(["score", "--cases", str(root / "cases"), "--key", str(root / "key"), "--run", str(root / "r"), "--probes", str(root / "p")])


# ---- the frozen benchmark itself

def test_the_known_benchmarks_are_the_frozen_ones():
    known = C.known()
    assert set(known) == {"benchmark-v1.1", "reserve-v1.1"} and known["benchmark-v1.1"]["cards"] == 400 == len(set(known["benchmark-v1.1"]["rows"]))
    assert set(known["benchmark-v1.1"]["files"]) == {"cases", "key", "sets", "numbers"} and set(known["reserve-v1.1"]["files"]) == {"cases"}
    assert C.sha(known["benchmark-v1.1"]) == "ea9d8fb782df98e1ffecb4b6fa13535027ed0552a48ffed6a5c142b9151fa793"
    assert not set(known["benchmark-v1.1"]["rows"]) & set(known["reserve-v1.1"]["rows"])
