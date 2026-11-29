"""Presenter tool for the DEPLOYED stack (fault injection is deliberately not on the user-facing page).

  # start a debate and print its page link
  .venv/bin/python scripts/demo.py "Should cities make public transport free?" --email you@verified.com
  # with faults (lookup_evidence, agent_output, score_argument, judge_output, transient_error, ses_email)
  .venv/bin/python scripts/demo.py "..." --email ... --faults lookup_evidence
  # wait for the result, print the validation, and save record + audit log to submission/
  .venv/bin/python scripts/demo.py "..." --email ... --wait --save
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from remote import api_url, call, start, wait  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

p = argparse.ArgumentParser()
p.add_argument("question")
p.add_argument("--email", required=True)
p.add_argument("--rounds", type=int, default=3)
p.add_argument("--context", default="")
p.add_argument("--faults", nargs="*", default=[])
p.add_argument("--wait", action="store_true", help="wait for the result and print the validation")
p.add_argument("--save", action="store_true", help="with --wait: save to submission/decision-record.json + audit-log.json")
a = p.parse_args()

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
    sys.exit(0)

s = wait(base, did)
rec = s.get("record")
if not rec:
    sys.exit(f"status {s.get('status')}: {s.get('error')}")
v = rec["verdict"]
_, validation = call(f"{base}/debates/{did}/validate")
print(f"\n{len(rec['rounds'])} of {rec['limits']['max_rounds']} rounds · {v['outcome']} · PRO {v['pro_total']} vs CON "
      f"{v['con_total']} · status {rec['status']} · faults {rec['audit_summary']['faults_injected']}")
print("validation:", json.dumps(validation))
if a.save:
    _, audit = call(f"{base}/debates/{did}/audit")
    (ROOT / "submission" / "decision-record.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False))
    (ROOT / "submission" / "audit-log.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False))
    print("saved submission/decision-record.json and submission/audit-log.json")
