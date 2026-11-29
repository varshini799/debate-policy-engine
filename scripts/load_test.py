"""Load test against the DEPLOYED stack: N concurrent debates (default 5) with mixed round caps.
Asserts every debate stops at its own cap and its record validates.

  .venv/bin/python scripts/load_test.py you@verified.example [N]   -> eval/results/load-<ts>.json
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from remote import api_url, call, start, wait  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = ["Should our school ban phones in class?", "Should companies adopt a four-day work week?",
             "Should our city build a new nuclear power plant?", "Should schools require uniforms?",
             "Should social media have a minimum age of 16?", "Should homework be banned in primary school?",
             "Should shops be banned from giving out plastic bags?", "Should employers allow fully remote work?"]


def one(base, email, i):
    cap = 3 + i % 3
    t0 = time.time()
    did = start(base, {"question": QUESTIONS[i % len(QUESTIONS)], "rounds_requested": cap, "email": email})
    s = wait(base, did)
    rec = s.get("record") or {}
    _, v = call(f"{base}/debates/{did}/validate") if rec else (0, {"valid": False})
    return {"debate_id": did, "cap": cap, "rounds": len(rec.get("rounds", [])), "status": s.get("status"),
            "valid": v.get("valid"), "seconds": round(time.time() - t0), "outcome": rec.get("verdict", {}).get("outcome"),
            "pass": bool(rec) and v.get("valid") and len(rec["rounds"]) == cap}


def main():
    email, n = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5
    base = api_url()
    with ThreadPoolExecutor(max_workers=n) as pool:
        rows = list(pool.map(lambda i: one(base, email, i), range(n)))
    for r in rows:
        print(f"{'PASS' if r['pass'] else 'FAIL'}  cap={r['cap']} rounds={r['rounds']} {r['status']:9s} valid={r['valid']} "
              f"{r['seconds']}s {r['outcome']}")
    ok = all(r["pass"] for r in rows)
    out = ROOT / "eval" / "results" / f"load-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"pass": ok, "concurrent": n, "runs": rows}, indent=2))
    print("OVERALL", "PASS" if ok else "FAIL", "->", out.relative_to(ROOT))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
