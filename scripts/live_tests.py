"""Live tests against the DEPLOYED stack (they cost Bedrock calls and take 10-20 minutes at 10 requests/min).

  .venv/bin/python scripts/live_tests.py chaos success@simulator.amazonses.com
      one debate per fault point + one with all faults; each must finish valid with exactly 3 rounds
  .venv/bin/python scripts/live_tests.py load success@simulator.amazonses.com [N=5]
      N concurrent debates with caps 3/4/5; each must stop at its own cap with a valid record

Results are written to eval/results/<kind>-<timestamp>.json. success@simulator.amazonses.com is SES's
mailbox simulator, so no real inbox receives test mail.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from remote import api_url, call, start, wait  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FAULTS = [["lookup_evidence"], ["agent_output"], ["score_argument"], ["judge_output"], ["transient_error"],
          ["ses_email"], ["lookup_evidence", "agent_output", "score_argument", "judge_output", "transient_error"]]
QUESTIONS = ["Should our school ban phones in class?", "Should companies adopt a four-day work week?",
             "Should our city build a new nuclear power plant?", "Should schools require uniforms?",
             "Should social media have a minimum age of 16?", "Should homework be banned in primary school?",
             "Should shops be banned from giving out plastic bags?", "Should employers allow fully remote work?"]


def run_one(base, body, expect_rounds, expect_faults=None):
    t0 = time.time()
    did = start(base, body)
    s = wait(base, did)
    rec = s.get("record") or {}
    valid = call(f"{base}/debates/{did}/validate")[1].get("valid") if rec else False
    ok = bool(rec) and valid and len(rec["rounds"]) == expect_rounds
    if expect_faults is not None:
        ok = ok and rec["audit_summary"]["faults_injected"] == sorted(expect_faults)
    return {"debate_id": did, "cap": expect_rounds, "faults": expect_faults or [], "status": s.get("status"),
            "rounds": len(rec.get("rounds", [])), "valid": valid, "email_status": s.get("email_status"),
            "outcome": rec.get("verdict", {}).get("outcome"), "seconds": round(time.time() - t0), "pass": bool(ok)}


def main():
    kind, email = sys.argv[1], sys.argv[2]
    base = api_url()
    if kind == "chaos":
        jobs = [({"question": "Should cities make public transport free?", "rounds_requested": 3, "email": email,
                  "fault_injection": f}, 3, f) for f in FAULTS]
    elif kind == "load":
        n = int(sys.argv[3]) if len(sys.argv) > 3 else 5
        jobs = [({"question": QUESTIONS[i % len(QUESTIONS)], "rounds_requested": 3 + i % 3, "email": email},
                 3 + i % 3, None) for i in range(n)]
    else:
        sys.exit("usage: live_tests.py chaos|load <email> [N]")
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        rows = list(pool.map(lambda j: run_one(base, *j), jobs))
    for r in rows:
        print(f"{'PASS' if r['pass'] else 'FAIL'}  cap={r['cap']} rounds={r['rounds']} {r['status']:9s} valid={r['valid']} "
              f"{r['seconds']}s {'+'.join(r['faults']) or r['outcome']}")
    ok = all(r["pass"] for r in rows)
    out = ROOT / "eval" / "results" / f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"pass": ok, "kind": kind, "runs": rows}, indent=2))
    print("OVERALL", "PASS" if ok else "FAIL", "->", out.relative_to(ROOT))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
