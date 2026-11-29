import json, hashlib, copy, sys
from jsonschema import Draft202012Validator, FormatChecker
root = sys.argv[1]
schema = json.load(open(f"{root}/schemas/decision-record.schema.json"))
Draft202012Validator.check_schema(schema)

ev = {
 "EV-004": ("Pilot schools that collected phones at the door reported fewer classroom disruptions over one term.", "Mock corpus: education pilot summary", "supports"),
 "EV-011": ("Parents cite needing to reach children in emergencies as their main objection to bans.", "Mock corpus: parent survey", "opposes"),
 "EV-017": ("Studies of phone bans show small, mixed effects on average test scores.", "Mock corpus: research review", "neutral"),
 "EV-022": ("Lockable pouches cost schools money per student and need staff time to manage.", "Mock corpus: procurement note", "opposes"),
}
def item(e): s,src,st = ev[e]; return {"evidence_id": e, "summary": s, "source": src, "stance": st}
def lookup(tid, n, claim, ids, status="FOUND", msg=None):
    r = {"lookup_id": f"{tid}-L{n}", "claim": claim, "status": status, "items": [item(i) for i in ids]}
    if msg: r["message"] = msg
    return r

plan = [
 # (turn, critique_of, text, claims, lookups, chars-ish)
 ("R1-PRO", None, "Phones in class pull attention away from teaching. Collecting them at the door removes the temptation and gives teachers back lesson time.",
   [("Bans reduce disruption", ["EV-004"])], [lookup("R1-PRO",1,"phone ban classroom disruption",["EV-004"])]),
 ("R1-CON", "R1-PRO", "Less disruption is real but narrow. A blanket ban cuts off emergency contact, which is the main worry parents raise.",
   [("Parents need emergency contact", ["EV-011"])], [lookup("R1-CON",1,"parents emergency contact phones",["EV-011"])]),
 ("R2-PRO", "R1-CON", "Emergency contact can go through the school office, which already handles it for younger pupils. The ban can apply to class time only.",
   [("Office covers emergencies", [])], [lookup("R2-PRO",1,"school office emergency contact policy",[],"NO_EVIDENCE_FOUND","no evidence found")]),
 ("R2-CON", "R2-PRO", "Routing through the office is slower and unproven here. The learning gains from bans are small and mixed, so the cost to families is not justified.",
   [("Learning gains are small", ["EV-017"])], [lookup("R2-CON",1,"phone ban test scores effect",["EV-017"])]),
 ("R3-PRO", "R2-CON", "The case is about disruption and attention, not test scores alone. Mixed score effects do not cancel the disruption evidence.",
   [("Disruption is the main outcome", ["EV-004"])], [lookup("R3-PRO",1,"phone ban classroom disruption",["EV-004"])]),
 ("R3-CON", "R3-PRO", "Even granting less disruption, enforcement has a cost: pouches and staff time. A class-time rule with phones kept in bags gets most of the benefit.",
   [("Enforcement has costs", ["EV-022"])], [lookup("R3-CON",1,"cost of phone pouches schools",["EV-022"])]),
]
scores_tbl = {"R1-PRO":(7,7,6),"R1-CON":(7,7,7),"R2-PRO":(2,6,7),"R2-CON":(6,7,7),"R3-PRO":(7,7,7),"R3-CON":(7,8,8)}
rounds, scores = [], []
for i,(tid,crit,text,claims,lks) in enumerate(plan):
    rn = int(tid[1]); side = tid.split("-")[1]
    arg = {"position": "Ban phones in class" if side=="PRO" else "Do not impose a blanket ban",
           "critique_of": crit, "claims": [{"claim":c,"evidence_ids":e} for c,e in claims], "text": text}
    if crit: arg["critique_points"] = ["Answers " + crit]
    t = {"turn_id": tid, "side": side, "argument": arg, "char_count": len(text), "truncated": False,
         "evidence": lks, "output_status": "REPAIRED" if tid=="R2-CON" else "VALID", "model_calls": 2,
         "started_at": f"2026-11-28T10:0{i}:00Z", "ended_at": f"2026-11-28T10:0{i}:20Z"}
    if side=="PRO": rounds.append({"round_number": rn, "turns": [t]})
    else: rounds[-1]["turns"].append(t)
    a,b,c = scores_tbl[tid]
    scores.append({"turn_id":tid,"side":side,"evidence_support":a,"logical_coherence":b,"responsiveness":c,
                   "unsupported_claims": 1 if tid=="R2-PRO" else 0,"total":a+b+c,
                   "rationale":"Example rationale for "+tid,"output_status":"VALID"})
