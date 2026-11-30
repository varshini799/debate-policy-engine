"""Judge agent: score_argument (per turn, side-blind), the length-bias check, and the verdict.

Brain   : JUDGE_SCORE and JUDGE_VERDICT system prompts (below)
Tools   : submit_score, submit_verdict (tools.py)
Rule    : the OUTCOME is decided by code (guardrails.outcome_for); the AI only explains it
Guards  : side labels removed before scoring, one repair then fallback, secrets redacted,
          length-bias check rescoring at equal length (bias_check)
Record  : emit_decision_record() assembles, validates (guardrails), hashes and stores the decision record
"""
import re
import statistics

import config
import guardrails
import tools
from agent import truncate
from db import now_iso
from llm import PermanentError, tool_uses, usage_of

JUDGE_SCORE = """You are an impartial debate judge. You score ONE argument at a time.
You are not told which side wrote it, and you must not guess or reward a side.

Score each from 0 to 10:
- evidence_support: claims are backed by the listed evidence, and that evidence really says what is claimed.
  Claims with no evidence, or evidence that does not match, lower this score.
- logical_coherence: the conclusion follows from the claims; no contradictions or leaps.
- responsiveness: the argument engages the strongest point of the previous argument it answers.
  For an opening argument (nothing to answer), score how clearly it frames the question.

Count unsupported_claims (claims with no matching evidence).

Bias rules: length earns nothing. Do not reward more words, more claims, repetition, rhetoric or confident tone.
A short argument with one well-supported point should outscore a long argument with many unsupported points.
Judge only the content shown. Call submit_score."""

JUDGE_VERDICT = """You are the impartial judge writing the verdict of a structured debate.
The outcome has ALREADY been decided by code from the per-turn scores, using this rule:
"{rule}"

Question: "{question}"
Outcome: {outcome}   PRO total: {pro}   CON total: {con}   Margin: {margin}%
Losing (or weaker) side: {loser}

Write:
- decision: the recommendation in plain words, consistent with the outcome.
- rationale: why the scores came out this way, naming the turns that mattered.
- losing_side_reasons: why {loser} lost; each reason cites the turn_ids it refers to.
- decisive_turns: the 1-4 turn_ids that most decided the result.
- synthesis: ONLY if the outcome is SYNTHESIS: a combined recommendation and what it takes from each side.
Do not change the outcome. Do not reward length. Call submit_verdict."""

_SIDE_WORDS = re.compile(r"\b(PRO|CON|Pro|Con|pro side|con side)\b")


def blind(text: str) -> str:
    """Remove side labels so the judge cannot tell which side wrote an argument."""
    return _SIDE_WORDS.sub("the other speaker", text)


def _evidence_block(turn: dict, known: dict | None = None) -> str:
    by_id = dict(known or {}) | {i["evidence_id"]: i for e in turn["evidence"] for i in e["items"]}
    lines = ["CLAIMS AND THE EVIDENCE THEY CITE:"]
    for n, c in enumerate(turn["argument"]["claims"], 1):
        lines.append(f"{n}. {blind(c['claim'])}")
        if not c["evidence_ids"]:
            lines.append("   (no evidence cited)")
        for ev in c["evidence_ids"]:
            i = by_id.get(ev)
            lines.append(f"   cites {ev}: {i['summary']}" if i else f"   cites {ev}: (not found)")
    lines.append("LOOKUPS THE AUTHOR MADE:")
    if not turn["evidence"]:
        lines.append("   none")
    for e in turn["evidence"]:
        lines.append(f'   "{e["claim"]}" -> {e["status"]}' + (f' ({len(e["items"])} items)' if e["items"] else " (no evidence found)"))
    return "\n".join(lines)


def scoring_message(turn: dict, opponent_prev: dict | None, text_override: str | None = None,
                    known: dict | None = None) -> str:
    text = text_override if text_override is not None else turn["argument"]["text"]
    prev = blind(opponent_prev["argument"]["text"]) if opponent_prev else "None. This is the opening argument."
    return (f"ARGUMENT TO SCORE:\n{blind(text)}\n\n{_evidence_block(turn, known)}\n\n"
            f"PREVIOUS ARGUMENT IT RESPONDS TO:\n{prev}")


