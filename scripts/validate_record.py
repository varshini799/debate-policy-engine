"""Validate any decision-record JSON file against the schema + cross-checks.

  .venv/bin/python scripts/validate_record.py submission/decision-record.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from debate.schema import validate_record  # noqa: E402

ok = True
for p in sys.argv[1:]:
    res = validate_record(json.loads(Path(p).read_text()))
    ok &= res["valid"]
    print(f"{'VALID  ' if res['valid'] else 'INVALID'} {p}")
    for e in res["schema_errors"] + res["cross_check_errors"]:
        print("   -", e)
sys.exit(0 if ok else 1)
