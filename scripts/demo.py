"""Presenter tool for the DEPLOYED stack (fault injection is deliberately not on the user page).

  # start a debate and print its page link (add --faults to force failures, --wait to wait for it)
  .venv/bin/python scripts/demo.py start "Should cities make public transport free?" --email you@verified.com
  .venv/bin/python scripts/demo.py start "..." --email ... --faults lookup_evidence
  .venv/bin/python scripts/demo.py start "..." --email ... --wait --save      # also writes good.json + audit.json

  # validate any decision-record file (schema + cross-checks + hash)
  .venv/bin/python scripts/demo.py validate good.json

Fault points: lookup_evidence, agent_output, score_argument, judge_output, transient_error, ses_email
"""
import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ------------------------------------------------------------------ HTTP client for the deployed API

STACK = "DebatePolicyEngineStack"


def api_url():
    out = subprocess.run(["aws", "cloudformation", "describe-stacks", "--region", "us-east-1", "--stack-name", STACK,
                          "--query", "Stacks[0].Outputs[?OutputKey=='Url'].OutputValue", "--output", "text"],
                         capture_output=True, text=True, check=True).stdout.strip()
    return out.rstrip("/")


def call(url, method="GET", body=None, tries=6):
    """GET/POST JSON. Network errors (DNS, timeouts) are retried; only GETs are retried after a send."""
    for attempt in range(tries):
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (502, 503, 504) and method == "GET" and attempt < tries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            return e.code, json.loads(e.read() or b"{}")
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == tries - 1 or (method != "GET" and attempt > 0):
                raise
            time.sleep(2 * (attempt + 1))


def start(base, body):
    code, out = call(f"{base}/debates", "POST", body)
    if code != 202:
        raise RuntimeError(f"start failed {code}: {out}")
    return out["debate_id"]


def wait(base, debate_id, timeout=3600, every=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        code, s = call(f"{base}/debates/{debate_id}")
        if s.get("status") in ("COMPLETED", "DEGRADED", "FAILED") and (s.get("record") or s["status"] == "FAILED"):
            if s.get("email_status") == "PENDING" and time.time() - t0 < timeout:
                time.sleep(every)
                code, s = call(f"{base}/debates/{debate_id}")
            return s
        time.sleep(every)
    raise TimeoutError(debate_id)


# ------------------------------------------------------------------ commands

def cmd_start(a):
    base = api_url()
    body = {"question": a.question, "rounds_requested": a.rounds, "email": a.email}
    if a.context:
        body["context"] = a.context
    if a.faults:
        body["fault_injection"] = a.faults
    did = start(base, body)
    print("debate id :", did)
    print("open page :", f"{base}/?id={did}")
    print("audit log :", f"{base}/debates/{did}/audit")
    print("validate  :", f"{base}/debates/{did}/validate")
    if not a.wait:
        return 0
    s = wait(base, did)
    rec = s.get("record")
    if not rec:
        print(f"status {s.get('status')}: {s.get('error')}")
        return 1
    v = rec["verdict"]
    _, validation = call(f"{base}/debates/{did}/validate")
    print(f"\n{len(rec['rounds'])} of {rec['limits']['max_rounds']} rounds · {v['outcome']} · PRO {v['pro_total']} vs "
          f"CON {v['con_total']} · status {rec['status']} · faults {rec['audit_summary']['faults_injected']}")
    print("validation:", json.dumps(validation))
    if a.save:
        _, audit = call(f"{base}/debates/{did}/audit")
        (ROOT / "good.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False))
        (ROOT / "audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False))
        print("saved good.json and audit.json")
    return 0


def cmd_validate(a):
    sys.path.insert(0, str(ROOT / "lambda"))
    import guardrails
    ok = True
    for p in a.files:
        res = guardrails.validate_record(json.loads(Path(p).read_text()))
        ok &= res["valid"]
        print(f"{'VALID  ' if res['valid'] else 'INVALID'} {p}")
        for e in res["schema_errors"] + res["cross_check_errors"]:
            print("   -", e)
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="start a debate on the deployed stack")
    s.add_argument("question")
    s.add_argument("--email", required=True)
    s.add_argument("--rounds", type=int, default=3)
    s.add_argument("--context", default="")
    s.add_argument("--faults", nargs="*", default=[])
    s.add_argument("--wait", action="store_true", help="wait for the result and print the validation")
    s.add_argument("--save", action="store_true", help="with --wait: save good.json + audit.json")
    v = sub.add_parser("validate", help="validate decision-record files")
    v.add_argument("files", nargs="+")
    a = p.parse_args()
    return cmd_start(a) if a.cmd == "start" else cmd_validate(a)


if __name__ == "__main__":
    sys.exit(main())