def _zero_score(turn, rationale):
    return {"turn_id": turn["turn_id"], "side": turn["side"], "evidence_support": 0, "logical_coherence": 0,
            "responsiveness": 0, "unsupported_claims": min(4, len(turn["argument"]["claims"])), "total": 0,
            "rationale": rationale, "output_status": "FALLBACK"}


def score_argument(turn: dict, opponent_prev: dict | None, llm, *, debate_id=None, store=None,
                   inject_fault=False, text_override=None, known=None) -> dict:
    """One Bedrock call (plus at most one repair). Returns an argumentScore."""
    if turn["output_status"] == "FALLBACK":
        return _zero_score(turn, "The turn had no valid argument, so it scores 0 by rule.")
    messages = [{"role": "user", "content": [{"text": scoring_message(turn, opponent_prev, text_override, known)}]}]
    for attempt in (1, 2):
        resp = llm.converse(JUDGE_SCORE, messages, tools.ROLE_TOOLS["JUDGE_SCORE"], tool_choice="submit_score",
                            max_tokens=config.MAX_OUTPUT_TOKENS_JUDGE)
        uses = [u for u in tool_uses(resp) if u["name"] == "submit_score"]
        raw = dict(uses[0].get("input") or {}) if uses else {}
        if inject_fault and attempt == 1:
            raw["evidence_support"] = 15  # injected: out of range
        if store:
            store.audit(debate_id, "score_argument", "JUDGE", "MODEL_CALL",
                        {"turn_id": turn["turn_id"], "attempt": attempt, "fault_injected": bool(inject_fault and attempt == 1),
                         **usage_of(resp)})
        score = {"turn_id": turn["turn_id"], "side": turn["side"], **{k: raw.get(k) for k in
                 ("evidence_support", "logical_coherence", "responsiveness", "unsupported_claims")},
                 "rationale": guardrails.redact_secrets(str(raw.get("rationale", ""))[:600])[0] or "(no rationale)",
                 "output_status": "VALID" if attempt == 1 else "REPAIRED"}
        try:
            score["total"] = score["evidence_support"] + score["logical_coherence"] + score["responsiveness"]
        except TypeError:
            score["total"] = -1
        errs = guardrails.validate(score, "argumentScore")
        if not errs:
            return score
        if store:
            store.audit(debate_id, "score_argument", "JUDGE", "OUTPUT_INVALID", {"turn_id": turn["turn_id"], "errors": errs[:5]})
        if attempt == 1 and uses:
            messages += [resp["output"]["message"], {"role": "user", "content": [{"toolResult": {
                "toolUseId": uses[0]["toolUseId"], "status": "error",
                "content": [{"text": "Invalid score:\n- " + "\n- ".join(errs[:5]) + "\nCall submit_score again."}]}}]}]
        elif attempt == 1:
            messages += [resp["output"]["message"], {"role": "user", "content": [{"text": "Call submit_score."}]}]
    if store:
        store.audit(debate_id, "score_argument", "JUDGE", "FALLBACK_USED", {"turn_id": turn["turn_id"]})
    return _zero_score(turn, "The judge's score was invalid after one repair, so this turn scores 0 by rule.")


def _prev_turn(turns_by_id: dict, turn: dict):
    n, side = int(turn["turn_id"][1]), turn["side"]
    pid = f"R{n}-PRO" if side == "CON" else (f"R{n - 1}-CON" if n > 1 else None)
    return turns_by_id.get(pid) if pid else None


def known_evidence(turns_by_id: dict, turn: dict) -> dict:
    """Evidence items returned to this turn's side in earlier turns (an agent may re-cite them)."""
    n = int(turn["turn_id"][1])
    return {i["evidence_id"]: i for t in turns_by_id.values()
            if t["side"] == turn["side"] and int(t["turn_id"][1]) < n for e in t["evidence"] for i in e["items"]}


