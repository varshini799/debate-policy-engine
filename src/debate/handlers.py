"""Lambda entry points.

api_handler          HTTP API: GET /, POST /debates, GET /debates/{id}[/audit|/validate], GET /config
pro_handler          Step Functions task: one PRO turn
con_handler          Step Functions task: one CON turn
judge_handler        Step Functions task: mode = score | bias | verdict
emit_handler         Step Functions task: emit_decision_record
notify_handler       Step Functions task: SES email with the record attached
mark_failed_handler  Step Functions Catch target
"""
import json
import os
import re
import uuid
from pathlib import Path

from . import agents, config, judge, record, schema
from .llm import PermanentError, TransientError, default_llm
from .store import default_store, now_iso

# Overridable for tests / local runs
STORE = None
LLM = None


def store():
    return STORE or default_store()


def llm():
    return LLM or default_llm()


def faults_for(meta) -> list[str]:
    if not config.faults_enabled():
        return []
    return list((meta or {}).get("input", {}).get("fault_injection", []))


def _metric(**values):
    """CloudWatch Embedded Metric Format: printing this line creates the metrics."""
    import time
    if not os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return
    print(json.dumps({"_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{
        "Namespace": "DebateEngine", "Dimensions": [[]],
        "Metrics": [{"Name": k, "Unit": "Count"} for k in values]}]}, **values}))


# ------------------------------------------------------------------ API

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def _resp(code, body, ctype="application/json"):
    return {"statusCode": code, "headers": {"content-type": ctype, "cache-control": "no-store"},
            "body": body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)}


def validate_input(body) -> tuple[dict | None, list[str]]:
    """Input guardrail. Returns (clean_input, errors)."""
    if not isinstance(body, dict):
        return None, ["body must be a JSON object"]
    clean = {}
    for k, v in body.items():
        if isinstance(v, str):
            v = re.sub(r"\s+", " ", v).strip()
            if k == "context" and not v:
                continue
        clean[k] = v
    if "rounds_requested" in clean and isinstance(clean["rounds_requested"], str) and clean["rounds_requested"].isdigit():
        clean["rounds_requested"] = int(clean["rounds_requested"])
    if isinstance(clean.get("email"), str):
        clean["email"] = clean["email"].lower()
    errors = schema.validate(clean, "debateInput")
    q = clean.get("question")
    if isinstance(q, str) and len(re.findall(r"[A-Za-z]", q)) < 5:
        errors.append("question: must contain words")
    if isinstance(clean.get("email"), str) and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", clean["email"]):
        errors.append("email: not a valid address")
    if clean.get("fault_injection") and not config.faults_enabled():
        clean.pop("fault_injection")  # silently ignored unless the stack enables faults
    return (None, errors) if errors else (clean, [])


def _start_execution(debate_id, cap, starter=None):
    if starter:
        return starter(debate_id, cap)
    import boto3
    boto3.client("stepfunctions").start_execution(
        stateMachineArn=os.environ["STATE_MACHINE_ARN"], name=debate_id,
        input=json.dumps({"debate_id": debate_id, "cap": cap}))


def create_debate(body, starter=None) -> tuple[int, dict]:
    clean, errors = validate_input(body)
    if errors:
        return 400, {"errors": errors}
    debate_id = str(uuid.uuid4())
    s = store()
    s.update_meta(debate_id, status="QUEUED", cap=clean["rounds_requested"], input=clean,
                  created_at=now_iso(), email_status="PENDING", current_round=0)
    s.audit(debate_id, "start", "API", "DEBATE_CREATED",
            {"rounds_requested": clean["rounds_requested"], "faults": clean.get("fault_injection", [])})
    _start_execution(debate_id, clean["rounds_requested"], starter)
    return 202, {"debate_id": debate_id, "status_url": f"/debates/{debate_id}"}


