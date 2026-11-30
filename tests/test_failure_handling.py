"""GATE 1 / R2 / R4: failures degrade safely, malformed output is repaired or replaced, every limit binds.
"""


import config
import guardrails
import pytest
import tools
from fakes import FakeLLM

# ==================================================================
# Failure handling (Gate 1, R2, chaos)
# ==================================================================

def events(out):
    return [e["event"] for e in out["audit"]]


def test_failed_lookup_yields_no_evidence_found_not_a_crash(run):
    out, ex = run(faults=["lookup_evidence"])
    rec = out["record"]
    assert rec and guardrails.validate_record(rec)["valid"]
    lookups = [e for r in rec["rounds"] for t in r["turns"] for e in t["evidence"]]
    assert lookups and all(e["status"] == "LOOKUP_ERROR" for e in lookups)
    assert all("no evidence found" in e["message"] for e in lookups)
    assert all(not c["evidence_ids"] for r in rec["rounds"] for t in r["turns"] for c in t["argument"]["claims"])
    assert rec["status"] == "DEGRADED" and rec["audit_summary"]["evidence_errors"] == len(lookups)
    assert "LOOKUP_LOOKUP_ERROR" in events(out) and ex.history[-1] == "Done"


def test_lookup_never_raises_even_if_the_corpus_breaks(monkeypatch):
    def boom(*a, **k):
        raise OSError("disk gone")
    monkeypatch.setattr(tools, "search", boom)
    r = tools.lookup_evidence("phones", "R1-PRO-L1", turn_count=0, debate_count=0)
    assert r["status"] == "LOOKUP_ERROR" and r["message"].startswith("no evidence found") and r["items"] == []
    assert guardrails.validate(r, "evidenceResult") == []


def test_unmatched_claim_returns_no_evidence_found():
    r = tools.lookup_evidence("zebra migration quantum", "R1-PRO-L1", turn_count=0, debate_count=0)
    assert r["status"] == "NO_EVIDENCE_FOUND" and r["message"] == "no evidence found"


def test_malformed_agent_output_is_repaired(run):
    out, _ = run(faults=["agent_output"])
    t = out["record"]["rounds"][0]["turns"][0]
    assert t["turn_id"] == "R1-PRO" and t["output_status"] == "REPAIRED"
    assert "OUTPUT_INVALID" in events(out) and out["record"]["audit_summary"]["output_repairs"] >= 1
    assert guardrails.validate_record(out["record"])["valid"]


def test_output_still_invalid_after_repair_uses_logged_fallback(run):
    from fakes import FakeLLM
    out, _ = run(llm=FakeLLM(bad_output={"CON"}))
    rec = out["record"]
    con = [t for r in rec["rounds"] for t in r["turns"] if t["side"] == "CON"]
    assert all(t["output_status"] == "FALLBACK" for t in con)
    assert all(s["total"] == 0 for s in rec["scores"] if s["side"] == "CON")
    assert rec["verdict"]["outcome"] == "PRO" and "FALLBACK_USED" in events(out)
    assert guardrails.validate_record(rec)["valid"]


def test_invented_evidence_ids_are_rejected(run):
    from fakes import FakeLLM
    out, _ = run(llm=FakeLLM(invent_evidence={"PRO"}))
    pro = [t for r in out["record"]["rounds"] for t in r["turns"] if t["side"] == "PRO"]
    assert all(t["output_status"] == "FALLBACK" for t in pro)
    assert all("EV-999" not in str(t["argument"]) for t in pro)


def test_malformed_score_is_repaired(run):
    out, _ = run(faults=["score_argument"])
    s = out["record"]["scores"][0]
    assert s["turn_id"] == "R1-PRO" and s["output_status"] == "REPAIRED" and s["evidence_support"] <= 10


def test_judge_output_unrepairable_falls_back_but_still_explains_the_loser(run):
    out, _ = run(faults=["judge_output"])
    v = out["record"]["verdict"]
    assert v["output_status"] == "FALLBACK"
    assert v["losing_side_reasons"] and all(r["turn_ids"] for r in v["losing_side_reasons"])
    assert all(r["turn_ids"][0].endswith(v["losing_side"]) for r in v["losing_side_reasons"])
    assert guardrails.validate_record(out["record"])["valid"]


def test_judge_explains_why_the_losing_side_lost(run):
    v = run()[0]["record"]["verdict"]
    assert v["losing_side"] in ("PRO", "CON") and v["losing_side_reasons"]
    assert v["decision_rule"].startswith("Side with the higher total wins")