def score_round(debate_id, round_no, store, llm, faults=()):
    store.update_meta(debate_id, status="JUDGING")
    turns = {t["turn_id"]: t for t in store.turns(debate_id)}
    out = []
    for side in ("PRO", "CON"):
        tid = f"R{round_no}-{side}"
        existing = store.get(debate_id, f"SCORE#{tid}")
        if existing:
            out.append(existing)
            continue
        if tid not in turns:
            raise PermanentError(f"cannot score {tid}: turn missing")
        s = score_argument(turns[tid], _prev_turn(turns, turns[tid]), llm, debate_id=debate_id, store=store,
                           inject_fault="score_argument" in faults and tid == "R1-PRO",
                           known=known_evidence(turns, turns[tid]))
        store.put(debate_id, f"SCORE#{tid}", s)
        store.audit(debate_id, "score_argument", "JUDGE", "TURN_SCORED",
                    {"turn_id": tid, "total": s["total"], "output_status": s["output_status"]})
        out.append(s)
    return out


# ---------------------------------------------------------------- bias guard

def totals(scores):
    return (sum(s["total"] for s in scores if s["side"] == "PRO"),
            sum(s["total"] for s in scores if s["side"] == "CON"))


def length_stats(turns, scores):
    pro_chars = sum(t["char_count"] for t in turns if t["side"] == "PRO")
    con_chars = sum(t["char_count"] for t in turns if t["side"] == "CON")
    lo, hi = min(pro_chars, con_chars), max(pro_chars, con_chars)
    ratio = round(hi / lo, 3) if lo else (1.0 if hi == 0 else 99.0)
    longer = "EQUAL" if pro_chars == con_chars else ("PRO" if pro_chars > con_chars else "CON")
    by_id = {s["turn_id"]: s["total"] for s in scores}
    xs = [t["char_count"] for t in turns]
    ys = [by_id[t["turn_id"]] for t in turns]
    try:
        r = round(statistics.correlation(xs, ys), 3)
    except statistics.StatisticsError:
        r = None
    return pro_chars, con_chars, ratio, longer, r


def is_flagged(scores, longer, ratio, r) -> bool:
    pro, con = totals(scores)
    leader = "PRO" if pro > con else ("CON" if con > pro else "EQUAL")
    return (longer != "EQUAL" and leader == longer and ratio >= config.BIAS_LENGTH_RATIO
            and r is not None and r >= config.BIAS_CORRELATION)


def bias_check(debate_id, store, llm):
    existing = store.get(debate_id, "BIAS")
    if existing:
        return existing
    turns = store.turns(debate_id)
    scores = store.query(debate_id, "SCORE#")
    pro_c, con_c, ratio, longer, r = length_stats(turns, scores)
    flagged = is_flagged(scores, longer, ratio, r)
    bc = {"pro_chars": pro_c, "con_chars": con_c, "length_ratio": ratio, "longer_side": longer,
          "length_score_correlation": r, "flagged": flagged, "action": "NONE"}
    if not flagged:
        bc["note"] = (f"Not flagged: length ratio {ratio} (threshold {config.BIAS_LENGTH_RATIO}), "
                      f"correlation {r} (threshold {config.BIAS_CORRELATION}).")
    else:
        shorter = [t["char_count"] for t in turns if t["side"] != longer]
        target = int(statistics.median(shorter)) if shorter else config.MAX_ARGUMENT_CHARS
        by_id = {t["turn_id"]: t for t in turns}
        new = {s["turn_id"]: s for s in scores}
        for t in turns:
            if t["side"] != longer or t["char_count"] <= target or t["output_status"] == "FALLBACK":
                continue
            short_text, _ = truncate(t["argument"]["text"], max(target, 200))
            s = score_argument(t, _prev_turn(by_id, t), llm, debate_id=debate_id, store=store, text_override=short_text,
                               known=known_evidence(by_id, t))
            store.put(debate_id, f"RESCORE#{t['turn_id']}", s | {"rescored_chars": len(short_text)})
            new[t["turn_id"]] = s
        p2, c2 = totals(new.values())
        p1, c1 = totals(scores)
        changed = guardrails.outcome_for(p1, c1) != guardrails.outcome_for(p2, c2)
        bc |= {"action": "RESCORED_EQUAL_LENGTH",
               "rescored_totals": {"pro_total": p2, "con_total": c2, "winner_changed": changed},
               "note": (f"Flagged: {longer} was longer (ratio {ratio}) and length correlated with score (r={r}). "
                        f"{longer}'s turns were cut to {target} characters and rescored; the verdict uses the rescored totals.")[:400]}
    errs = guardrails.validate(bc, "biasCheck")
    if errs:
        raise PermanentError(f"bias_check invalid: {errs[:3]}")
    store.put(debate_id, "BIAS", bc)
    store.audit(debate_id, "bias_check", "CODE", "BIAS_CHECKED",
                {k: bc[k] for k in ("length_ratio", "longer_side", "length_score_correlation", "flagged", "action")})
    return bc