pro = sum(s["total"] for s in scores if s["side"]=="PRO"); con = sum(s["total"] for s in scores if s["side"]=="CON")
pc = sum(t["char_count"] for r in rounds for t in r["turns"] if t["side"]=="PRO")
cc = sum(t["char_count"] for r in rounds for t in r["turns"] if t["side"]=="CON")
margin = round(abs(pro-con)/max(pro,con)*100,1)
rec = {
 "schema_version":"1.0.0","debate_id":"00000000-0000-4000-8000-000000000001","status":"DEGRADED",
 "created_at":"2026-11-28T10:00:00Z","completed_at":"2026-11-28T10:08:00Z",
 "input":{"question":"Should our school ban phones in class?","context":"Secondary school, ages 11-16.","rounds_requested":3,"email":"student@example.com"},
 "limits":{"max_rounds":3,"rounds_executed":3,"turns_per_round":2,"max_evidence_lookups_per_turn":2,"max_evidence_lookups_total":12,
           "max_model_calls_per_turn":4,"max_output_tokens_per_turn":600,"max_argument_chars":2500,
           "model_id":"us.anthropic.claude-sonnet-4-6","region":"us-east-1","temperature":0},
 "rounds":rounds,"scores":scores,
 "bias_check":{"pro_chars":pc,"con_chars":cc,"length_ratio":round(max(pc,cc)/min(pc,cc),3),
   "longer_side":"CON" if cc>pc else "PRO","length_score_correlation":0.41,"flagged":False,"action":"NONE",
   "note":"Length ratio below 1.5; no length-equalised rescoring needed."},
 "verdict":{"outcome":"SYNTHESIS" if margin<10 else ("PRO" if pro>con else "CON"),
   "decision_rule":"Side with the higher total wins if margin_pct >= 10; otherwise SYNTHESIS.",
   "pro_total":pro,"con_total":con,"margin_pct":margin,
   "decision":"Do not adopt a blanket phone ban. Instead, require phones to stay switched off in bags during lessons.",
   "rationale":"Both sides were close. Pro's disruption evidence held up; Con's emergency-contact and cost points were better supported than Pro's office-routing reply.",
   "losing_side":"PRO" if con>=pro else "CON",
   "losing_side_reasons":[{"reason":"Pro's answer on emergency contact had no supporting evidence (lookup returned no evidence found).","turn_ids":["R2-PRO"]}],
   "decisive_turns":["R2-PRO","R3-CON"],"output_status":"VALID"},
 "audit_summary":{"audit_event_count":41,"evidence_lookups":6,"evidence_not_found":1,"evidence_errors":0,
   "output_repairs":1,"fallbacks_used":0,"faults_injected":[]},
}
if rec["verdict"]["outcome"]=="SYNTHESIS":
    rec["verdict"]["synthesis"]={"recommendation":rec["verdict"]["decision"],
      "taken_from_pro":["No phone use during lessons"],"taken_from_con":["No confiscation; phones stay with pupils for emergencies"]}
body = json.dumps(rec, sort_keys=True, separators=(",",":"), ensure_ascii=False)
rec["integrity"]={"algorithm":"sha256-canonical-json","record_sha256":hashlib.sha256(body.encode()).hexdigest()}
v = Draft202012Validator(schema, format_checker=FormatChecker())
errs = list(v.iter_errors(rec)); print("example errors:", [e.message for e in errs])
json.dump(rec, open(f"{root}/schemas/examples/decision-record.example.json","w"), indent=2, ensure_ascii=False)
print("outcome", rec["verdict"]["outcome"], pro, con, margin)

# negative cases
def bad(name, f):
    r = copy.deepcopy(rec); f(r); e = list(v.iter_errors(r)); print(f"{'REJECTED' if e else 'ACCEPTED!!'}: {name} -> {e[0].message[:90] if e else ''}")
bad("4th turn in a round", lambda r: r["rounds"][0]["turns"].append(r["rounds"][0]["turns"][0]))
bad("6 rounds", lambda r: r["rounds"].extend([r["rounds"][0]]*3))
bad("2 rounds", lambda r: r["rounds"].pop())
bad("CON before PRO", lambda r: r["rounds"][0]["turns"].reverse())
bad("no losing reasons", lambda r: r["verdict"].__setitem__("losing_side_reasons", []))
bad("SYNTHESIS without synthesis", lambda r: r["verdict"].__setitem__("outcome","SYNTHESIS"))
bad("CON win with synthesis", lambda r: r["verdict"].__setitem__("synthesis",{"recommendation":"x","taken_from_pro":["a"],"taken_from_con":["b"]}))
bad("score 11", lambda r: r["scores"][0].__setitem__("logical_coherence", 11))
bad("extra field", lambda r: r.__setitem__("notes","x"))
bad("empty question", lambda r: r["input"].__setitem__("question","          "))
bad("bad email", lambda r: r["input"].__setitem__("email","nope"))
bad("unknown lookup status", lambda r: r["rounds"][0]["turns"][0]["evidence"][0].__setitem__("status","CRASHED"))
