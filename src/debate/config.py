"""Every resource cap in one place. The values are copied into each decision record (record.limits)."""
import os

MODEL_ID = os.environ.get("MODEL_ID", "us.anthropic.claude-sonnet-4-6")
REGION = os.environ.get("AWS_REGION", "us-east-1")
TEMPERATURE = 0.0

MIN_ROUNDS = 3
HARD_MAX_ROUNDS = 5            # also enforced by the state machine Choice and the record schema
TURNS_PER_ROUND = 2            # PRO then CON

MAX_LOOKUPS_PER_TURN = 2
MAX_LOOKUPS_TOTAL = 12         # binds for 4-5 round debates (up to 20 possible otherwise)
MAX_EVIDENCE_ITEMS = 3
MAX_MODEL_CALLS_PER_TURN = 4   # the 4th call forces submit_argument; one repair call may follow
MAX_OUTPUT_TOKENS_TURN = 1200   # room for text + claims inside the tool call
MAX_OUTPUT_TOKENS_JUDGE = 700
MAX_ARGUMENT_CHARS = 2500       # hard cut; agents are asked for <= TARGET_ARGUMENT_CHARS
TARGET_ARGUMENT_CHARS = 1200

SYNTHESIS_MARGIN_PCT = 10.0
DECISION_RULE = "Side with the higher total wins if margin_pct >= 10; otherwise SYNTHESIS."

# Bias guard thresholds
BIAS_LENGTH_RATIO = 1.5
BIAS_CORRELATION = 0.7


def faults_enabled() -> bool:
    return os.environ.get("FAULTS_ENABLED", "false").lower() == "true"


def limits_for(cap: int) -> dict:
    return {
        "max_rounds": cap,
        "rounds_executed": cap,
        "turns_per_round": TURNS_PER_ROUND,
        "max_evidence_lookups_per_turn": MAX_LOOKUPS_PER_TURN,
        "max_evidence_lookups_total": MAX_LOOKUPS_TOTAL,
        "max_model_calls_per_turn": MAX_MODEL_CALLS_PER_TURN,
        "max_output_tokens_per_turn": MAX_OUTPUT_TOKENS_TURN,
        "max_argument_chars": MAX_ARGUMENT_CHARS,
        "model_id": MODEL_ID,
        "region": REGION,
        "temperature": TEMPERATURE,
    }
