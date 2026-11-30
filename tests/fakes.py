"""Test doubles: everything the tests swap in place of AWS.

FakeLLM       scripted stand-in for Bedrock (deterministic, thread-safe). It can be told to misbehave:
              never_submit, bad_output, no_tool, invent_evidence, text_len, length_scorer ...
run_debate()  runs a WHOLE debate locally: the real handlers + the real workflow.definition(),
              executed by sfn_local.py instead of Step Functions, with an in-memory DB (MemoryStore).
"""
import itertools
import re

import handler
import workflow
from db import MemoryStore
from sfn_local import Execution, ExecutionFailed

_ids = itertools.count(1)


def _resp(content):
    return {"output": {"message": {"role": "assistant", "content": content}},
            "usage": {"inputTokens": 100, "outputTokens": 50}, "stopReason": "tool_use"}


def _tool(name, inp):
    return _resp([{"toolUse": {"toolUseId": f"tu-{next(_ids)}", "name": name, "input": inp}}])


def default_scorer(message: str) -> dict:
    """Rewards cited evidence, not length."""
    arg = message.split("CLAIMS AND THE EVIDENCE THEY CITE:")[0]
    cited = message.count("   cites EV-")
    uncited = message.count("(no evidence cited)")
    responsive = 7 if "None. This is the opening argument." not in message else 6
    return {"evidence_support": min(10, 3 + 2 * cited), "logical_coherence": 6 if len(arg) > 40 else 4,
            "responsiveness": responsive, "unsupported_claims": min(4, uncited),
            "rationale": f"{cited} cited, {uncited} unsupported."}


def length_scorer(message: str) -> dict:
    """A deliberately length-biased judge: more characters, more points."""
    arg = message.split("CLAIMS AND THE EVIDENCE THEY CITE:")[0]
    n = min(10, len(arg) // 120)
    return {"evidence_support": n, "logical_coherence": n, "responsiveness": n, "unsupported_claims": 0,
            "rationale": "biased: longer is better"}


class FakeLLM:
    def __init__(self, scorer=default_scorer, text_len=None, never_submit=(), bad_output=(), no_tool=(),
                 lookup_claims=None, invent_evidence=()):
        self.scorer = scorer
        self.text_len = text_len or {}          # side -> characters of text to produce
        self.never_submit = set(never_submit)   # sides that keep calling lookup_evidence
        self.bad_output = set(bad_output)       # sides whose submit is always invalid
        self.no_tool = set(no_tool)             # sides that answer with text only
        self.invent_evidence = set(invent_evidence)
        self.lookup_claims = lookup_claims or {"PRO": "phone ban classroom disruption",
                                               "CON": "parents emergency contact phones"}
        self.calls = []

    def converse(self, system, messages, tools=None, tool_choice=None, max_tokens=600):
        self.calls.append({"system": system, "messages": messages, "tool_choice": tool_choice})
        if "advocate" in system:
            side = "PRO" if "You are the PRO advocate" in system else "CON"
            return self._advocate(side, messages, tool_choice)
        if "score ONE argument" in system:
            msg = messages[0]["content"][0]["text"]
            return _tool("submit_score", self.scorer(msg))
        if "writing the verdict" in system:
            text = messages[0]["content"][0]["text"]
            ids = sorted(set(re.findall(r"R[1-5]-(?:PRO|CON)", text)))
            loser = re.search(r"Losing \(or weaker\) side: (PRO|CON)", system).group(1)
            outcome = re.search(r"Outcome: (\w+)", system).group(1)
            loser_ids = [i for i in ids if i.endswith(loser)] or ids[:1]
            v = {"decision": f"Outcome {outcome}.", "rationale": "Scores favoured the better-evidenced side.",
                 "losing_side_reasons": [{"reason": f"{loser} had weaker evidence.", "turn_ids": loser_ids[:2]}],
                 "decisive_turns": ids[:2]}
            if outcome == "SYNTHESIS":
                v["synthesis"] = {"recommendation": "Combine both.", "taken_from_pro": ["a"], "taken_from_con": ["b"]}
            return _tool("submit_verdict", v)
        raise AssertionError("unknown role")

    def _advocate(self, side, messages, tool_choice):
        if side in self.no_tool and tool_choice != "submit_argument":
            return _resp([{"text": "I would rather just talk."}])
        returned = []
        for m in messages:
            for c in m["content"]:
                if "toolResult" in c:
                    for part in c["toolResult"]["content"]:
                        if "json" in part:
                            returned += [i["evidence_id"] for i in part["json"]["items"]]
        looked = any("toolResult" in c for m in messages for c in m["content"])
        if tool_choice != "submit_argument" and (side in self.never_submit or not looked):
            return _tool("lookup_evidence", {"claim": self.lookup_claims[side]})
        if side in self.bad_output:
            return _tool("submit_argument", {"position": "x", "text": "no claims field"})
        n = self.text_len.get(side, 300)
        base = f"{side} argues its case with care. "
        text = (base * (n // len(base) + 1))[:n]
        ev = returned[:1]
        if side in self.invent_evidence:
            ev = ["EV-999"]
        return _tool("submit_argument", {
            "position": f"{side} position", "critique_points": ["Answers the last point."],
            "claims": [{"claim": f"{side} main claim", "evidence_ids": ev}], "text": text})


# ------------------------------------------------------------------ run a whole debate locally

FUNCTIONS = {
    "ProFn": handler.pro_handler, "ConFn": handler.con_handler, "JudgeFn": handler.judge_handler,
    "EmitFn": handler.emit_handler, "NotifyFn": handler.notify_handler, "MarkFailedFn": handler.mark_failed_handler,
}


def run_debate(body: dict, llm, store=None, definition=None):
    """Returns (status_code, response_or_record, execution). Raises nothing for a failed debate:
    the record is None and the META status is FAILED."""
    store = store or MemoryStore()
    handler.STORE, handler.LLM = store, llm
    holder = {}

    def starter(debate_id, cap):
        ex = Execution(definition or workflow.definition(), FUNCTIONS)
        holder["execution"] = ex
        try:
            ex.run({"debate_id": debate_id, "cap": cap})
        except ExecutionFailed as e:
            holder["failure"] = e

    code, body_out = handler.create_debate(body, starter=starter)
    if code != 202:
        return code, body_out, None
    debate_id = body_out["debate_id"]
    return 200, {"debate_id": debate_id, "meta": store.meta(debate_id),
                 "record": store.get(debate_id, "RECORD"), "audit": store.audit_log(debate_id),
                 "failure": holder.get("failure"), "store": store}, holder.get("execution")
