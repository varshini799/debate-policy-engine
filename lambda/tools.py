"""Agent tools.

TOOL SPECS   what Bedrock sees: lookup_evidence, submit_argument (Pro/Con), submit_score, submit_verdict (Judge)
lookup_evidence()   the tool's code: keyword search over the mock corpus (evidence_corpus.json).
                    Never raises: every failure becomes status NO_EVIDENCE_FOUND, LOOKUP_ERROR or
                    LOOKUP_LIMIT_REACHED with the message "no evidence found".
"""
import functools
import json
import re
from pathlib import Path

import config

NO_EVIDENCE = "no evidence found"
CORPUS_FILE = Path(__file__).resolve().parent / "evidence_corpus.json"
_STOP = set("""a an and are as at be been but by can do does for from has have how if in into is it its
of on or our should so than that the their them then there these they this to too was we were what when
which who will with would not no more less most very just also any all""".split())


class CorpusUnavailable(Exception):
    pass


@functools.lru_cache(maxsize=1)
def corpus() -> list[dict]:
    if not CORPUS_FILE.exists():
        raise CorpusUnavailable("evidence corpus file missing")
    return json.loads(CORPUS_FILE.read_text())["items"]


_SYN = {"smartphone": "phone", "smartphones": "phone", "mobile": "phone", "mobiles": "phone", "cellphone": "phone",
        "pupils": "students", "pupil": "students", "kids": "children", "child": "children", "teens": "teenagers",
        "wfh": "remote", "telework": "remote", "atomic": "nuclear", "buses": "public", "bus": "public"}


def _tokens(text: str) -> set[str]:
    words = [_SYN.get(w, w) for w in re.findall(r"[a-z]+", text.lower())]
    out = set()
    for w in words:
        if w in _STOP or len(w) < 3:
            continue
        out.add(w)
        if w.endswith("s") and len(w) > 4:
            out.add(w[:-1])  # phones -> phone
    return out


def search(claim: str, k: int = config.MAX_EVIDENCE_ITEMS) -> list[dict]:
    q = _tokens(claim)
    scored = []
    for it in corpus():
        kw = set(it["keywords"])
        body = _tokens(it["summary"]) | _tokens(it["topic"])
        score = 2 * len(q & kw) + len(q & (body - kw))
        if q & kw and len(q & (kw | body)) >= 2:
            scored.append((score, it["evidence_id"], it))
    scored.sort(key=lambda x: (-x[0], x[1]))  # deterministic order
    return [{"evidence_id": it["evidence_id"], "summary": it["summary"], "source": it["source"],
             "stance": it["stance"]} for _, _, it in scored[:k]]


def lookup_evidence(claim: str, lookup_id: str, *, turn_count: int, debate_count: int,
                    inject_fault: bool = False) -> dict:
    """turn_count / debate_count = lookups already made in this turn / debate."""
    claim = (claim or "").strip()[:300] or "(empty claim)"
    base = {"lookup_id": lookup_id, "claim": claim, "items": []}
    if turn_count >= config.MAX_LOOKUPS_PER_TURN or debate_count >= config.MAX_LOOKUPS_TOTAL:
        which = "per-turn" if turn_count >= config.MAX_LOOKUPS_PER_TURN else "per-debate"
        return base | {"status": "LOOKUP_LIMIT_REACHED",
                       "message": f"{NO_EVIDENCE}: {which} lookup limit reached"}
    try:
        if inject_fault:
            raise CorpusUnavailable("injected fault: evidence service unavailable")
        items = search(claim)
    except Exception as e:  # error recovery: degrade, never crash the turn
        return base | {"status": "LOOKUP_ERROR", "message": f"{NO_EVIDENCE} (lookup failed: {str(e)[:200]})"}
    if not items:
        return base | {"status": "NO_EVIDENCE_FOUND", "message": NO_EVIDENCE}
    return base | {"status": "FOUND", "items": items}


# ------------------------------------------------------------------ tool specs (what Bedrock sees)