# ---------------------------------------------------------------- verdict

def effective_totals(scores, bc):
    if bc["action"] == "RESCORED_EQUAL_LENGTH":
        return bc["rescored_totals"]["pro_total"], bc["rescored_totals"]["con_total"]
    return totals(scores)


def losing_side(outcome, pro, con, scores):
    if outcome == "PRO":
        return "CON"
    if outcome == "CON":
        return "PRO"
    if pro != con:
        return "PRO" if pro < con else "CON"
    up = sum(s["unsupported_claims"] for s in scores if s["side"] == "PRO")
    uc = sum(s["unsupported_claims"] for s in scores if s["side"] == "CON")
    return "CON" if uc > up else "PRO"  # exact tie: the proposal carries the burden of proof


def _fallback_explanation(outcome, loser, pro, con, scores, turns):
    mine = sorted((s for s in scores if s["side"] == loser), key=lambda s: (s["total"], s["turn_id"]))
    best = {side: max((s for s in scores if s["side"] == side), key=lambda s: (s["total"], s["turn_id"]))
            for side in ("PRO", "CON")}
    by_id = {t["turn_id"]: t for t in turns}
    v = {"decision": (f"Adopt the {outcome} position." if outcome != "SYNTHESIS"
                      else "Combine the strongest points of both sides (see synthesis)."),
         "rationale": (f"Generated by code because the judge's explanation could not be validated. "
                       f"PRO scored {pro} and CON scored {con} under the rule: {config.DECISION_RULE}"),
         "losing_side_reasons": [{"reason": f"{s['turn_id']} scored {s['total']}/30: {s['rationale']}"[:400],
                                  "turn_ids": [s["turn_id"]]} for s in mine[:2]],
         "decisive_turns": sorted({best["PRO"]["turn_id"], best["CON"]["turn_id"]})}
    if outcome == "SYNTHESIS":
        v["synthesis"] = {"recommendation": "Take the best-supported claim from each side.",
                          "taken_from_pro": [by_id[best["PRO"]["turn_id"]]["argument"]["claims"][0]["claim"]],
                          "taken_from_con": [by_id[best["CON"]["turn_id"]]["argument"]["claims"][0]["claim"]]}
    return v


def _check_verdict(v, turn_ids):
    errs = guardrails.validate(v, "verdict")
    for r in v.get("losing_side_reasons") or []:
        for tid in (r.get("turn_ids") or []) if isinstance(r, dict) else []:
            if tid not in turn_ids:
                errs.append(f"losing_side_reasons: unknown turn {tid}")
    for tid in v.get("decisive_turns") or []:
        if tid not in turn_ids:
            errs.append(f"decisive_turns: unknown turn {tid}")
    return errs


