"""GATE 2 / R1 / R3: every decision record validates against the JSON Schema (+ cross-checks),
and malformed records are rejected."""
import copy
import json
from pathlib import Path

import guardrails
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((ROOT / "tests" / "example_record.json").read_text())


def test_schema_is_a_valid_json_schema():
    Draft202012Validator.check_schema(guardrails.record_schema())


def test_example_record_is_valid():
    assert guardrails.validate_record(EXAMPLE)["valid"], guardrails.validate_record(EXAMPLE)


@pytest.mark.parametrize("n", [3, 5])
def test_generated_record_is_valid(run, n):
    out, _ = run(rounds=n)
    res = guardrails.validate_record(out["record"])
    assert res == {"valid": True, "schema_errors": [], "cross_check_errors": []}


@pytest.mark.parametrize("n", [3, 5])
def test_record_replays_the_full_chain(run, n):
    rec = run(rounds=n)[0]["record"]
    ids = [t["turn_id"] for r in rec["rounds"] for t in r["turns"]]
    assert ids == [f"R{i}-{s}" for i in range(1, n + 1) for s in ("PRO", "CON")]
    crit = [t["argument"]["critique_of"] for r in rec["rounds"] for t in r["turns"]]
    assert crit == [None] + ids[:-1]           # every turn after the first answers the previous one
    assert [s["turn_id"] for s in rec["scores"]] == ids
    assert rec["verdict"]["rationale"] and rec["verdict"]["losing_side_reasons"]


def _set(path, value):
    def f(r):
        cur = r
        for p in path[:-1]:
            cur = cur[p]
        if value is KeyError:
            del cur[path[-1]]
        else:
            cur[path[-1]] = value
    return f


SCHEMA_BREAKS = {
    "fourth round removed below min": lambda r: r["rounds"].pop() and r["rounds"].pop(),
    "six rounds": lambda r: r["rounds"].extend(copy.deepcopy(r["rounds"]) * 1),
    "three turns in a round": lambda r: r["rounds"][0]["turns"].append(copy.deepcopy(r["rounds"][0]["turns"][0])),
    "CON before PRO": lambda r: r["rounds"][0]["turns"].reverse(),
    "no losing-side reasons": _set(["verdict", "losing_side_reasons"], []),
    "missing verdict rationale": _set(["verdict", "rationale"], KeyError),
    "score above 10": _set(["scores", 0, "logical_coherence"], 11),
    "unknown outcome": _set(["verdict", "outcome"], "PRO_WINS"),
    "extra top-level field": _set(["notes"], "hello"),
    "empty question": _set(["input", "question"], "          "),
    "bad email": _set(["input", "email"], "not-an-email"),
    "unknown lookup status": _set(["rounds", 0, "turns", 0, "evidence", 0, "status"], "CRASHED"),
    "missing integrity": _set(["integrity"], KeyError),
    "argument as plain string": _set(["rounds", 0, "turns", 0, "argument"], "just text"),
    "wrong schema version": _set(["schema_version"], "0.9"),
}


@pytest.mark.parametrize("name", SCHEMA_BREAKS)
def test_malformed_record_is_rejected(name):
    bad = copy.deepcopy(EXAMPLE)
    SCHEMA_BREAKS[name](bad)
    res = guardrails.validate_record(bad)
    assert not res["valid"], name


CROSS_BREAKS = {
    "total not the sum": lambda r: r["scores"][0].__setitem__("total", 29),
    "verdict totals changed": lambda r: r["verdict"].__setitem__("pro_total", r["verdict"]["pro_total"] + 20),
    "outcome flipped against the rule": lambda r: r["verdict"].__setitem__(
        "outcome", "PRO" if r["verdict"]["outcome"] == "CON" else "CON"),
    "cites evidence never returned": lambda r: r["rounds"][0]["turns"][0]["argument"]["claims"][0]
        ["evidence_ids"].__setitem__(0, "EV-999"),
    "rounds_executed lies": lambda r: r["limits"].__setitem__("rounds_executed", 4),
    "text edited after emission": lambda r: r["rounds"][1]["turns"][1]["argument"].__setitem__("text", "edited"),
}


@pytest.mark.parametrize("name", CROSS_BREAKS)
def test_tampering_is_caught_by_cross_checks(name):
    bad = copy.deepcopy(EXAMPLE)
    CROSS_BREAKS[name](bad)
    res = guardrails.validate_record(bad)
    assert not res["valid"] and (res["cross_check_errors"] or res["schema_errors"]), name


def test_hash_detects_any_edit():
    bad = copy.deepcopy(EXAMPLE)
    bad["verdict"]["decision"] = "Something else."
    assert any("integrity" in e for e in guardrails.cross_check(bad))
