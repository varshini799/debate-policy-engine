"""GATE 2 / R3 / R4: the debate stops after exactly N rounds, always.

The loop under test is asl.definition(), the same definition CDK deploys, run by sfn_local.
"""
import pytest

from debate import asl, config, handlers
from debate.llm import PermanentError
from debate.local import run_debate
from debate.store import MemoryStore
from conftest import body
from fakes import FakeLLM


@pytest.mark.parametrize("n", [3, 4, 5])
def test_exactly_n_rounds(run, n):
    out, ex = run(rounds=n)
    rec = out["record"]
    assert rec is not None, out["failure"]
    assert len(rec["rounds"]) == n
    assert sum(len(r["turns"]) for r in rec["rounds"]) == 2 * n
    assert [r["round_number"] for r in rec["rounds"]] == list(range(1, n + 1))
    assert rec["limits"]["rounds_executed"] == rec["limits"]["max_rounds"] == n
    # The deployed loop ran ProTurn and ConTurn exactly n times each, then left the loop.
    assert ex.history.count("ProTurn") == n and ex.history.count("ConTurn") == n
    assert ex.history.count("RoundCheck") == n
    assert ex.history[-1] == "Done"
    assert len(out["store"].query(out["debate_id"], "TURN#")) == 2 * n


def test_agents_that_never_stop_still_end_on_the_cap(run):
    """Agents that keep calling tools cannot extend a turn or the debate."""
    out, ex = run(rounds=3, llm=FakeLLM(never_submit={"PRO", "CON"}))
    rec = out["record"]
    assert len(rec["rounds"]) == 3
    for r in rec["rounds"]:
        for t in r["turns"]:
            assert t["model_calls"] <= config.MAX_MODEL_CALLS_PER_TURN
    assert ex.history.count("ProTurn") == 3


@pytest.mark.parametrize("bad", [0, 1, 2, 6, 10, -1, "three", 3.5, None])
def test_round_count_outside_3_to_5_is_rejected(bad):
    code, out, _ = run_debate(body(bad), FakeLLM())
    assert code == 400 and any("rounds_requested" in e for e in out["errors"])


def test_turn_beyond_cap_is_refused_by_the_handler():
    """Second guard: even if something invoked the Lambda for round cap+1, it refuses."""
    code, out, _ = run_debate(body(3), FakeLLM())
    handlers.STORE = out["store"]
    with pytest.raises(PermanentError):
        handlers.pro_handler({"debate_id": out["debate_id"], "round": 4})
    events = [e["event"] for e in out["store"].audit_log(out["debate_id"])]
    assert "ROUND_CAP_REFUSED" in events
    assert len(out["store"].query(out["debate_id"], "TURN#")) == 6


def test_tampered_cap_cannot_exceed_hard_maximum():
    """Bypass the API and start the state machine with cap=9: at most 5 rounds of turns run,
    and the debate FAILS rather than emitting an over-length record."""
    store, llm = MemoryStore(), FakeLLM()
    handlers.STORE, handlers.LLM = store, llm
    from debate.local import FUNCTIONS
    from debate.sfn_local import Execution, ExecutionFailed
    handlers.create_debate(body(3), starter=lambda *_: None)
    debate_id = next(k[0] for k in store.items)
    store.update_meta(debate_id, cap=9)
    ex = Execution(asl.definition(), FUNCTIONS)
    with pytest.raises(ExecutionFailed):
        ex.run({"debate_id": debate_id, "cap": 9})
    assert ex.history.count("ProTurn") == config.HARD_MAX_ROUNDS
    assert store.get(debate_id, "RECORD") is None
    assert store.meta(debate_id)["status"] == "FAILED"


def test_round_check_is_deterministic_and_has_two_guards():
    rc = asl.definition()["States"]["RoundCheck"]
    rule = rc["Choices"][0]
    assert rc["Default"] == "ListRounds" and rule["Next"] == "ProTurn" and len(rc["Choices"]) == 1
    assert {"Variable": "$.round", "NumericLessThanEqualsPath": "$.cap"} in rule["And"]
    assert {"Variable": "$.round", "NumericLessThanEquals": config.HARD_MAX_ROUNDS} in rule["And"]
    assert asl.definition()["TimeoutSeconds"] == 3600


def test_same_input_same_shape(run):
    """Determinism: two runs with the same input give the same rounds, scores and outcome."""
    a, _ = run(rounds=4)
    b, _ = run(rounds=4)
    strip = lambda r: ([[t["turn_id"] for t in x["turns"]] for x in r["rounds"]],
                       [s["total"] for s in r["scores"]], r["verdict"]["outcome"])
    assert strip(a["record"]) == strip(b["record"])
