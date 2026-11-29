"""emit_decision_record: assemble -> validate (schema + cross-checks) -> hash -> store.

An invalid record is never stored as RECORD. The debate is marked FAILED with the errors instead.
"""
from . import config, schema
from .llm import PermanentError
from .store import now_iso


class RecordInvalid(PermanentError):
    pass


def assemble(debate_id: str, store) -> dict:
    meta = store.meta(debate_id)
    cap = int(meta["cap"])
    turns = store.turns(debate_id)
    rounds = []
    for n in sorted({int(t["turn_id"][1]) for t in turns}):
        rounds.append({"round_number": n,
                       "turns": [t for t in turns if int(t["turn_id"][1]) == n]})
    scores = sorted(store.query(debate_id, "SCORE#"),
                    key=lambda s: (int(s["turn_id"][1]), s["side"] != "PRO"))
    audit = store.audit_log(debate_id)
    evs = [e for t in turns for e in t["evidence"]]
    repairs = (sum(t["output_status"] == "REPAIRED" for t in turns)
               + sum(s["output_status"] == "REPAIRED" for s in scores))
    fallbacks = (sum(t["output_status"] == "FALLBACK" for t in turns)
                 + sum(s["output_status"] == "FALLBACK" for s in scores))
    v = store.get(debate_id, "VERDICT")
    repairs += v["output_status"] == "REPAIRED"
    fallbacks += v["output_status"] == "FALLBACK"
    faults = sorted(set(meta.get("input", {}).get("fault_injection", []))) if config.faults_enabled() else []
    summary = {"audit_event_count": len(audit) + 1,  # +1 for the RECORD_EMITTED event written next
               "evidence_lookups": sum(e["status"] != "LOOKUP_LIMIT_REACHED" for e in evs),
               "evidence_not_found": sum(e["status"] in ("NO_EVIDENCE_FOUND", "LOOKUP_LIMIT_REACHED") for e in evs),
               "evidence_errors": sum(e["status"] == "LOOKUP_ERROR" for e in evs),
               "output_repairs": int(repairs), "fallbacks_used": int(fallbacks), "faults_injected": faults}
    degraded = summary["evidence_errors"] or repairs or fallbacks or faults
    limits = config.limits_for(cap) | {"rounds_executed": len(rounds)}
    rec = {"schema_version": "1.0.0", "debate_id": debate_id,
           "status": "DEGRADED" if degraded else "COMPLETED",
           "created_at": meta["created_at"], "completed_at": now_iso(),
           "input": meta["input"], "limits": limits, "rounds": rounds, "scores": scores,
           "bias_check": store.get(debate_id, "BIAS"), "verdict": v, "audit_summary": summary}
    rec["integrity"] = {"algorithm": "sha256-canonical-json", "record_sha256": schema.canonical_hash(rec)}
    return rec


def emit_decision_record(debate_id: str, store) -> dict:
    existing = store.get(debate_id, "RECORD")
    if existing:
        return existing
    rec = assemble(debate_id, store)
    result = schema.validate_record(rec)
    if not result["valid"]:
        store.audit(debate_id, "emit_decision_record", "CODE", "RECORD_INVALID",
                    {"schema_errors": result["schema_errors"][:10], "cross_check_errors": result["cross_check_errors"][:10]})
        raise RecordInvalid("decision record failed validation: " +
                            "; ".join((result["schema_errors"] + result["cross_check_errors"])[:3]))
    store.put(debate_id, "RECORD", rec)
    store.audit(debate_id, "emit_decision_record", "CODE", "RECORD_EMITTED",
                {"status": rec["status"], "sha256": rec["integrity"]["record_sha256"], "rounds": len(rec["rounds"])})
    store.update_meta(debate_id, status=rec["status"], completed_at=rec["completed_at"],
                      outcome=rec["verdict"]["outcome"])
    return rec
