"""Save a deployed debate's record + audit log for submission.

  .venv/bin/python scripts/export_submission.py <debate_id>   -> submission/decision-record.json, audit-log.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from remote import api_url, call  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
did = sys.argv[1]
base = api_url()
_, s = call(f"{base}/debates/{did}")
_, a = call(f"{base}/debates/{did}/audit")
_, v = call(f"{base}/debates/{did}/validate")
if not s.get("record"):
    sys.exit(f"no record for {did}: {s.get('status')}")
(ROOT / "submission" / "decision-record.json").write_text(json.dumps(s["record"], indent=2, ensure_ascii=False))
(ROOT / "submission" / "audit-log.json").write_text(json.dumps(a, indent=2, ensure_ascii=False))
(ROOT / "submission" / "validation.json").write_text(json.dumps(v, indent=2))
print("saved; valid =", v.get("valid"), "; audit events =", len(a["events"]))
