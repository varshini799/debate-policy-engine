"""Input guardrails and the HTTP API (run through api_handler with an in-memory store)."""
import json

import pytest

from debate import handlers
from debate.local import run_debate
from conftest import body
from fakes import FakeLLM


def call(method, path, payload=None):
    ev = {"requestContext": {"http": {"method": method}}, "rawPath": path}
    if payload is not None:
        ev["body"] = payload if isinstance(payload, str) else json.dumps(payload)
    r = handlers.api_handler(ev)
    return r["statusCode"], (json.loads(r["body"]) if r["headers"]["content-type"].startswith("application/json") else r["body"])


@pytest.fixture(autouse=True)
def mem():
    from debate.store import MemoryStore
    handlers.STORE, handlers.LLM = MemoryStore(), FakeLLM()


@pytest.mark.parametrize("payload,needle", [
    ({}, "question"),
    (body(question=""), "question"),
    (body(question="   "), "question"),
    (body(question="??? !!! ..."), "question"),
    (body(question="x" * 301), "question"),
    (body(context="y" * 1501), "context"),
    (body(email="nope"), "email"),
    (body(rounds_requested=7), "rounds_requested"),
    (body(extra="field"), "extra"),
    ("not json", "JSON"),
    ([1, 2], "object"),
])
def test_bad_input_is_rejected(payload, needle):
    code, out = call("POST", "/debates", payload)
    assert code == 400 and any(needle in e for e in out["errors"]), out


def test_whitespace_is_trimmed_and_rounds_string_accepted():
    code, out, _ = run_debate(body(question="  Should our   school ban phones?  ", rounds_requested="4"), FakeLLM())
    assert code == 200 and out["record"]["input"]["question"] == "Should our school ban phones?"
    assert out["record"]["input"]["rounds_requested"] == 4


def test_status_validate_and_audit_endpoints():
    code, out, _ = run_debate(body(), FakeLLM())
    handlers.STORE = out["store"]
    did = out["debate_id"]
    c, st = call("GET", f"/debates/{did}")
    assert c == 200 and st["status"] == "COMPLETED" and st["turns_done"] == 6 and st["record"]
    c, v = call("GET", f"/debates/{did}/validate")
    assert c == 200 and v["valid"]
    c, a = call("GET", f"/debates/{did}/audit")
    assert c == 200 and a["events"][0]["event"] == "DEBATE_CREATED"
    assert [e["seq"] for e in a["events"]] == list(range(1, len(a["events"]) + 1))


def test_unknown_ids_and_paths():
    assert call("GET", "/debates/not-a-uuid")[0] == 404
    assert call("GET", "/debates/00000000-0000-4000-8000-000000000000")[0] == 404
    assert call("DELETE", "/debates")[0] == 404


def test_index_and_config():
    c, html = call("GET", "/")
    assert c == 200 and "<form" in html
    c, cfg = call("GET", "/config")
    assert c == 200 and cfg["max_rounds"] == 5 and "lookup_evidence" in cfg["fault_points"]