def debate_status(debate_id) -> tuple[int, dict]:
    s = store()
    meta = s.meta(debate_id)
    if not meta or "cap" not in meta:
        return 404, {"error": "debate not found"}
    out = {k: meta.get(k) for k in ("status", "cap", "current_round", "current_turn", "outcome",
                                    "email_status", "error", "created_at", "completed_at")}
    out["debate_id"] = debate_id
    out["turns_done"] = len(s.query(debate_id, "TURN#"))
    out["turns_total"] = int(meta["cap"]) * config.TURNS_PER_ROUND
    rec = s.get(debate_id, "RECORD")
    if rec:
        out["record"] = rec
    return 200, out


def api_handler(event, context=None):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    try:
        if method == "GET" and path in ("/", "/index.html"):
            return _resp(200, _index_html(), "text/html; charset=utf-8")
        if method == "GET" and path == "/config":
            return _resp(200, {"faults_enabled": config.faults_enabled(), "min_rounds": config.MIN_ROUNDS,
                               "max_rounds": config.HARD_MAX_ROUNDS,
                               "fault_points": schema.record_schema()["$defs"]["faultPoint"]["enum"]})
        if method == "POST" and path == "/debates":
            try:
                body = json.loads(event.get("body") or "")
            except ValueError:
                return _resp(400, {"errors": ["body is not valid JSON"]})
            return _resp(*create_debate(body))
        m = re.fullmatch(r"/debates/([^/]+)(/audit|/validate)?", path)
        if method == "GET" and m:
            debate_id, sub = m.group(1), m.group(2)
            if not _UUID.match(debate_id):
                return _resp(404, {"error": "debate not found"})
            if sub == "/audit":
                return _resp(200, {"debate_id": debate_id, "events": store().audit_log(debate_id)})
            if sub == "/validate":
                rec = store().get(debate_id, "RECORD")
                if not rec:
                    return _resp(404, {"error": "no record yet"})
                return _resp(200, schema.validate_record(rec) | {"schema_version": rec.get("schema_version")})
            return _resp(*debate_status(debate_id))
        return _resp(404, {"error": "not found"})
    except Exception as e:  # no unlogged crash
        print(json.dumps({"level": "ERROR", "path": path, "error": repr(e)}))
        return _resp(500, {"error": "internal error"})


def _index_html():
    here = Path(__file__).resolve().parent
    for p in (here / "web" / "index.html", here.parent.parent / "web" / "index.html"):
        if p.exists():
            return p.read_text()
    return "<h1>index.html missing</h1>"


# ------------------------------------------------------------------ Step Functions tasks

def _turn(event, side):
    debate_id, round_no = event["debate_id"], int(event["round"])
    s = store()
    meta = s.meta(debate_id)
    faults = faults_for(meta)
    if "transient_error" in faults and side == "PRO" and round_no == 1 and not meta.get("transient_fired"):
        s.update_meta(debate_id, transient_fired=True)
        s.audit(debate_id, "turn", side, "FAULT_INJECTED", {"fault": "transient_error", "turn_id": "R1-PRO",
                                                             "expect": "Step Functions Retry"})
        raise TransientError("injected transient fault")
    t = agents.run_turn(debate_id, round_no, side, s, llm(), faults)
    return {"turn_id": t["turn_id"], "output_status": t["output_status"]}


def pro_handler(event, context=None):
    return _turn(event, "PRO")


def con_handler(event, context=None):
    return _turn(event, "CON")


def judge_handler(event, context=None):
    debate_id, mode = event["debate_id"], event["mode"]
    s = store()
    faults = faults_for(s.meta(debate_id))
    if mode == "score":
        scores = judge.score_round(debate_id, int(event["round"]), s, llm(), faults)
        return {"round": int(event["round"]), "totals": [x["total"] for x in scores]}
    if mode == "bias":
        bc = judge.bias_check(debate_id, s, llm())
        return {"flagged": bc["flagged"], "action": bc["action"]}
    if mode == "verdict":
        v = judge.verdict(debate_id, s, llm(), faults)
        return {"outcome": v["outcome"]}
    raise PermanentError(f"unknown judge mode {mode}")


