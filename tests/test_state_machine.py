"""The state machine that is deployed is the one the tests execute, and every task can fail safely."""
import json
from pathlib import Path

import pytest

from debate import asl

TEMPLATE = Path(__file__).resolve().parent.parent / "cdk.out" / "DebatePolicyEngineStack.template.json"


def tasks(states):
    for name, st in states.items():
        if st["Type"] == "Task":
            yield name, st
        if st["Type"] == "Map":
            yield from tasks(st["ItemProcessor"]["States"])


def test_every_task_retries_transient_errors():
    for name, st in tasks(asl.definition()["States"]):
        assert any("TransientError" in r["ErrorEquals"] for r in st["Retry"]), name
        assert all(r["MaxAttempts"] <= 10 for r in st["Retry"]), name   # retries are bounded too


def test_every_failure_path_is_caught_and_logged():
    states = asl.definition()["States"]
    for name, st in states.items():
        if st["Type"] in ("Task", "Map") and name not in ("MarkFailed",):
            assert st.get("Catch"), name
            target = st["Catch"][0]["Next"]
            assert target in ("MarkFailed", "Done"), name
    assert states["Notify"]["Catch"][0]["Next"] == "Done"      # email failure never fails a debate
    assert states["MarkFailed"]["Next"] == "Failed"


def test_loop_has_a_single_entry_back():
    states = asl.definition()["States"]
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
    expected = json.loads(json.dumps(asl.definition()))
    for _, st in tasks(expected["States"]):
        st["Parameters"]["FunctionName"] = "ARN"
    for _, st in tasks(deployed["States"]):
        st["Parameters"]["FunctionName"] = "ARN"
    assert deployed == expected
