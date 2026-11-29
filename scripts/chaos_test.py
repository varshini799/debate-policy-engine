"""Chaos test against the DEPLOYED stack: one debate per fault point (+ one with all faults).
Asserts, for each: debate finishes, record validates on the server, rounds == requested.

  .venv/bin/python scripts/chaos_test.py you@verified.example   -> eval/results/chaos-<ts>.json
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


def one(base, email, faults):
    did = start(base, {"question": "Should cities make public transport free?", "rounds_requested": 3,
                       "email": email, "fault_injection": faults})
    s = wait(base, did)
    rec = s.get("record") or {}
    _, v = call(f"{base}/debates/{did}/validate") if rec else (0, {"valid": False})
    ok = bool(rec) and v.get("valid") and len(rec["rounds"]) == 3 and rec["audit_summary"]["faults_injected"] == sorted(faults)
    return {"faults": faults, "debate_id": did, "status": s.get("status"), "email_status": s.get("email_status"),
            "rounds": len(rec.get("rounds", [])), "valid": v.get("valid"), "pass": bool(ok)}


def main():
    email = sys.argv[1]
    base = api_url()
    with ThreadPoolExecutor(max_workers=len(FAULTS)) as pool:
        rows = list(pool.map(lambda f: one(base, email, f), FAULTS))
    for r in rows:
        print(f"{'PASS' if r['pass'] else 'FAIL'}  {'+'.join(r['faults']):70s} {r['status']:9s} rounds={r['rounds']} "
              f"valid={r['valid']} email={r['email_status']}")
    ok = all(r["pass"] for r in rows)
    out = ROOT / "eval" / "results" / f"chaos-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"pass": ok, "runs": rows}, indent=2))
    print("OVERALL", "PASS" if ok else "FAIL", "->", out.relative_to(ROOT))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
