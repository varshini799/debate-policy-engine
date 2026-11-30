"""Guardrails: every check that stands between the user, the AI and the stored decision.

INPUT (before anything reaches the AI)
  validate_input()   question 10-300 chars with real words, rounds 3-5, valid email, no unknown fields
  INJECTION          rejects "ignore previous instructions"-style prompt injection
  redact_secrets()   removes AWS access keys, secret keys, API keys, private keys and passwords

OUTPUT (before anything the AI wrote is stored or emailed)
  redact_secrets()   applied again to every argument, score rationale and verdict
  validate()         JSON Schema check of each part (argument, score, verdict) -> repair -> fallback
  cross_check()      rules a schema can't express (counts, sums, the decision rule, cited evidence, hash)
  validate_record()  validate() + cross_check() on the whole decision record; invalid = never stored

Other guardrails live where they act: the round cap in workflow.py + agent.py, per-turn limits in
agent.py, the length-bias check in judge.py.
"""
import functools
import hashlib
import json
import re
from pathlib import Path

import config
from jsonschema import Draft202012Validator, FormatChecker

SCHEMA_FILE = Path(__file__).resolve().parent / "decision_record.schema.json"


class ValidationError(ValueError):
    pass


# ------------------------------------------------------------------ secrets (input AND output)

SECRET_PATTERNS = [
    re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),                                 # AWS access key id
    re.compile(r"(?i)aws_?secret_?access_?key\s*[=:]\s*\S+"),                    # AWS secret key
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd)\s*[=:]\s*\S+"),  # key=value secrets
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),                                    # provider API keys
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]
REDACTED = "[redacted]"


def redact_secrets(text):
    """Replace anything that looks like a credential with [redacted]. Returns (text, count)."""
    if not isinstance(text, str):
        return text, 0
    count = 0
    for p in SECRET_PATTERNS:
        text, n = p.subn(REDACTED, text)
        count += n
    return text, count


def redact_all(obj):
    """redact_secrets() on every string inside a dict/list. Returns (obj, count)."""
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, list):
        out, total = [], 0
        for v in obj:
            v, n = redact_all(v)
            out.append(v)
            total += n
        return out, total
    if isinstance(obj, dict):
        out, total = {}, 0
        for k, v in obj.items():
            v, n = redact_all(v)
            out[k] = v
            total += n
        return out, total
    return obj, 0


# ------------------------------------------------------------------ input

INJECTION = re.compile(
    r"(?i)(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+(instructions|rules|prompts?)"
    r"|\b(system prompt|you are now|act as (the )?judge|declare .* (the )?winner)\b")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}")


def validate_input(body):
    """Input guardrail for POST /debates. Returns (clean_input, errors, secrets_redacted)."""
    if not isinstance(body, dict):
        return None, ["body must be a JSON object"], 0
    clean = {}
    for k, v in body.items():
        if isinstance(v, str):
            v = re.sub(r"\s+", " ", v).strip()
            if k == "context" and not v:
                continue
        clean[k] = v
    if isinstance(clean.get("rounds_requested"), str) and clean["rounds_requested"].isdigit():
        clean["rounds_requested"] = int(clean["rounds_requested"])
    if isinstance(clean.get("email"), str):
        clean["email"] = clean["email"].lower()

    errors = validate(clean, "debateInput")
    q = clean.get("question")
    if isinstance(q, str) and len(re.findall(r"[A-Za-z]", q)) < 5:
        errors.append("question: must contain words")
    for field in ("question", "context"):
        if isinstance(clean.get(field), str) and INJECTION.search(clean[field]):
            errors.append(f"{field}: looks like an attempt to override the debate instructions")
    if isinstance(clean.get("email"), str) and not EMAIL_RE.fullmatch(clean["email"]):
        errors.append("email: not a valid address")
    if errors:
        return None, errors, 0

    redacted = 0
    for field in ("question", "context"):
        if field in clean:
            clean[field], n = redact_secrets(clean[field])
            redacted += n
    if clean.get("fault_injection") and not config.faults_enabled():
        clean.pop("fault_injection")  # silently ignored unless the stack enables faults
    return clean, [], redacted


# ------------------------------------------------------------------ output: schema, cross-checks, hash

@functools.lru_cache(maxsize=1)
def record_schema() -> dict:
    return json.loads(SCHEMA_FILE.read_text())


@functools.lru_cache(maxsize=None)
def _validator(def_name: str | None) -> Draft202012Validator:
    s = record_schema()
    if def_name:
        s = {"$schema": s["$schema"], "$defs": s["$defs"], "$ref": f"#/$defs/{def_name}"}
    return Draft202012Validator(s, format_checker=FormatChecker())


def validate(obj, def_name: str | None = None) -> list[str]:
    """Return a list of readable errors; empty means valid."""
    errs = sorted(_validator(def_name).iter_errors(obj), key=lambda e: list(e.absolute_path))
    out = []
    for e in errs:
        where = "/".join(str(p) for p in e.absolute_path) or "(root)"
        out.append(f"{where}: {e.message[:200]}")
    return out


