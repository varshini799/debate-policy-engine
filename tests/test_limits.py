"""R4: round cap binds, per-turn model-call and lookup caps bind, argument length is capped."""
from debate import config
from fakes import FakeLLM


def turns(rec):
    return [t for r in rec["rounds"] for t in r["turns"]]


def test_per_turn_lookup_and_model_call_caps(run):
    out, _ = run(llm=FakeLLM(never_submit={"PRO"}))
    for t in turns(out["record"]):
        real = [e for e in t["evidence"] if e["status"] != "LOOKUP_LIMIT_REACHED"]
        assert len(real) <= config.MAX_LOOKUPS_PER_TURN
        assert t["model_calls"] <= config.MAX_MODEL_CALLS_PER_TURN
    pro = [t for t in turns(out["record"]) if t["side"] == "PRO"]
    assert all(t["model_calls"] == config.MAX_MODEL_CALLS_PER_TURN for t in pro)  # forced to submit on call 4
    assert all(any(e["status"] == "LOOKUP_LIMIT_REACHED" for e in t["evidence"]) for t in pro)
    assert all(t["output_status"] == "VALID" for t in pro)


def test_debate_wide_lookup_cap(run):
    out, _ = run(rounds=5, llm=FakeLLM(never_submit={"PRO", "CON"}))
    real = [e for t in turns(out["record"]) for e in t["evidence"] if e["status"] != "LOOKUP_LIMIT_REACHED"]
    assert len(real) == config.MAX_LOOKUPS_TOTAL  # 10 turns x 2 would be 20
    late = turns(out["record"])[-1]["evidence"]
    assert late and late[0]["status"] == "LOOKUP_LIMIT_REACHED" and "per-debate" in late[0]["message"]


def test_long_arguments_are_truncated(run):
    out, _ = run(llm=FakeLLM(text_len={"PRO": 9000}))
    for t in turns(out["record"]):
        assert t["char_count"] <= config.MAX_ARGUMENT_CHARS
        if t["side"] == "PRO":
            assert t["truncated"]


def test_text_only_reply_is_forced_back_to_the_tool(run):
    out, _ = run(llm=FakeLLM(no_tool={"CON"}))
    con = [t for t in turns(out["record"]) if t["side"] == "CON"]
    assert all(t["output_status"] == "VALID" and t["model_calls"] == config.MAX_MODEL_CALLS_PER_TURN for t in con)


def test_limits_are_recorded(run):
    lim = run(rounds=4)[0]["record"]["limits"]
    assert lim == config.limits_for(4)
