"""Presenter tool: start a debate on the DEPLOYED stack, optionally with faults, and print the page link.
Fault injection is deliberately not in the user-facing page.

  .venv/bin/python scripts/demo.py "Should cities make public transport free?" --email you@verified.com
  .venv/bin/python scripts/demo.py "..." --email ... --faults lookup_evidence
  .venv/bin/python scripts/demo.py "..." --email ... --faults agent_output judge_output --wait

Fault points: lookup_evidence, agent_output, score_argument, judge_output, transient_error, ses_email
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from remote import api_url, call, start, wait  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("question")
p.add_argument("--email", required=True)
p.add_argument("--rounds", type=int, default=3)
p.add_argument("--context", default="")
p.add_argument("--faults", nargs="*", default=[])
p.add_argument("--wait", action="store_true", help="wait for the result and print the validation")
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
if a.wait:
    s = wait(base, did)
    rec = s.get("record")
    if not rec:
        sys.exit(f"status {s.get('status')}: {s.get('error')}")
    v = rec["verdict"]
    print(f"\n{len(rec['rounds'])} of {rec['limits']['max_rounds']} rounds · {v['outcome']} · PRO {v['pro_total']} vs CON "
          f"{v['con_total']} · status {rec['status']} · faults {rec['audit_summary']['faults_injected']}")
    print("validation:", json.dumps(call(f"{base}/debates/{did}/validate")[1]))
