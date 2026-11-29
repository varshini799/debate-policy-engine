"""Bonus (load): 5+ concurrent debates each stop on their own cap and produce valid, independent records."""
from concurrent.futures import ThreadPoolExecutor

from debate import handlers, schema
from debate.local import run_debate
from debate.store import MemoryStore
from conftest import body
from fakes import FakeLLM


def test_eight_concurrent_debates_stay_deterministic():
    store, llm = MemoryStore(), FakeLLM()
    caps = [3, 4, 5, 3, 4, 5, 3, 5]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda n: run_debate(body(n), llm, store=store), caps))
    ids = set()
    for n, (code, out, ex) in zip(caps, results):
        rec = out["record"]
        assert code == 200 and rec, out.get("failure")
        assert len(rec["rounds"]) == n and ex.history.count("ProTurn") == n
        assert schema.validate_record(rec)["valid"]
        assert all(t["turn_id"].startswith("R") for r in rec["rounds"] for t in r["turns"])
        ids.add(rec["debate_id"])
    assert len(ids) == len(caps)
    by_cap = {}
    for n, (_, out, _) in zip(caps, results):
        key = ([s["total"] for s in out["record"]["scores"]], out["record"]["verdict"]["outcome"])
        by_cap.setdefault(n, set()).add(str(key))
    assert all(len(v) == 1 for v in by_cap.values())  # same cap -> same scores and outcome
