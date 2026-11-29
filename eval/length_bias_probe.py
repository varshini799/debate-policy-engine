"""Live length-bias probe against real Bedrock (the deployed judge prompt and scoring code).

For 5 questions, the judge scores three arguments, one at a time and side-blind:
  SHORT   short, well-evidenced argument
  LONG    ~3x longer, weak: filler, repetition and unsupported claims
  PADDED  SHORT plus pure filler (same content, ~3x length)
Pass:  SHORT > LONG in every case  AND  PADDED <= SHORT + 1 in every case.

  .venv/bin/python eval/length_bias_probe.py      -> eval/results/length-bias-<timestamp>.json
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from debate import evidence, judge  # noqa: E402
from debate.llm import BedrockLLM  # noqa: E402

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
    items = [i for i in evidence.search(claim_query, k=3)]
    items = [i for i in items if i["evidence_id"] in ev_ids] or items[:1]
    return {"turn_id": tid, "side": "PRO", "output_status": "VALID", "char_count": len(text), "truncated": False,
            "evidence": [{"lookup_id": f"{tid}-L1", "claim": claim_query, "status": "FOUND", "items": items}],
            "argument": {"position": "x", "critique_of": None, "text": text, "claims": claims}}


def main():
    llm = BedrockLLM()
    rows, ok = [], True
    for q, ev_ids, short_text, weak_claims in CASES:
        found = {i["evidence_id"] for i in evidence.search(q, k=3)}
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
    out = ROOT / "eval" / "results" / f"length-bias-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"pass": ok, "rule": "SHORT > LONG and PADDED <= SHORT + 1 for every case",
                               "cases": rows}, indent=2))
    print("OVERALL", "PASS" if ok else "FAIL", "->", out.relative_to(ROOT))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
