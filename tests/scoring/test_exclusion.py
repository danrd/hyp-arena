"""Agreed part of the exclusion rule. Frozen invented cases, wrong rules, isolation."""
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import re
from unittest.mock import patch

import pytest

from hyparena.card.models import Claim
from hyparena.scoring import combined, exclusion
from hyparena.scoring.exclusion import evaluate
from hyparena.tools import compounds
from scripts.validation import exclusion_grid as grid

SPEC = grid.load()
CASES, N_OLD = grid.manifest(SPEC)
SPEC["cases_all"] = CASES
PAIRS = [n for n in CASES if n.startswith("pair_") and n.endswith("_gap")]


@pytest.fixture(autouse=True)
def offline():
    with patch.object(compounds, "lookup", return_value=None):
        yield


def test_manifest_is_complete():
    assert (N_OLD, len(CASES) - N_OLD) == (SPEC["acceptance"]["from_revision_1"], SPEC["acceptance"]["cases"])


@pytest.mark.parametrize("name", CASES)
def test_frozen_case(name):
    errors = grid.check(SPEC, CASES[name])
    assert errors == (["parity_other_rows"] if name in SPEC["not_comparable"] else [])


@pytest.mark.parametrize("name", PAIRS)
def test_gap_is_the_only_difference_of_a_pair(name):
    assert len(PAIRS) == 4 and grid.pair(SPEC, name.replace("_gap", "_full"), name)


@pytest.mark.parametrize("kind", SPEC["refused_inputs"])
def test_refused_input(kind):
    assert grid.refused(kind)


def run(name, rule=evaluate, **changes):
    args, more, _ = grid.inputs(SPEC, CASES[name])
    return grid.build(args, more | changes, rule)


def _patched(name, change):
    real = getattr(exclusion, name)

    def rule(*args, **kw):
        with patch.object(exclusion, name, lambda *a, **k: change(real, *a, **k)):
            return evaluate(*args, **kw)
    return rule


def _results(change):
    """Rewrite each claim result."""
    def rule(card, assembly, **kw):
        out = evaluate(card, assembly, **kw)
        return replace(out, claims=tuple(change(c, out, kw) for c in out.claims))
    return rule


def _with(**changes):
    return lambda c: replace(c, **changes)


def _findings(change, pending=None):
    """Feed changed findings to the predicate."""
    return _patched("_predicate", lambda real, found, wait, nulls, choice: real(
        [change(f) for f in found], wait if pending is None else pending, nulls, choice))


def _drop(question):
    return lambda f: replace(f, questions=tuple(q for q in f.questions if q != question))


def _unseen_gaps(card, assembly, **kw):
    return evaluate(card, replace(assembly, votes=tuple(replace(v, gaps=()) for v in assembly.votes)), **kw)


def _default_margin(card, assembly, **kw):
    margin = dict(operator=">=", value="0.4", measure="smd", source_ref="default")
    return evaluate(card, assembly, **kw | {"margins": {c.id: margin for c in card.claims} | kw.get("margins", {})})


def _by_size(real, *a):
    return "excludes", "excludes"


def _outweighed(c, out, kw):
    given = (kw.get("balance") or {}).get(c.claim_id)
    return replace(c, outcome="excluded") if given and Decimal(given["minus"]) > Decimal(given["plus"]) else c


def _meta_exempt(f):
    return replace(f, precision="excludes", questions=()) if f.side == "counterevidence" and f.n_total == 30 else f


def _imprecise_plus(f):
    return replace(f, direct=False) if f.side == "evidence" and f.n_total < 97 else f


