"""lookup_evidence: keyword search over the mock corpus.

Contract: never raises. Every failure becomes a normal evidenceResult with status
NO_EVIDENCE_FOUND, LOOKUP_ERROR or LOOKUP_LIMIT_REACHED and the message "no evidence found".
"""
import functools
import json
import re
from pathlib import Path

from . import config

NO_EVIDENCE = "no evidence found"
_HERE = Path(__file__).resolve().parent
_CANDIDATES = [_HERE / "data" / "evidence_corpus.json", _HERE.parent.parent / "data" / "evidence_corpus.json"]
_STOP = set("""a an and are as at be been but by can do does for from has have how if in into is it its
of on or our should so than that the their them then there these they this to too was we were what when
which who will with would not no more less most very just also any all""".split())


class CorpusUnavailable(Exception):
    pass


@functools.lru_cache(maxsize=1)
def corpus() -> list[dict]:
    for p in _CANDIDATES:
        if p.exists():
            return json.loads(p.read_text())["items"]
    raise CorpusUnavailable("evidence corpus file missing")


_SYN = {"smartphone": "phone", "smartphones": "phone", "mobile": "phone", "mobiles": "phone", "cellphone": "phone",
        "pupils": "students", "pupil": "students", "kids": "children", "child": "children", "teens": "teenagers",
        "wfh": "remote", "telework": "remote", "atomic": "nuclear", "buses": "public", "bus": "public"}


def _tokens(text: str) -> set[str]:
    words = [_SYN.get(w, w) for w in re.findall(r"[a-z]+", text.lower())]
    out = set()
    for w in words:
        if w in _STOP or len(w) < 3:
            continue
        out.add(w)
        if w.endswith("s") and len(w) > 4:
            out.add(w[:-1])  # phones -> phone
    return out


def search(claim: str, k: int = config.MAX_EVIDENCE_ITEMS) -> list[dict]:
    q = _tokens(claim)
    scored = []
    for it in corpus():
        kw = set(it["keywords"])
        body = _tokens(it["summary"]) | _tokens(it["topic"])
        score = 2 * len(q & kw) + len(q & (body - kw))
        if q & kw and len(q & (kw | body)) >= 2:
            scored.append((score, it["evidence_id"], it))
    scored.sort(key=lambda x: (-x[0], x[1]))  # deterministic order
    return [{"evidence_id": it["evidence_id"], "summary": it["summary"], "source": it["source"],
             "stance": it["stance"]} for _, _, it in scored[:k]]


def lookup_evidence(claim: str, lookup_id: str, *, turn_count: int, debate_count: int,
                    inject_fault: bool = False) -> dict:
    """turn_count / debate_count = lookups already made in this turn / debate."""
    claim = (claim or "").strip()[:300] or "(empty claim)"
    base = {"lookup_id": lookup_id, "claim": claim, "items": []}
    if turn_count >= config.MAX_LOOKUPS_PER_TURN or debate_count >= config.MAX_LOOKUPS_TOTAL:
        which = "per-turn" if turn_count >= config.MAX_LOOKUPS_PER_TURN else "per-debate"
        return base | {"status": "LOOKUP_LIMIT_REACHED",
                       "message": f"{NO_EVIDENCE}: {which} lookup limit reached"}
    try:
        if inject_fault:
            raise CorpusUnavailable("injected fault: evidence service unavailable")
        items = search(claim)
    except Exception as e:  # error recovery: degrade, never crash the turn
        return base | {"status": "LOOKUP_ERROR", "message": f"{NO_EVIDENCE} (lookup failed: {str(e)[:200]})"}
    if not items:
        return base | {"status": "NO_EVIDENCE_FOUND", "message": NO_EVIDENCE}
    return base | {"status": "FOUND", "items": items}
