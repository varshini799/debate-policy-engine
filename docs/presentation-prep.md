# Presentation walkthrough: slide by slide, with the score-sheet points

This walks you through the whole presentation **in order**, following the 27 slides of your deck. For every step:

- 🖥 **Slide**: what's on screen
- 🗣 **Say**: what to say (short; the full speech is in the slide's speaker notes)
- ▶ **Do**: a live action, where there is one
- ✅ **Earns**: the score-sheet points this moment covers. G = gate, A = Part A, R = Part B, S = stretch, Oral = oral-check box

Total: about **25 minutes**, then questions. By the last slide every score-sheet line is ticked (checklist at the end).

---

## Before you start (30 minutes early)

1. **Fresh deploy**, because the score sheet has a "fresh cdk deploy" box. Keep this terminal open to show later:
   ```bash
   cd ~/Documents/miniproject/debate-policy-engine
   ./destroy.sh -y && ./deploy.sh varshini7999@gmail.com
   ```
   The last lines print the **Url**. A fresh deploy gives a new URL; use that one.
2. **Start 3 demo debates.** Each takes 3–5 minutes because the Bedrock quota is 10 requests per minute. Save the 3 links they print:
   ```bash
   .venv/bin/python scripts/demo.py start "Should our school ban phones in class?" --email varshini7999@gmail.com
   .venv/bin/python scripts/demo.py start "Should cities make public transport free?" --email varshini7999@gmail.com --faults lookup_evidence
   .venv/bin/python scripts/demo.py start "Should companies adopt a four-day work week?" --email varshini7999@gmail.com --faults agent_output judge_output
   ```
   Call them **Link 1** (normal), **Link 2** (failed lookup), **Link 3** (repair + fallback).
3. **Open these tabs:**
   - the PowerPoint (Presenter View);
   - the app (new URL);
   - Links 1–3;
   - Step Functions console → DebateStateMachine;
   - CloudWatch → Dashboards → DebatePolicyEngineStack-debates;
   - IAM → Roles → the ProFn role;
   - Gmail;
   - a terminal in the project folder;
   - VS Code.
4. **Check Gmail:** the Link 1 decision email has arrived with the JSON attached.

---

## Part 1: What it is (slides 1–3, about 3 min)

### Step 1 · Slide 1 "Debate-to-Decision Policy Engine"
🗣 "My project is a Debate-to-Decision Policy Engine. You ask a hard question; a Pro agent argues for it and a Con agent argues against it for a fixed number of rounds; a Judge agent scores every argument; and the system gives a decision with an **auditable decision record**, a JSON file that proves how the decision was made. It runs on AWS and deploys with one command."

✅ Sets up everything. No box yet.

### Step 2 · Slide 2 "The idea: a courtroom for hard decisions"
🗣 "Four steps: ask, debate, judge, decide. Every turn must answer the opponent's last argument. The judge scores each argument without knowing which side wrote it. And my design principle, at the bottom: **the AI argues and explains; code decides when to stop and who wins.** Everything else follows from that."

✅ **A1** (N rounds → judge scores → structured decision)

### Step 3 · Slide 3 "What the user sees"
🗣 "The page is deliberately simple: a question and an email. While it runs it shows one plain progress sentence, checking every 3 seconds. The result shows the outcome, the scores, the decision, why, and why the weaker side lost, plus a link to the full JSON record."

▶ **Do:** switch to **Link 1** in the browser. Show the result, then click **Show decision record (JSON)**. Switch to Gmail and show the email with the JSON attached.

🗣 "The same record was emailed through SES."

✅ **Oral: status poll + SES record**

---

## Part 2: How it's built (slides 4–8, about 5 min)

### Step 4 · Slide 4 "AWS architecture"
🗣 Walk the diagram left to right.

"The browser talks to **API Gateway**, throttled because there's no login. It calls **ApiFn**, a Lambda function ('Fn' means function), which checks the input, saves the debate in **DynamoDB** and starts **Step Functions**. Step Functions calls six worker Lambdas: Pro, Con, Judge, Emit, Notify and MarkFailed. Pro, Con and Judge call **Bedrock**, Claude Sonnet 4.6. Notify sends the email with **SES**. Everything is logged in **CloudWatch**. **IAM** gives each function only what it needs, and there are no API keys anywhere."

✅ **A5** (architecture diagram)

### Step 5 · Slide 5 "The state machine: where the round cap lives"
🗣 "This is the heart of 'stops deterministically'. ProTurn, ConTurn, NextRound, then **RoundCheck**: loop again only if round ≤ cap AND ≤ 5. That's the only way back into the loop, so the AI can never add a round. After the loop: scoring, bias check, verdict, record, email. Every step has **Retry** for throttling and **Catch** to MarkFailed, so nothing fails silently."

▶ **Do:** Step Functions console → open the Link 1 execution → graph. Point at ProTurn and ConTurn run **exactly 3 times**, then RoundCheck → ListRounds.

🗣 "Here it is in AWS: three rounds, then it left the loop."

✅ **G1 max iterations** · **Oral: show the round cap stops it** · **S Step Functions with Retry/Catch (+4)**

### Step 6 · Slide 6 "Three agents, one model, different jobs"
🗣 "Same model, Claude Sonnet 4.6 at temperature 0, with three different system prompts. Pro and Con share the ADVOCATE prompt in agent.py with the side swapped. The Judge has two prompts in judge.py: one scores a single argument without knowing the side, the other explains a decision that's already made. Each agent has its own tools and its own memory, rebuilt from DynamoDB every turn. The pattern is Collaborative / Debate plus a Judge."

▶ **Do (optional):** VS Code → `lambda/agent.py` (ADVOCATE) and `lambda/judge.py` (JUDGE_SCORE).

✅ **A1** (distinct system prompt per role) · **Oral: distinct prompts per role**

### Step 7 · Slide 7 "Inside one turn: a loop that cannot run forever"
🗣 "Inside one turn: call the model; if it asks for evidence, look it up (max 2 per turn); when it submits, validate. Valid means saved. Invalid once means I send the errors back: that's the repair. Invalid twice means a safe fallback that scores zero. On the 4th call I force it to submit, so a turn can never loop forever. This is the agent loop, in agent.py, `run_turn`."

✅ **G1 max iterations (per turn)** · **R2** (malformed output repaired)

### Step 8 · Slide 8 "How the Judge scores and the rule decides"
🗣 "The judge scores each turn from 0 to 10 on evidence, logic and responsiveness; length earns nothing. Then **code** applies the rule: the higher total wins if it leads by 10% or more, otherwise it's a middle way, SYNTHESIS. Only then does the judge explain the decision and why the loser lost. That's how it converges: not by the agents agreeing, but by the round cap plus a fixed rule."

✅ **A1** (judge for convergence) · **Oral: how the judge converges**

---

## Part 3: The gates and resilience (slides 9–15, about 9 min, the most marks)

### Step 9 · Slide 9 "Gate 1: four reliability rules"
🗣 "Gate 1 asks for at least three of the four reliability patterns. I have all four, and I'll show each one working."
- "**Max iterations**: you just saw it in Step Functions."
- "**Error recovery**: let me show you."

▶ **Do:** open **Link 2** (failed lookup). Point at "No evidence found" under the arguments, and the decision still appears.

🗣 "I injected a failure into the evidence lookup. It returns 'no evidence found' instead of crashing, the debate finishes, and the record is marked DEGRADED."

▶ **Do:** open `<URL>/debates/<Link 2 id>/audit` (the "audit log" link that demo.py printed). Point at the `LOOKUP_LOOKUP_ERROR` events.

🗣 "And the **audit log**: every event is its own DynamoDB item, in order: every turn, model call, lookup, score, the verdict, the email."
- "**Guardrails**: next slide."

✅ **G1** (all 4) · **A3** · **Oral: force a failed lookup → "no evidence"** · **Oral: round/score/verdict log** · **Oral: evidence lookup**

### Step 10 · Slide 10 "Guardrails: one file, lambda/guardrails.py"
🗣 "All guardrails are in one file. **Input**: 10 to 300 characters with real words, a valid email, no unknown fields. **Prompt injection** is rejected. **Secrets**: anything that looks like an AWS access key, secret key, API key or password is replaced with [redacted], in the question before the AI sees it, in everything the AI writes before it's saved, and in error logs. **Output**: every AI answer is schema-checked, repaired once, then falls back."

▶ **Do:** in the terminal:
```bash
.venv/bin/python -m pytest tests/test_guardrails.py -v
```
🗣 "Including this test: I put a fake AWS key in the question and prove it never reaches the model or the record. I also checked it on the live stack."

✅ **G1 guardrails** · **A3** · (strong answer to "where do you sanitize access keys?")

### Step 11 · Slide 11 "Gate 2: the invariant, proven by tests"
🗣 "Gate 2: the round cap and the JSON schema must be proven by a runnable test."

▶ **Do:**
```bash
.venv/bin/python -m pytest tests/test_round_cap.py tests/test_schema.py -v
```
🗣 "50 tests in about a second, no AWS needed. They run the **exact state machine that's deployed**: a small Step Functions interpreter I wrote runs workflow.py, and a test checks the CloudFormation template is identical. 3, 4 and 5 rounds are exact; agents that never stop still stop; a cap tampered to 9 stops at 5 and fails safely."

▶ **Do:**
```bash
.venv/bin/python scripts/demo.py validate good.json bad.json
```
🗣 "Live validation: good.json, a real record from AWS, is **VALID**. bad.json, the same record broken on purpose, is **INVALID** with the reasons listed."

✅ **G2** · **R3** · **Oral: validate the record against the JSON schema**

### Step 12 · Slide 12 "Length bias: a long argument does not win"
🗣 "The third part of the invariant: a long argument must not win just because it's long. Four layers of protection. The chart is the **real judge**: on 5 topics, a short argument with evidence beat a weak one 6 to 8 times longer every time, and padding never raised a score."

▶ **Do:**
```bash
.venv/bin/python -m pytest tests/test_length_bias.py -v
```
🗣 "And with a deliberately length-biased fake judge, my code check catches it, rescores at equal length, and the winner changes."

✅ **R1** (bias check) · **Oral: length-bias guard (long ≠ winner)**

### Step 13 · Slide 13 "The decision record: the auditable output"
🗣 "This is the contract, a JSON Schema: input, limits, every round with every argument and its evidence, every score with its reason, the bias check, the verdict with the rule and why the loser lost, the audit summary, and a SHA-256 hash. It's strict: closed objects, exactly Pro then Con each round, and tamper-evident. emit_decision_record builds it, validates it and only then saves it."

▶ **Do (optional):** VS Code → `good.json` → scroll to `"verdict"` (`decision_rule`, `losing_side_reasons`) and `"integrity"`.

✅ **A2** (precise schemas, structured JSON record) · **R1** (valid JSON replaying the full chain + rationale) · **Oral: emit_decision_record schema**

### Step 14 · Slide 14 "Failure handling: nothing crashes silently"
🗣 "Every failure and what happens. A failed lookup gives 'no evidence found'. Bad AI output gets a repair, then a fallback. Bedrock throttling is retried. A crash is caught into MarkFailed. An invalid record is never stored. An email failure doesn't fail the debate."

▶ **Do:** open **Link 3** → **Show decision record (JSON)** → search for `REPAIRED` (R1-PRO) and `FALLBACK` (verdict).

🗣 "Here I forced bad output: the first argument was repaired, the judge's explanation fell back to a code-written one, and it still says why the loser lost."

✅ **R2** (all four checks) · **G1 error recovery**

### Step 15 · Slide 15 "Resource limits (R4)"
🗣 "Every cap binds: 3 to 5 rounds, 2 turns per round, 4 model calls, 1,200 tokens and 2,500 characters per turn, 2 lookups per turn and 12 per debate. All in config.py, copied into every record, and proven by tests."

✅ **R4**

---

## Part 4: The code (slides 16–21, about 5 min)

### Step 16 · Slide 16 "Project layout"
🗣 "Same simple layout as my habitcoach project: stack/ for AWS, lambda/ for everything that runs in Lambda, tests/, scripts/ for live tools, and good.json, bad.json and audit.json at the top."

✅ **A5** (README / structure)

### Step 17 · Slide 17 "stack/debate_stack.py: every AWS resource"
🗣 "The whole stack in one file. This code is the key part: Bedrock InvokeModel only on one model, attached only to Pro, Con and Judge. **No API key.**"

▶ **Do:** show the terminal with this morning's **fresh deploy** output (tests → synth → drift check → "Successfully created/updated stack").

▶ **Do:** IAM console → ProFn role → policy (InvokeModel on 4 ARNs). Then:
```bash
grep -rnE "AKIA[0-9A-Z]{16}|aws_access_key_id|AWS_SECRET_ACCESS_KEY" lambda stack app.py || echo "no keys found"
```
✅ **A4** (cdk deploy whole stack, Bedrock via IAM, no API key) · **Oral: Bedrock auth / no key** · **Oral: fresh deploy**

### Step 18 · Slide 18 "handler.py: the Lambda entry points"
🗣 "Every Lambda entry point in one file. create_debate runs the input guardrail, saves the debate, and starts Step Functions with the debate id as the execution name, so it can never run twice."

✅ supports **A2 / G1**

### Step 19 · Slide 19 "agent.py: the agent loop"
🗣 "This is the agent loop: `while argument is None`. Call limit, forced submit, lookups with limits, validation, repair, fallback. It also rejects evidence the agent didn't actually find."

✅ **A1** · **A2** (lookup_evidence) · **Oral: evidence lookup**

### Step 20 · Slide 20 "judge.py: blind scoring, bias guard, verdict"
🗣 "blind() removes the side names before scoring. is_flagged() is the bias rule. outcome_for() is the decision rule. The judge only explains."

✅ **A2** (score_argument) · **R1**

### Step 21 · Slide 21 "Tests: 102 tests"
🗣 "102 tests in about 2 seconds, no AWS. They run my real code; only the model, the database and the workflow runner are replaced by local stand-ins. deploy.sh won't deploy if any fail."

▶ **Do (optional):** `.venv/bin/python -m pytest -q` → **102 passed**.

✅ **R3** · **G2**

---

## Part 5: Proof and wrap-up (slides 22–27, about 4 min)

### Step 22 · Slide 22 "Live results on the deployed stack"
🗣 "Real results from AWS, saved in results/. Length bias 5 out of 5. **Chaos**: I injected a fault at every step, and all at once: 7 out of 7 still valid with exactly 3 rounds. **Load**: 5 debates at the same time with 3, 4 and 5 rounds: each stopped at its own cap."

▶ **Do:** VS Code → `results/chaos-*.json` and `results/load-*.json` (point at `"pass": true`). Then the CloudWatch dashboard tab.

🗣 "And CloudWatch: metrics, a dashboard, and two alarms: one on any failure, one on a round-cap breach, which should never fire."

✅ **R1** (under stress) · **S Chaos (+3)** · **S Load (+2)** · **S CloudWatch (+1)**

### Step 23 · Slide 23 "Live demo: what I will show"
🗣 "I've shown each of these as we went: the page, the round cap, the failed lookup, live validation, length bias, repair and fallback, no API key, and the email and dashboard."

(Just a recap. If you skipped any demo earlier, do it now.)

### Step 24 · Slide 24 "What was hardest: five real problems"
🗣 "The hardest part was keeping the AI from deciding when to stop or who wins; the fix was the Step Functions counter plus a code rule. And four real bugs I found in live runs:
1. A token limit cut the AI's answer off mid-way.
2. A missing library crashed the first deploy.
3. Bedrock throttling at 10 requests per minute.
4. An evidence rule that was too strict.

The audit log made each one easy to find."

✅ **Oral: hardest part**

### Step 25 · Slide 25 "What is faked, and what makes a verdict auditable"
🗣 "Faked: the evidence is a mock list of 40 facts, not real citations; the brief allowed that. And side-blind scoring hides the labels, but the content can still hint at the side.

What makes a verdict auditable:
- **Complete**: every input to the decision is in the record.
- **Reproducible**: a published rule, so anyone can recompute it.
- **Tamper-evident**: schema, cross-checks and a hash.
- **Traceable**: an ordered audit log."

✅ **Oral: faked part** · **Oral: what makes a verdict auditable**

### Step 26 · Slide 26 "Score sheet coverage"
🗣 "To sum up against the score sheet: both gates proven by tests and shown live, every core and resilience item with evidence, and all four stretch items."

### Step 27 · Slide 27 "Thank you · Questions?"
🗣 "Thank you. In one line: the AI argues and explains, code decides when to stop and who wins, and every decision comes with a record that proves how it was made. Happy to take questions."

(The answers to likely questions are in this slide's speaker notes, and in `docs/score-sheet-answers.md`.)

---

## Final checklist: every score-sheet item, and where you covered it

| Score-sheet item | Covered at step |
|------------------|-----------------|
| **G1** Reliability (≥ 3 of 4 working) | 5, 7, 9, 10, 14 (all 4 shown live) |
| **G2** Invariant proven by a test | 11, 21 |
| **A1** Debate design (15) | 2, 6, 7, 8, 19 |
| **A2** Tools & contracts (10) | 13, 18, 19, 20 |
| **A3** Day-4 reliability (15) | 9, 10 |
| **A4** CDK deploy, Bedrock via IAM, no key (10) | 17 |
| **A5** README + diagram (5) | 4, 16 |
| **R1** Invariant under stress (15) | 12, 13, 20, 22 |
| **R2** Failure handling (12) | 7, 14 |
| **R3** Automated cap/schema test (10) | 11, 21 |
| **R4** Resource awareness (8) | 15 |
| **S** Step Functions Retry/Catch (+4) | 5 |
| **S** Chaos (+3) | 22 |
| **S** Load (+2) | 22 |
| **S** CloudWatch (+1) | 22 |
| Oral: distinct prompts per role | 6 |
| Oral: how the judge converges | 8 |
| Oral: emit_decision_record schema | 13 |
| Oral: evidence lookup | 9, 19 |
| Oral: force a failed lookup → "no evidence" | 9 |
| Oral: round/score/verdict log | 9 |
| Oral: show the round cap stops it | 5 |
| Oral: validate the record against the JSON schema | 11 |
| Oral: length-bias guard | 12 |
| Oral: Bedrock auth / no key | 17 |
| Oral: fresh deploy | 17 (deploy done before you start) |
| Oral: status poll + SES record | 3 |
| Oral: hardest / faked part | 24, 25 |
| Oral: what makes a verdict auditable | 25 |

**After the presentation:** `./destroy.sh` (stops all AWS costs).
