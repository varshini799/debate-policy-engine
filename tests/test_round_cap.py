"""GATE 2 / R3 / R4 + Step Functions and load bonuses: the debate stops after exactly N rounds, always.

The loop under test is workflow.definition(), the same definition CDK deploys, executed by sfn_local.py.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import config
import guardrails
import handler
import pytest
import workflow
from conftest import body
from db import MemoryStore
from fakes import FakeLLM, run_debate
from llm import PermanentError

# ==================================================================
# Round cap (Gate 2)
# ==================================================================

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
    handler.STORE = out["store"]
    with pytest.raises(PermanentError):
        handler.pro_handler({"debate_id": out["debate_id"], "round": 4})
    events = [e["event"] for e in out["store"].audit_log(out["debate_id"])]
    assert "ROUND_CAP_REFUSED" in events
    assert len(out["store"].query(out["debate_id"], "TURN#")) == 6


def test_tampered_cap_cannot_exceed_hard_maximum():
    """Bypass the API and start the state machine with cap=9: at most 5 rounds of turns run,
    and the debate FAILS rather than emitting an over-length record."""
    store, llm = MemoryStore(), FakeLLM()
    handler.STORE, handler.LLM = store, llm
    from fakes import FUNCTIONS
    from sfn_local import Execution, ExecutionFailed
    handler.create_debate(body(3), starter=lambda *_: None)
    debate_id = next(k[0] for k in store.items)
    store.update_meta(debate_id, cap=9)
    ex = Execution(workflow.definition(), FUNCTIONS)
    with pytest.raises(ExecutionFailed):
        ex.run({"debate_id": debate_id, "cap": 9})
    assert ex.history.count("ProTurn") == config.HARD_MAX_ROUNDS
    assert store.get(debate_id, "RECORD") is None
    assert store.meta(debate_id)["status"] == "FAILED"


def test_round_check_is_deterministic_and_has_two_guards():
    rc = workflow.definition()["States"]["RoundCheck"]
    rule = rc["Choices"][0]
    assert rc["Default"] == "ListRounds" and rule["Next"] == "ProTurn" and len(rc["Choices"]) == 1
    assert {"Variable": "$.round", "NumericLessThanEqualsPath": "$.cap"} in rule["And"]
    assert {"Variable": "$.round", "NumericLessThanEquals": config.HARD_MAX_ROUNDS} in rule["And"]
    assert workflow.definition()["TimeoutSeconds"] == 3600


def test_same_input_same_shape(run):
    """Determinism: two runs with the same input give the same rounds, scores and outcome."""
    a, _ = run(rounds=4)
    b, _ = run(rounds=4)
    strip = lambda r: ([[t["turn_id"] for t in x["turns"]] for x in r["rounds"]],
                       [s["total"] for s in r["scores"]], r["verdict"]["outcome"])
    assert strip(a["record"]) == strip(b["record"])


# ==================================================================
# The deployed state machine (Step Functions bonus)
# ==================================================================

TEMPLATE = Path(__file__).resolve().parent.parent / "cdk.out" / "DebatePolicyEngineStack.template.json"


def tasks(states):
    for name, st in states.items():
        if st["Type"] == "Task":
            yield name, st
        if st["Type"] == "Map":
            yield from tasks(st["ItemProcessor"]["States"])


def test_every_task_retries_transient_errors():
    for name, st in tasks(workflow.definition()["States"]):
        assert any("TransientError" in r["ErrorEquals"] for r in st["Retry"]), name
        assert all(r["MaxAttempts"] <= 10 for r in st["Retry"]), name   # retries are bounded too


def test_every_failure_path_is_caught_and_logged():
    states = workflow.definition()["States"]
    for name, st in states.items():
        if st["Type"] in ("Task", "Map") and name not in ("MarkFailed",):
            assert st.get("Catch"), name
            target = st["Catch"][0]["Next"]
            assert target in ("MarkFailed", "Done"), name
    assert states["Notify"]["Catch"][0]["Next"] == "Done"      # email failure never fails a debate
    assert states["MarkFailed"]["Next"] == "Failed"


def test_loop_has_a_single_entry_back():
    states = workflow.definition()["States"]
    into_pro = [n for n, s in states.items() if s.get("Next") == "ProTurn"] + \
               [n for n, s in states.items() for c in s.get("Choices", []) if c["Next"] == "ProTurn"]
    assert sorted(into_pro) == ["InitDebate", "RoundCheck"]


@pytest.mark.skipif(not TEMPLATE.exists(), reason="run `cdk synth` first")
def test_synthesized_definition_matches_asl():
    t = json.loads(TEMPLATE.read_text())
    sm = next(r for r in t["Resources"].values() if r["Type"] == "AWS::StepFunctions::StateMachine")
    ds = sm["Properties"]["DefinitionString"]
    if isinstance(ds, dict):  # Fn::Join of strings and ARN tokens
        ds = "".join(p if isinstance(p, str) else "ARN" for p in ds["Fn::Join"][1])
    deployed = json.loads(ds)
    expected = json.loads(json.dumps(workflow.definition()))
    for _, st in tasks(expected["States"]):
        st["Parameters"]["FunctionName"] = "ARN"
    for _, st in tasks(deployed["States"]):
        st["Parameters"]["FunctionName"] = "ARN"
    assert deployed == expected


# ==================================================================
# Many debates at once (load bonus)
# ==================================================================

def test_eight_concurrent_debates_stay_deterministic():
    store, llm = MemoryStore(), FakeLLM()
    caps = [3, 4, 5, 3, 4, 5, 3, 5]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda n: run_debate(body(n), llm, store=store), caps))
    ids = set()
    for n, (code, out, ex) in zip(caps, results):
        rec = out["record"]
        assert code == 200 and rec, out.get("failure")
        assert len(rec["rounds"]) == n and ex.history.count("ProTurn") == n
        assert guardrails.validate_record(rec)["valid"]
        assert all(t["turn_id"].startswith("R") for r in rec["rounds"] for t in r["turns"])
        ids.add(rec["debate_id"])
    assert len(ids) == len(caps)
    by_cap = {}
    for n, (_, out, _) in zip(caps, results):
        key = ([s["total"] for s in out["record"]["scores"]], out["record"]["verdict"]["outcome"])
        by_cap.setdefault(n, set()).add(str(key))
    assert all(len(v) == 1 for v in by_cap.values())  # same cap -> same scores and outcome