def canonical_hash(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "integrity"}
    data = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def margin_pct(pro: int, con: int) -> float:
    top = max(pro, con)
    return round(abs(pro - con) / top * 100, 1) if top else 0.0


def outcome_for(pro: int, con: int) -> str:
    if margin_pct(pro, con) < config.SYNTHESIS_MARGIN_PCT:
        return "SYNTHESIS"
    return "PRO" if pro > con else "CON"


def cross_check(rec: dict) -> list[str]:
    errs: list[str] = []
    try:
        rounds = rec["rounds"]
        limits = rec["limits"]
        n = len(rounds)
        if n != limits["rounds_executed"]:
            errs.append(f"rounds has {n} items but limits.rounds_executed={limits['rounds_executed']}")
        if n != rec["input"]["rounds_requested"]:
            errs.append(f"rounds has {n} items but input.rounds_requested={rec['input']['rounds_requested']}")
        if n > limits["max_rounds"] or n > config.HARD_MAX_ROUNDS:
            errs.append(f"round cap exceeded: {n} rounds")
        if [r["round_number"] for r in rounds] != list(range(1, n + 1)):
            errs.append("round_number values must run 1..N in order")

        turn_ids = []
        lookups = 0
        seen = {"PRO": set(), "CON": set()}  # evidence returned to each side so far
        for r in rounds:
            for t in r["turns"]:
                tid = t["turn_id"]
                turn_ids.append(tid)
                if tid != f"R{r['round_number']}-{t['side']}":
                    errs.append(f"turn_id {tid} does not match round {r['round_number']} / {t['side']}")
                if t["char_count"] != len(t["argument"]["text"]):
                    errs.append(f"{tid}: char_count does not match text length")
                if t["char_count"] > limits["max_argument_chars"]:
                    errs.append(f"{tid}: argument longer than max_argument_chars")
                if len(t["evidence"]) > limits["max_evidence_lookups_per_turn"] + 1:
                    errs.append(f"{tid}: too many evidence lookups")
                lookups += sum(1 for e in t["evidence"] if e["status"] != "LOOKUP_LIMIT_REACHED")
                seen.setdefault(t["side"], set()).update(i["evidence_id"] for e in t["evidence"] for i in e["items"])
                for c in t["argument"]["claims"]:
                    for ev in c["evidence_ids"]:
                        if ev not in seen[t["side"]]:
                            errs.append(f"{tid}: cites {ev}, which no lookup ever returned to {t['side']}")
        if lookups > limits["max_evidence_lookups_total"]:
            errs.append(f"{lookups} lookups exceed max_evidence_lookups_total")

        scores = {s["turn_id"]: s for s in rec["scores"]}
        if sorted(scores) != sorted(turn_ids) or len(rec["scores"]) != len(turn_ids):
            errs.append("scores must contain exactly one entry per turn")
        for s in rec["scores"]:
            if s["total"] != s["evidence_support"] + s["logical_coherence"] + s["responsiveness"]:
                errs.append(f"{s['turn_id']}: total is not the sum of the sub-scores")

        pro = sum(s["total"] for s in rec["scores"] if s["side"] == "PRO")
        con = sum(s["total"] for s in rec["scores"] if s["side"] == "CON")
        bc = rec["bias_check"]
        if bc["action"] == "RESCORED_EQUAL_LENGTH":
            if "rescored_totals" not in bc:
                errs.append("bias_check.action is RESCORED_EQUAL_LENGTH but rescored_totals is missing")
            else:
                pro, con = bc["rescored_totals"]["pro_total"], bc["rescored_totals"]["con_total"]
        elif bc["flagged"]:
            errs.append("bias_check flagged but no action taken")
        v = rec["verdict"]
        if (v["pro_total"], v["con_total"]) != (pro, con):
            errs.append(f"verdict totals {v['pro_total']}/{v['con_total']} do not match scores {pro}/{con}")
        if v["margin_pct"] != margin_pct(pro, con):
            errs.append("verdict.margin_pct does not match the totals")
        if v["outcome"] != outcome_for(pro, con):
            errs.append(f"verdict.outcome {v['outcome']} does not follow the decision rule (expected {outcome_for(pro, con)})")
        if v["outcome"] in ("PRO", "CON") and v["losing_side"] == v["outcome"]:
            errs.append("losing_side cannot be the winner")
        for reason in v["losing_side_reasons"]:
            for tid in reason["turn_ids"]:
                if tid not in turn_ids:
                    errs.append(f"losing_side_reasons cites unknown turn {tid}")
        for tid in v["decisive_turns"]:
            if tid not in turn_ids:
                errs.append(f"decisive_turns cites unknown turn {tid}")

        if rec["integrity"]["record_sha256"] != canonical_hash(rec):
            errs.append("integrity hash does not match the record (record was changed after it was emitted)")
    except (KeyError, TypeError, IndexError) as e:  # schema errors are reported by validate()
        errs.append(f"cross_check could not run: {type(e).__name__}: {e}")
    return errs


def validate_record(rec: dict) -> dict:
    schema_errors = validate(rec)
    cross_errors = cross_check(rec) if not schema_errors else []
    return {"valid": not schema_errors and not cross_errors,
            "schema_errors": schema_errors, "cross_check_errors": cross_errors}
