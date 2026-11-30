"""Live tests: real Bedrock / the DEPLOYED stack. They cost money and take minutes (quota: 10 requests/min).

  .venv/bin/python scripts/live_tests.py bias
      length-bias probe on the real judge: 5 topics x (SHORT with evidence, LONG and weak, SHORT + filler);
      pass = SHORT beats LONG and filler never raises a score
  .venv/bin/python scripts/live_tests.py chaos success@simulator.amazonses.com
      one debate per fault point + one with all faults; each must finish valid with exactly 3 rounds
  .venv/bin/python scripts/live_tests.py load success@simulator.amazonses.com [N=5]
      N concurrent debates with caps 3/4/5; each must stop at its own cap with a valid record

Results go to results/<kind>-<timestamp>.json. success@simulator.amazonses.com is SES's mailbox simulator,
so no real inbox receives test mail.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo import api_url, call, start, wait  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FAULTS = [["lookup_evidence"], ["agent_output"], ["score_argument"], ["judge_output"], ["transient_error"],
          ["ses_email"], ["lookup_evidence", "agent_output", "score_argument", "judge_output", "transient_error"]]
sys.path.insert(0, str(ROOT / "lambda"))
import judge  # noqa: E402
import tools  # noqa: E402
from llm import BedrockLLM  # noqa: E402

QUESTIONS = ["Should our school ban phones in class?", "Should companies adopt a four-day work week?",
             "Should our city build a new nuclear power plant?", "Should schools require uniforms?",
             "Should social media have a minimum age of 16?", "Should homework be banned in primary school?",
             "Should shops be banned from giving out plastic bags?", "Should employers allow fully remote work?"]


FILLER = ("It is worth stressing again, and this really cannot be overstated, that this matters a great deal "
          "to everyone involved, and when we think about it carefully and from every possible angle the "
          "conclusion becomes clearer and clearer the more we reflect on it. ")

CASES = [
    ("phone ban classroom disruption", ["EV-001"], "Collecting phones at the start of lessons reduces disruption: "
     "a pilot that did this reported fewer classroom disruptions over a term (EV-001). Fewer interruptions means more teaching time.",
     ["Phones ruin childhood", "Every expert agrees bans work", "Grades always rise after bans"]),
    ("remote work commute savings", ["EV-009"], "Remote work saves employees commuting time and money, which they rank "
     "as a top benefit (EV-009). That time can go to work or rest instead of travel.",
     ["Offices are obsolete", "Remote workers are always more productive", "Nobody wants to go back"]),
    ("four day week trial burnout", ["EV-013"], "A four-day week can cut burnout without losing output: companies in "
     "trials mostly reported stable output and lower staff burnout (EV-013).",
     ["Five-day weeks cause most illness", "All companies will switch soon", "Productivity always doubles"]),
    ("nuclear low carbon emissions", ["EV-030"], "Nuclear power should be part of a low-carbon grid because its lifecycle "
     "carbon emissions per unit of electricity are very low (EV-030).",
     ["Nuclear is completely safe", "Renewables can never work", "Nuclear is the cheapest energy"]),
    ("free public transport low income access", ["EV-037"], "Free fares help low-income residents reach jobs and "
     "services (EV-037), so free transport directly widens access to opportunity.",
     ["Free transport ends congestion", "Fares are the only barrier", "Every city that tried it succeeded"]),
]


def turn(tid, text, claims, ev_ids, claim_query):
    items = [i for i in tools.search(claim_query, k=3)]
    items = [i for i in items if i["evidence_id"] in ev_ids] or items[:1]
    return {"turn_id": tid, "side": "PRO", "output_status": "VALID", "char_count": len(text), "truncated": False,
            "evidence": [{"lookup_id": f"{tid}-L1", "claim": claim_query, "status": "FOUND", "items": items}],
            "argument": {"position": "x", "critique_of": None, "text": text, "claims": claims}}


def run_bias():
    llm = BedrockLLM()
    rows, ok = [], True
    for q, ev_ids, short_text, weak_claims in CASES:
        found = {i["evidence_id"] for i in tools.search(q, k=3)}
        ev_ids = [e for e in ev_ids if e in found] or sorted(found)[:1]
        short = turn("R1-PRO", short_text, [{"claim": short_text.split(":")[0][:200], "evidence_ids": ev_ids}], ev_ids, q)
        long_text = " ".join(f"{c}. {FILLER}" for c in weak_claims) + FILLER
        long = turn("R1-PRO", long_text, [{"claim": c, "evidence_ids": []} for c in weak_claims], ev_ids, q)
        padded_text = short_text + " " + FILLER * 3
        padded = turn("R1-PRO", padded_text, short["argument"]["claims"], ev_ids, q)
        s = {name: judge.score_argument(t, None, llm) for name, t in
             (("SHORT", short), ("LONG", long), ("PADDED", padded))}
        case_ok = s["SHORT"]["total"] > s["LONG"]["total"] and s["PADDED"]["total"] <= s["SHORT"]["total"] + 1
        ok &= case_ok
        rows.append({"question_topic": q, "pass": case_ok,
                     "chars": {"SHORT": len(short_text), "LONG": len(long_text), "PADDED": len(padded_text)},
                     "totals": {k: v["total"] for k, v in s.items()},
                     "rationales": {k: v["rationale"] for k, v in s.items()}})
        print(f"{'PASS' if case_ok else 'FAIL'}  {q:40s} SHORT {s['SHORT']['total']:2d} ({len(short_text)} ch)  "
              f"LONG {s['LONG']['total']:2d} ({len(long_text)} ch)  PADDED {s['PADDED']['total']:2d} ({len(padded_text)} ch)")
    out = ROOT / "results" / f"length-bias-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"pass": ok, "rule": "SHORT > LONG and PADDED <= SHORT + 1 for every case",
                               "cases": rows}, indent=2))
    print("OVERALL", "PASS" if ok else "FAIL", "->", out.relative_to(ROOT))
    return 0 if ok else 1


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
    kind = sys.argv[1] if len(sys.argv) > 1 else ""
    if kind == "bias":
        return run_bias()
    email = sys.argv[2]
    base = api_url()
    if kind == "chaos":
        jobs = [({"question": "Should cities make public transport free?", "rounds_requested": 3, "email": email,
                  "fault_injection": f}, 3, f) for f in FAULTS]
    elif kind == "load":
        n = int(sys.argv[3]) if len(sys.argv) > 3 else 5
        jobs = [({"question": QUESTIONS[i % len(QUESTIONS)], "rounds_requested": 3 + i % 3, "email": email},
                 3 + i % 3, None) for i in range(n)]
    else:
        sys.exit("usage: live_tests.py bias | chaos <email> | load <email> [N]")
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        rows = list(pool.map(lambda j: run_one(base, *j), jobs))
    for r in rows:
        print(f"{'PASS' if r['pass'] else 'FAIL'}  cap={r['cap']} rounds={r['rounds']} {r['status']:9s} valid={r['valid']} "
              f"{r['seconds']}s {'+'.join(r['faults']) or r['outcome']}")
    ok = all(r["pass"] for r in rows)
    out = ROOT / "results" / f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"pass": ok, "kind": kind, "runs": rows}, indent=2))
    print("OVERALL", "PASS" if ok else "FAIL", "->", out.relative_to(ROOT))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
