import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("FAULTS_ENABLED", "true")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

import pytest  # noqa: E402

from debate.local import run_debate  # noqa: E402
from fakes import FakeLLM  # noqa: E402

QUESTION = "Should our school ban phones in class?"


def body(rounds=3, faults=None, **kw):
    b = {"question": QUESTION, "context": "Secondary school, ages 11-16.", "rounds_requested": rounds,
         "email": "student@example.com"}
    if faults:
        b["fault_injection"] = faults
    return b | kw


@pytest.fixture
def run():
    """run(rounds=3, faults=None, llm=None, **body_overrides) -> (out, execution)"""
    def _run(rounds=3, faults=None, llm=None, **kw):
        code, out, ex = run_debate(body(rounds, faults, **kw), llm or FakeLLM())
        assert code == 200, out
        return out, ex
    return _run