def verdict(debate_id, store, llm, faults=()):
    existing = store.get(debate_id, "VERDICT")
    if existing:
        return existing
    meta = store.meta(debate_id)
    turns = store.turns(debate_id)
    scores = store.query(debate_id, "SCORE#")
    bc = store.get(debate_id, "BIAS")
    if bc is None:
        raise PermanentError("bias check must run before the verdict")
    pro, con = effective_totals(scores, bc)
    outcome = guardrails.outcome_for(pro, con)
    margin = guardrails.margin_pct(pro, con)
    loser = losing_side(outcome, pro, con, scores)
    turn_ids = [t["turn_id"] for t in turns]
    base = {"outcome": outcome, "decision_rule": config.DECISION_RULE, "pro_total": pro, "con_total": con,
            "margin_pct": margin, "losing_side": loser}

    by_id = {s["turn_id"]: s for s in scores}
    table = "\n".join(
        f"{t['turn_id']}: total {by_id[t['turn_id']]['total']}/30 (evidence {by_id[t['turn_id']]['evidence_support']}, "
        f"logic {by_id[t['turn_id']]['logical_coherence']}, responsiveness {by_id[t['turn_id']]['responsiveness']}, "
        f"unsupported claims {by_id[t['turn_id']]['unsupported_claims']}). Judge note: {by_id[t['turn_id']]['rationale']}\n"
        f"   Argument: {t['argument']['text'][:700]}" for t in turns)
    system = JUDGE_VERDICT.format(rule=config.DECISION_RULE, question=meta["input"]["question"],
                                          outcome=outcome, pro=pro, con=con, margin=margin, loser=loser)
    if outcome == "SYNTHESIS":
        system += ("\nThe outcome is SYNTHESIS, so the synthesis field is REQUIRED: recommendation, "
                   "taken_from_pro (at least one item) and taken_from_con (at least one item).")
    messages = [{"role": "user", "content": [{"text": f"SCORES AND ARGUMENTS:\n{table}\n\nBias check: {bc['note']}"}]}]
    v = None
    for attempt in (1, 2):
        resp = llm.converse(system, messages, tools.ROLE_TOOLS["JUDGE_VERDICT"], tool_choice="submit_verdict",
                            max_tokens=1200)
        uses = [u for u in tool_uses(resp) if u["name"] == "submit_verdict"]
        raw = dict(uses[0].get("input") or {}) if uses else {}
        injected = "judge_output" in faults
        if injected:
            raw.pop("losing_side_reasons", None)  # injected on both attempts -> exercises FALLBACK
        store.audit(debate_id, "verdict", "JUDGE", "MODEL_CALL", {"attempt": attempt, "fault_injected": injected, **usage_of(resp)})
        if outcome != "SYNTHESIS":
            raw.pop("synthesis", None)
        explained, _ = guardrails.redact_all({k: raw[k] for k in ("decision", "rationale", "losing_side_reasons",
                                                                  "decisive_turns", "synthesis") if k in raw})
        cand = base | explained | {"output_status": "VALID" if attempt == 1 else "REPAIRED"}
        for k, n in (("decision", 600), ("rationale", 1500)):
            if isinstance(cand.get(k), str):
                cand[k] = cand[k][:n]
        errs = _check_verdict(cand, turn_ids)
        if not errs:
            v = cand
            break
        store.audit(debate_id, "verdict", "JUDGE", "OUTPUT_INVALID", {"attempt": attempt, "errors": errs[:5]})
        if attempt == 1:
            fix = "Invalid verdict:\n- " + "\n- ".join(errs[:5]) + "\nCall submit_verdict again with these fixed."
            if uses:
                messages += [resp["output"]["message"], {"role": "user", "content": [{"toolResult": {
                    "toolUseId": uses[0]["toolUseId"], "status": "error", "content": [{"text": fix}]}}]}]
            else:
                messages += [resp["output"]["message"], {"role": "user", "content": [{"text": fix}]}]
    if v is None:
        v = base | _fallback_explanation(outcome, loser, pro, con, scores, turns) | {"output_status": "FALLBACK"}
        store.audit(debate_id, "verdict", "CODE", "FALLBACK_USED", {"reason": "judge output invalid after repair"})
        errs = _check_verdict(v, turn_ids)
        if errs:
            raise PermanentError(f"fallback verdict invalid: {errs[:3]}")
    store.put(debate_id, "VERDICT", v)
    store.audit(debate_id, "verdict", "JUDGE", "VERDICT_DECIDED",
                {"outcome": outcome, "pro_total": pro, "con_total": con, "margin_pct": margin,
                 "losing_side": loser, "output_status": v["output_status"]})
    return v


# ---------------------------------------------------------------- the decision record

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
    rec["integrity"] = {"algorithm": "sha256-canonical-json", "record_sha256": guardrails.canonical_hash(rec)}
    return rec


def emit_decision_record(debate_id: str, store) -> dict:
    existing = store.get(debate_id, "RECORD")
    if existing:
        return existing
    rec = assemble(debate_id, store)
    result = guardrails.validate_record(rec)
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