def emit_handler(event, context=None):
    rec = record.emit_decision_record(event["debate_id"], store())
    a = rec["audit_summary"]
    _metric(DebatesCompleted=1, RoundsExecuted=len(rec["rounds"]),
            RoundCapExceeded=int(len(rec["rounds"]) > rec["limits"]["max_rounds"]),
            LookupFailures=a["evidence_errors"] + a["evidence_not_found"], OutputRepairs=a["output_repairs"],
            Fallbacks=a["fallbacks_used"], BiasFlagged=int(rec["bias_check"]["flagged"]))
    return {"status": rec["status"], "sha256": rec["integrity"]["record_sha256"]}


def notify_handler(event, context=None):
    debate_id = event["debate_id"]
    s = store()
    rec = s.get(debate_id, "RECORD")
    sender = os.environ.get("SENDER_EMAIL", "")
    if not sender:
        s.update_meta(debate_id, email_status="SKIPPED")
        s.audit(debate_id, "notify", "SES", "EMAIL_SKIPPED", {"reason": "no SENDER_EMAIL configured"})
        return {"email_status": "SKIPPED"}
    try:
        if "ses_email" in faults_for(s.meta(debate_id)):
            raise RuntimeError("injected fault: SES unavailable")
        msg_id = send_email(sender, rec)
        s.update_meta(debate_id, email_status="SENT")
        s.audit(debate_id, "notify", "SES", "EMAIL_SENT", {"message_id": msg_id})
        return {"email_status": "SENT"}
    except Exception as e:
        s.update_meta(debate_id, email_status="FAILED", email_error=str(e)[:300])
        s.audit(debate_id, "notify", "SES", "EMAIL_FAILED", {"error": str(e)[:300]})
        raise


def send_email(sender, rec):
    import boto3
    from email.mime.application import MIMEApplication
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    v = rec["verdict"]
    msg = MIMEMultipart()
    msg["Subject"] = f"Decision record: {v['outcome']} | {rec['input']['question'][:70]}"
    msg["From"] = sender
    msg["To"] = rec["input"]["email"]
    reasons = "\n".join(f"  - {r['reason']} ({', '.join(r['turn_ids'])})" for r in v["losing_side_reasons"])
    body = (f"Question: {rec['input']['question']}\n\nOutcome: {v['outcome']}  (PRO {v['pro_total']} vs CON "
            f"{v['con_total']}, margin {v['margin_pct']}%)\nRule: {v['decision_rule']}\n\nDecision: {v['decision']}\n\n"
            f"Rationale: {v['rationale']}\n\nWhy {v['losing_side']} lost:\n{reasons}\n\n"
            f"Rounds: {len(rec['rounds'])} of {rec['limits']['max_rounds']} · Status: {rec['status']}\n"
            f"Bias check: {rec['bias_check']['note']}\n\nThe full decision record is attached "
            f"(SHA-256 {rec['integrity']['record_sha256']}).\nDebate id: {rec['debate_id']}\n")
    msg.attach(MIMEText(body, "plain", "utf-8"))
    att = MIMEApplication(json.dumps(rec, indent=2, ensure_ascii=False).encode("utf-8"), _subtype="json")
    att.add_header("Content-Disposition", "attachment", filename=f"decision-record-{rec['debate_id'][:8]}.json")
    msg.attach(att)
    r = boto3.client("ses").send_raw_email(Source=sender, Destinations=[rec["input"]["email"]],
                                           RawMessage={"Data": msg.as_string()})
    return r["MessageId"]


def mark_failed_handler(event, context=None):
    debate_id = event["debate_id"]
    err = event.get("error") or {}
    s = store()
    info = {"error": str(err.get("Error", "Unknown"))[:200], "cause": str(err.get("Cause", ""))[:1000]}
    s.update_meta(debate_id, status="FAILED", error=info, completed_at=now_iso())
    s.audit(debate_id, "mark_failed", "STEP_FUNCTIONS", "DEBATE_FAILED", info)
    _metric(DebatesFailed=1)
    return info
