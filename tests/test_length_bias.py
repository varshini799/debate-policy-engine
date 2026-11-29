"""R1 / invariant I3: a long argument does not win because it is long."""
from debate import config, judge, schema
from fakes import FakeLLM, length_scorer


def test_judge_cannot_see_which_side_wrote_the_argument(run):
    llm = FakeLLM()
    run(llm=llm)
    score_msgs = [c["messages"][0]["content"][0]["text"] for c in llm.calls if "score ONE argument" in c["system"]]
    assert len(score_msgs) == 6
    for m in score_msgs:
        assert "PRO" not in m and "CON" not in m


def test_rubric_gives_no_credit_for_length():
    from debate import prompts
    assert "length earns nothing" in prompts.JUDGE_SCORE.lower()
    assert "short argument with one well-supported point should outscore" in prompts.JUDGE_SCORE


def test_length_biased_judge_is_caught_and_corrected(run):
    """A deliberately length-biased judge + a padded PRO side: the guard flags it, rescores PRO at
    the shorter side's length, and the verdict uses the corrected totals."""
    out, _ = run(llm=FakeLLM(scorer=length_scorer, text_len={"PRO": 2400, "CON": 500}))
    rec = out["record"]
    bc = rec["bias_check"]
    assert bc["longer_side"] == "PRO" and bc["length_ratio"] >= config.BIAS_LENGTH_RATIO
    assert bc["flagged"] and bc["action"] == "RESCORED_EQUAL_LENGTH"
    raw_pro = sum(s["total"] for s in rec["scores"] if s["side"] == "PRO")
    assert bc["rescored_totals"]["pro_total"] < raw_pro
    assert rec["verdict"]["pro_total"] == bc["rescored_totals"]["pro_total"]
    assert bc["rescored_totals"]["winner_changed"]
    assert rec["verdict"]["outcome"] != "PRO"     # the long side no longer wins
    assert schema.validate_record(rec)["valid"]
    assert len(out["store"].query(out["debate_id"], "RESCORE#")) == 3


def test_long_side_with_equal_evidence_does_not_win(run):
    """Same evidence, PRO 5x longer, fair judge: no flag needed and PRO does not win on length."""
    rec = run(llm=FakeLLM(text_len={"PRO": 2400, "CON": 480}))[0]["record"]
    assert rec["bias_check"]["longer_side"] == "PRO" and rec["bias_check"]["length_ratio"] >= 4
    assert not rec["bias_check"]["flagged"]
    assert rec["verdict"]["outcome"] != "PRO"


def test_short_well_evidenced_side_beats_long_unsupported_side(run):
    """PRO is long but cites nothing (its lookups fail); CON is short and cites evidence."""
    llm = FakeLLM(text_len={"PRO": 2400, "CON": 400},
                  lookup_claims={"PRO": "zebra quantum migration", "CON": "parents emergency contact phones"})
    rec = run(llm=llm)[0]["record"]
    assert rec["verdict"]["outcome"] == "CON" and rec["verdict"]["losing_side"] == "PRO"


def test_bias_flag_rule():
    s = lambda side, tot: {"side": side, "total": tot}
    scores = [s("PRO", 25), s("CON", 10)]
    assert judge.is_flagged(scores, "PRO", 2.0, 0.9)
    assert not judge.is_flagged(scores, "PRO", 1.2, 0.9)       # lengths similar
    assert not judge.is_flagged(scores, "PRO", 2.0, 0.3)       # length not driving score
    assert not judge.is_flagged(scores, "CON", 2.0, 0.9)       # longer side is losing
    assert not judge.is_flagged(scores, "PRO", 2.0, None)
