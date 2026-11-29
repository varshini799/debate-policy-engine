"""Bedrock tool specs per role. scripts/dump_tool_specs.py writes these to schemas/tool-specs.json."""
from . import config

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
