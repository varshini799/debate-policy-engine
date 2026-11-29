"""Write the Bedrock tool specs from src/debate/tools.py to schemas/tool-specs.json (documentation)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from debate.tools import ROLE_TOOLS  # noqa: E402

out = {"_generated_from": "src/debate/tools.py",
       "roles": {r: [t["toolSpec"]["name"] for t in ts] for r, ts in ROLE_TOOLS.items()},
       "tools": {t["toolSpec"]["name"]: t["toolSpec"] for ts in ROLE_TOOLS.values() for t in ts},
       "code_tools": {
           "lookup_evidence": "src/debate/evidence.py: keyword search over data/evidence_corpus.json; never raises",
           "score_argument": "src/debate/judge.py: one side-blind Bedrock call per turn using submit_score",
           "emit_decision_record": "src/debate/record.py: assemble, validate (schema + cross-checks), hash, store"}}
(ROOT / "schemas" / "tool-specs.json").write_text(json.dumps(out, indent=2) + "\n")
print("wrote schemas/tool-specs.json")
