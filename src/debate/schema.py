"""Validation of the decision record and its parts.

validate()      -> JSON Schema errors (decision-record.schema.json)
cross_check()   -> rules JSON Schema cannot express (counts, sums, the verdict rule, the hash)
"""
import functools
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from . import config

_HERE = Path(__file__).resolve().parent
_CANDIDATES = [
    _HERE / "schemas" / "decision-record.schema.json",              # inside the Lambda bundle
    _HERE.parent.parent / "schemas" / "decision-record.schema.json",  # repo checkout
]


@functools.lru_cache(maxsize=1)
def record_schema() -> dict:
    for p in _CANDIDATES:
        if p.exists():
            return json.loads(p.read_text())
    raise FileNotFoundError("decision-record.schema.json not found")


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
