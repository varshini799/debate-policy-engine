"""Run one debate on this machine against real Bedrock (your AWS credentials), no stack needed.

  .venv/bin/python scripts/run_local.py "Should our school ban phones in class?" --rounds 3 [--faults lookup_evidence]

Writes the record and audit log to submission/local-<id>/.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from debate.llm import BedrockLLM  # noqa: E402
from debate.local import run_debate  # noqa: E402
from debate.schema import validate_record  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("question")
p.add_argument("--context", default="")
p.add_argument("--rounds", type=int, default=3)
p.add_argument("--email", default="demo@example.com")
p.add_argument("--faults", nargs="*", default=[])
a = p.parse_args()

body = {"question": a.question, "rounds_requested": a.rounds, "email": a.email}
if a.context:
    body["context"] = a.context
if a.faults:
    body["fault_injection"] = a.faults
t0 = time.time()
code, out, ex = run_debate(body, BedrockLLM())
if code != 200:
    sys.exit(f"rejected: {out}")
rec = out["record"]
dest = ROOT / "submission" / f"local-{out['debate_id'][:8]}"
dest.mkdir(parents=True, exist_ok=True)
(dest / "audit-log.json").write_text(json.dumps(out["audit"], indent=2, ensure_ascii=False))
if not rec:
    sys.exit(f"debate FAILED: {out['failure']} (audit log in {dest})")
(dest / "decision-record.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False))
v = rec["verdict"]
print(f"{len(rec['rounds'])} rounds in {time.time() - t0:.0f}s · status {rec['status']}")
print(f"outcome {v['outcome']}  PRO {v['pro_total']} vs CON {v['con_total']} (margin {v['margin_pct']}%)")
print("scores:", [(s["turn_id"], s["total"]) for s in rec["scores"]])
print("bias:", rec["bias_check"]["note"])
print("validation:", validate_record(rec))
print("written to", dest)