LOOKUP_EVIDENCE = {"toolSpec": {
    "name": "lookup_evidence",
    "description": (f"Search the evidence corpus for facts about ONE claim. Returns up to {config.MAX_EVIDENCE_ITEMS} items "
                    f"with evidence_ids. At most {config.MAX_LOOKUPS_PER_TURN} calls per turn. If the status is "
                    "NO_EVIDENCE_FOUND, LOOKUP_ERROR or LOOKUP_LIMIT_REACHED, do not invent evidence."),
    "inputSchema": {"json": {
        "type": "object", "additionalProperties": False, "required": ["claim"],
        "properties": {"claim": {"type": "string", "description": "The claim to find evidence for, in a few words."}}}}}}

SUBMIT_ARGUMENT = {"toolSpec": {
    "name": "submit_argument",
    "description": "Submit your argument for this turn. This ends your turn. Cite only evidence_ids that lookup_evidence returned to you (this turn or your earlier turns).",
    "inputSchema": {"json": {
        "type": "object", "additionalProperties": False,
        "required": ["position", "critique_points", "claims", "text"],
        "description": "Fill position, critique_points and claims first, then text.",
        "properties": {
            "position": {"type": "string", "description": "Your position in one sentence (max 300 chars)."},
            "critique_points": {"type": "array", "maxItems": 4, "items": {"type": "string"},
                                "description": "Direct answers to the opponent's latest argument (empty in the opening turn)."},
            "claims": {"type": "array", "minItems": 1, "maxItems": 4, "items": {
                "type": "object", "additionalProperties": False, "required": ["claim", "evidence_ids"],
                "properties": {"claim": {"type": "string"},
                               "evidence_ids": {"type": "array", "maxItems": 3,
                                                "items": {"type": "string", "pattern": "^EV-[0-9]{3}$"}}}}},
            "text": {"type": "string",
                     "description": f"The full argument as plain prose, under {config.MAX_ARGUMENT_CHARS} characters."}}}}}}

SUBMIT_SCORE = {"toolSpec": {
    "name": "submit_score",
    "description": "Submit the score for the argument. Length, repetition and confident tone earn nothing.",
    "inputSchema": {"json": {
        "type": "object", "additionalProperties": False,
        "required": ["evidence_support", "logical_coherence", "responsiveness", "unsupported_claims", "rationale"],
        "properties": {
            "evidence_support": {"type": "integer", "minimum": 0, "maximum": 10},
            "logical_coherence": {"type": "integer", "minimum": 0, "maximum": 10},
            "responsiveness": {"type": "integer", "minimum": 0, "maximum": 10},
            "unsupported_claims": {"type": "integer", "minimum": 0, "maximum": 4},
            "rationale": {"type": "string", "description": "Why, in under 600 characters."}}}}}}

SUBMIT_VERDICT = {"toolSpec": {
    "name": "submit_verdict",
    "description": "Explain the verdict. The outcome is already fixed by the scores; do not change it.",
    "inputSchema": {"json": {
        "type": "object", "additionalProperties": False,
        "required": ["decision", "rationale", "losing_side_reasons", "decisive_turns"],
        "properties": {
            "decision": {"type": "string", "description": "The recommendation in plain words (max 600 chars)."},
            "rationale": {"type": "string", "description": "Why the scores came out this way (max 1500 chars)."},
            "losing_side_reasons": {"type": "array", "minItems": 1, "maxItems": 5, "items": {
                "type": "object", "additionalProperties": False, "required": ["reason", "turn_ids"],
                "properties": {"reason": {"type": "string"},
                               "turn_ids": {"type": "array", "minItems": 1,
                                            "items": {"type": "string", "pattern": "^R[1-5]-(PRO|CON)$"}}}}},
            "decisive_turns": {"type": "array", "minItems": 1, "maxItems": 4,
                               "items": {"type": "string", "pattern": "^R[1-5]-(PRO|CON)$"}},
            "synthesis": {"type": "object", "additionalProperties": False,
                          "required": ["recommendation", "taken_from_pro", "taken_from_con"],
                          "description": "Only when the outcome is SYNTHESIS.",
                          "properties": {"recommendation": {"type": "string"},
                                         "taken_from_pro": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                                         "taken_from_con": {"type": "array", "minItems": 1, "items": {"type": "string"}}}}}}}}}

ROLE_TOOLS = {
    "PRO": [LOOKUP_EVIDENCE, SUBMIT_ARGUMENT],
    "CON": [LOOKUP_EVIDENCE, SUBMIT_ARGUMENT],
    "JUDGE_SCORE": [SUBMIT_SCORE],
    "JUDGE_VERDICT": [SUBMIT_VERDICT],
}
