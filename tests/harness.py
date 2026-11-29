"""Test harness: run a whole debate on this machine with the REAL handlers and the REAL state machine
definition (asl.py), an in-memory store, and a fake (or real) Bedrock client.

    code, out, execution = run_debate({...}, llm=FakeLLM())
"""
from debate import asl, handlers
from debate.store import MemoryStore
from sfn_local import Execution, ExecutionFailed

FUNCTIONS = {
    "ProFn": handlers.pro_handler, "ConFn": handlers.con_handler, "JudgeFn": handlers.judge_handler,
    "EmitFn": handlers.emit_handler, "NotifyFn": handlers.notify_handler, "MarkFailedFn": handlers.mark_failed_handler,
}


def run_debate(body: dict, llm, store=None, definition=None):
    """Returns (status_code, response_or_record, execution). Raises nothing for a failed debate:
    the record is None and the META status is FAILED."""
    store = store or MemoryStore()
    handlers.STORE, handlers.LLM = store, llm
    holder = {}

    def starter(debate_id, cap):
        ex = Execution(definition or asl.definition(), FUNCTIONS)
        holder["execution"] = ex
        try:
            ex.run({"debate_id": debate_id, "cap": cap})
        except ExecutionFailed as e:
            holder["failure"] = e

    code, body_out = handlers.create_debate(body, starter=starter)
    if code != 202:
        return code, body_out, None
    debate_id = body_out["debate_id"]
    return 200, {"debate_id": debate_id, "meta": store.meta(debate_id),
                 "record": store.get(debate_id, "RECORD"), "audit": store.audit_log(debate_id),
                 "failure": holder.get("failure"), "store": store}, holder.get("execution")