def test_transient_error_is_retried_by_step_functions(run):
    out, ex = run(faults=["transient_error"])
    assert out["record"] and len(out["record"]["rounds"]) == 3
    pro_calls = [c for c in ex.task_calls if c[0] == "ProFn" and c[1]["round"] == 1]
    assert len(pro_calls) == 2  # failed once, retried once
    assert "FAULT_INJECTED" in events(out)


def test_email_failure_does_not_fail_the_debate(run):
    import os
    os.environ["SENDER_EMAIL"] = "sender@example.com"
    try:
        out, ex = run(faults=["ses_email"])
    finally:
        del os.environ["SENDER_EMAIL"]
    assert out["record"] and out["meta"]["email_status"] == "FAILED"
    assert out["meta"]["status"] == "DEGRADED" and ex.history[-1] == "Done"
    assert "EMAIL_FAILED" in events(out)


def test_invalid_final_record_is_never_stored(run, monkeypatch):
    """If assembly produced a record that fails validation, the debate FAILS (logged), no RECORD."""
    import judge
    real = judge.assemble

    def broken(debate_id, store):
        r = real(debate_id, store)
        r["verdict"]["pro_total"] += 50  # verdict no longer matches the scores
        r["integrity"]["record_sha256"] = guardrails.canonical_hash(r)
        return r
    monkeypatch.setattr(judge, "assemble", broken)
    out, ex = run()
    assert out["record"] is None and out["meta"]["status"] == "FAILED"
    assert "RECORD_INVALID" in events(out) and "DEBATE_FAILED" in events(out)
    assert "MarkFailed" in ex.history


def test_faults_are_ignored_when_disabled(monkeypatch, run):
    monkeypatch.setenv("FAULTS_ENABLED", "false")
    out, _ = run(faults=["lookup_evidence"])
    assert "fault_injection" not in out["record"]["input"]
    assert all(e["status"] != "LOOKUP_ERROR" for r in out["record"]["rounds"] for t in r["turns"] for e in t["evidence"])


@pytest.mark.parametrize("fault", ["lookup_evidence", "agent_output", "score_argument", "judge_output",
                                   "transient_error", "ses_email"])
def test_chaos_invariant_holds_under_every_fault(run, fault):
    """Bonus (chaos): with a fault injected at each step the record still validates and has exactly N rounds."""
    out, _ = run(rounds=3, faults=[fault])
    rec = out["record"]
    assert rec and guardrails.validate_record(rec)["valid"] and len(rec["rounds"]) == 3
    assert rec["audit_summary"]["faults_injected"] == [fault] and rec["status"] == "DEGRADED"


def test_all_faults_at_once(run):
    out, _ = run(rounds=3, faults=["lookup_evidence", "agent_output", "score_argument", "judge_output",
                                   "transient_error"])
    assert out["record"] and guardrails.validate_record(out["record"])["valid"]



def test_agent_may_recite_its_own_earlier_evidence_but_not_the_opponents(run):
    """PRO finds EV-001 in round 1 only, then re-cites it later: VALID.
    CON never looks it up but cites EV-001 anyway: rejected (repair, then FALLBACK)."""
    import guardrails
    from fakes import FakeLLM

    class Recite(FakeLLM):
        def _advocate(self, side, messages, tool_choice):
            prior_turns = sum(1 for m in messages if m["role"] == "assistant" and "text" in m["content"][0])
            self.lookup_claims = {"PRO": "phone ban classroom disruption" if prior_turns == 0 else "zebra quantum",
                                  "CON": "zebra quantum"}
            r = super()._advocate(side, messages, tool_choice)
            u = r["output"]["message"]["content"][0].get("toolUse", {})
            if u.get("name") == "submit_argument":
                u["input"]["claims"][0]["evidence_ids"] = ["EV-001"]
            return r
    rec = run(llm=Recite())[0]["record"]
    turns = {t["turn_id"]: t for r in rec["rounds"] for t in r["turns"]}
    assert [e["items"][0]["evidence_id"] for e in turns["R1-PRO"]["evidence"]][:1] == ["EV-001"]
    assert turns["R3-PRO"]["evidence"][0]["status"] == "NO_EVIDENCE_FOUND"
    assert all(turns[f"R{n}-PRO"]["output_status"] == "VALID" for n in (1, 2, 3))
    assert turns["R3-PRO"]["argument"]["claims"][0]["evidence_ids"] == ["EV-001"]
    assert all(turns[f"R{n}-CON"]["output_status"] == "FALLBACK" for n in (1, 2, 3))
    assert guardrails.validate_record(rec)["valid"]


# ==================================================================
# Resource limits (R4)
# ==================================================================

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