WRONG = {
    "gap_not_seen": _unseen_gaps,
    "gap_never_excludes": _findings(lambda f: replace(f, direct=False) if f.gaps else f),
    "default_margin": _default_margin,
    "sample_size_instead_of_interval": _patched("_precision", _by_size),
    "weight_margin_excludes": _results(_outweighed),
    "background_without_necessity": _results(lambda c, *_: replace(c, outcome="excluded") if c.refutation == "refuted" else c),
    "background_exempt": _results(lambda c, *_: replace(c, outcome="not_excluded", questions=()) if c.role == "background" else c),
    "meta_exempt_from_precision": _findings(_meta_exempt),
    "direct_plus_ignored": _findings(lambda f: replace(f, direct=f.direct and f.side != "evidence")),
    "indirect_plus_blocks": _findings(lambda f: replace(f, direct=True) if f.side == "evidence" else f),
    "plus_needs_precision": _findings(_imprecise_plus),
    "nulls_pooled": _patched("_predicate", lambda real, found, wait, nulls, choice: real(found, wait, set(), choice or len(nulls) > 1)),
    "unclear_overlap_ignored": _findings(_drop("unclear_overlap_gate")),
    "pending_rows_ignored": _findings(lambda f: f, pending=[]),
    "insufficient_mark_ignored": lambda card, assembly, **kw: evaluate(card, replace(assembly, insufficient=frozenset()), **kw),
    "never_exclude": _results(lambda c, *_: replace(c, outcome="not_excluded", questions=())),
}


def test_every_wrong_rule_is_implemented():
    assert WRONG.keys() == SPEC["must_catch"].keys()


@pytest.mark.parametrize("rule,name", [(r, n) for r, names in SPEC["must_catch"].items() for n in names])
def test_wrong_rules_are_caught(rule, name):
    assert grid.check(SPEC, CASES[name], WRONG[rule])


def test_same_ground_same_answer_on_both_places():
    for name in ("pair_minus_full", "pair_plus_full", "pair_weak_full"):
        got = []
        for place, claim in grid.CLAIMS.items():
            args, more, _ = grid.inputs(SPEC, CASES[name], move=place)
            got.append(next(c.outcome for c in grid.build(args, more, evaluate)[1].claims if c.claim_id == claim))
        assert got[0] == got[1]


def test_gap_is_read_from_the_vote_not_from_the_record():
    """The handed over record only lacks the key, so a stage without Vote.gaps would take the row as complete."""
    assembly, result = run("pair_minus_gap")
    (finding,) = result.findings
    assert finding.gaps == assembly.votes[0].gaps == ("population",)
    assert finding.direct and "context" not in finding.failed and "population" not in assembly.votes[0].record.qualifiers_match


def test_margin_is_never_filled_in():
    assert run("pair_minus_full", margins={})[1].claims[1].questions == ("null_precision",)
    assert run("pair_minus_full", estimates={})[1].claims[1].questions == ("null_precision",)
    source = Path(exclusion.__file__).read_text(encoding="utf-8")
    assert not re.search(r"(?<!\w)0?\.\d|\b9[67]\b|GATE_|null_power", source.split('"""', 2)[2])


def test_unused_inputs_are_listed():
    margin = dict(operator=">", value=0, measure="smd", source_ref="t")
    result = run("pair_minus_full", margins={"zz": margin}, estimates={"PMID:1": dict(
        lower=0, upper=1, orientation="forward", measure="smd", source_ref="t")})[1]
    assert result.unmatched == (("estimates", "PMID:1"), ("margins", "zz"))


def test_an_optional_claim_is_no_ground():
    args, more, _ = grid.inputs(SPEC, CASES["pair_background_full"])
    claim = next(c for c in args[0].claims if c.id == "b1")
    other = Claim(**claim.model_dump() | dict(role="analog", chain_role="novel_contribution", chain_roles=["novel_contribution"], part="chain"))
    args[0].claims[args[0].claims.index(claim)] = other
    found = {c.claim_id: c for c in grid.build(args, more, evaluate)[1].claims}["b1"]
    assert (found.role, found.refutation, found.outcome) == ("other", "refuted", "not_excluded")


def test_isolated_from_the_engine_and_from_safety():
    package = Path(exclusion.__file__).parents[1]
    users = [p.name for p in package.rglob("*.py") if re.search(r"scoring(\.| import .*)\bexclusion\b", p.read_text(encoding="utf-8"))]
    assert users == ["v62_candidate.py"]  # experimental opt-in candidate; isolated in test_v62_candidate.py
    source = Path(exclusion.__file__).read_text(encoding="utf-8")
    assert not re.search("unsafe|safety_flag|irreversible", source)
    assert "excluded" not in Path(combined.__file__).read_text(encoding="utf-8")
