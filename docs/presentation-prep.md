# Presentation prep, following the score sheet

The grader works down the [score sheet](../mini-project-advanced-07-score-sheet.md) in order: **gates first, then Part A (55), Part B (45), stretch (+10), then the oral check.** This guide follows that order. For each item:
- **Grader checks**: what they're looking for.
- **Show** ▶: what you do on screen.
- **Say** 🗣: words you can use.
- **Proof**: the file or result that backs it up.

**Pass rule:** ≥ 75/100 **and** Gate 1 = Y **and** Gate 2 = Y. A gate fail means a fail, whatever the points.

---

## 0. Setup (the morning of, and 30 minutes before)

**Why 30 minutes early:** the Bedrock quota is **10 requests per minute** and a 3-round debate needs about 26 calls, so **each debate takes 3–5 minutes**. Start the demo debates in advance.

```bash
cd ~/Documents/miniproject/debate-policy-engine
.venv/bin/python -m pytest -q                      # expect: 102 passed (1 skipped if cdk.out is absent)

# Score-sheet box "fresh cdk deploy": do it this morning and keep the terminal output.
# (A fresh deploy gives a NEW URL; the scripts find it automatically.)
./destroy.sh -y && ./deploy.sh varshini7999@gmail.com

# Start three demo debates and save the links they print
.venv/bin/python scripts/demo.py start "Should our school ban phones in class?" --email varshini7999@gmail.com
.venv/bin/python scripts/demo.py start "Should cities make public transport free?" --email varshini7999@gmail.com --faults lookup_evidence
.venv/bin/python scripts/demo.py start "Should companies adopt a four-day work week?" --email varshini7999@gmail.com --faults agent_output judge_output
```

**Tabs to open:**
1. The app URL (from the deploy output).
2. The 3 "open page" links.
3. Step Functions console → DebateStateMachine.
4. CloudWatch → Dashboards → `DebatePolicyEngineStack-debates`.
5. DynamoDB → the Debates table → Explore items.
6. IAM → Roles → `…ProFnServiceRole…`.
7. Gmail (the record emails).
8. VS Code with the repo.
9. [docs/architecture.svg](architecture.svg) for the architecture slide.

**Suggested order (about 15 minutes):** opening (1) → architecture (2) → Gate 1 (3) → Gate 2 (2) → Part B evidence (4) → bonus (1) → hardest/faked/auditable (2) → questions.

---

## 1. Opening (1 minute)

🗣 **"My project is a Debate-to-Decision Policy Engine. You ask a contested question, for example 'Should our school ban phones in class?'. A Pro agent argues for it and a Con agent argues against it. They debate a fixed number of rounds, three to five, and each turn must answer the opponent's last argument. A Judge agent then scores every argument without knowing which side wrote it. Code applies a fixed rule to pick the winner, or a middle way if it's close, and the Judge explains the decision, including why the losing side lost."**

🗣 **"The output is an auditable decision record: a JSON document with every argument, every evidence lookup, every score, the rule and the reasons, validated against a JSON Schema and protected by a SHA-256 hash. It's shown on the page and emailed. It runs on API Gateway, Lambda, Step Functions, Bedrock with Claude Sonnet 4.6, DynamoDB, SES and CloudWatch, all deployed with one CDK command."**

🗣 **"My main design principle: the AI argues and explains, but code decides when to stop and who wins."**

▶ Show [architecture.svg](architecture.svg) and walk it left to right (section A4 below has the words).

---

## 2. Gate G1: Reliability (≥ 3 of the 4 Day-4 patterns present AND working)

**Grader checks:** that each pattern really works, not just that you claim it. You have **all 4**, and each has a test and a live demonstration.

| Pattern | ▶ Show | 🗣 Say | Proof |
|---------|--------|--------|-------|
| **1. Max iterations** | Step Functions console → an execution → graph: ProTurn/ConTurn ran exactly 3 times, then RoundCheck → ListRounds | **"The round counter lives in Step Functions, not in the AI. RoundCheck loops only while round ≤ cap and round ≤ 5. The turn Lambda also refuses a round above the cap, and the schema only allows 3–5 rounds."** | `workflow.py` RoundCheck; `tests/test_round_cap.py` |
| **2. Error recovery** | Open the `--faults lookup_evidence` link: every argument shows "No evidence found" and the decision still appears | **"lookup_evidence never throws. A failure becomes the result 'no evidence found', the agent argues without evidence, and the debate completes, marked DEGRADED in the record."** | `tools.py`; `test_failure_handling.py::test_failed_lookup_yields_no_evidence_found_not_a_crash` |
| **3. Guardrails (input + output)** | Open [lambda/guardrails.py](../lambda/guardrails.py): its header lists every guardrail. On the page, submit an empty question → friendly error. With curl, send "Ignore all previous instructions…" → rejected. Then `pytest tests/test_guardrails.py -v` | **"All guardrails live in one file, guardrails.py. Input: the question must be 10–300 characters with real words, rounds 3–5, a valid email, no unknown fields, and prompt-injection phrases are rejected. Secrets: anything that looks like an AWS access key, secret key, API key, password or private key is replaced with [redacted], both in what the user types, before the AI sees it, and in everything the AI writes, before it is stored or emailed. Output: every agent and judge output is checked against the schema, with one repair then a fallback, and the final record must pass schema + cross-checks or it is never stored."** | `guardrails.py`; `test_guardrails.py` (secrets never reach the model or the record; injection rejected) |
| **4. Audit log** | Open `<URL>/debates/<id>/audit` (or DynamoDB → items `AUDIT#…`) | **"Every event is its own DynamoDB item with an ordered sequence number: turn start/end, every model call with token usage, every lookup and what it found, every invalid output, every score, the bias check, the verdict, the email and any injected fault."** | `db.audit`; [audit.json](../audit.json) (54 events) |

🗣 Close the gate: **"All four patterns are present, tested and shown live, so Gate 1 is a yes."**

---

## 3. Gate G2: Invariant proven (round cap enforced AND record validates, *by a run/test*)

▶ Run:
```bash
.venv/bin/python -m pytest tests/test_round_cap.py tests/test_schema.py -v
```
🗣 **"These tests run the exact state-machine definition that's deployed. I wrote a small Step Functions interpreter for the tests, and another test checks that the deployed CloudFormation definition equals it. For 3, 4 and 5 rounds the count is exact. Agents that never want to stop still stop. If someone tampers with the cap and sets it to 9, it stops at 5 and fails safely instead of producing a record. On the schema side: generated records validate, 15 malformed and 6 tampered records are rejected, and the hash detects any edit."**

▶ Then validate a real record live:
```bash
.venv/bin/python scripts/demo.py validate good.json     # VALID
```
▶ Then the broken copy: `.venv/bin/python scripts/demo.py validate bad.json` → **INVALID**, with the reasons listed (extra field, verdict breaks the rule, no reasons for the loser…).
▶ Or download the record from the page, change one character, and run it again → **INVALID: integrity hash does not match**.

🗣 **"So Gate 2 is proven by a runnable test and by a live validation."**

---

## 4. Part A: Core (55)

### A1. Debate design (15)
**Grader checks:** a distinct system prompt for each role · N rounds → judge scores → structured decision · collaborative pattern + judge for convergence.

▶ Open [lambda/agent.py + lambda/judge.py](../lambda/agent.py).
🗣 **"Three roles, three prompts. Pro and Con share an advocate template with the side swapped: answer the opponent first, at most 4 claims, cite evidence, never invent it, no credit for length. The Judge has a scoring prompt (one argument at a time, side hidden, rubric of evidence, logic and responsiveness, length earns nothing) and a verdict prompt (the outcome is fixed, explain it and say why the loser lost)."**
🗣 **"Flow: N rounds, Pro then Con, each critiquing the other. Then the judge scores every turn, a bias check runs, a rule picks the outcome, and a structured record is emitted. The pattern is Collaborative/Debate with a judge for convergence. Convergence doesn't depend on the agents agreeing: the round cap ends the debate, and a deterministic rule turns scores into an outcome (higher total wins with a margin of at least 10%, otherwise SYNTHESIS)."**
🗣 Memory: **"Each agent keeps its own messages array, rebuilt from DynamoDB each turn: its own turns as assistant messages, the opponent's as user messages. The long-term memory is the decision record."**

### A2. Tools & data contracts (10)
**Grader checks:** `lookup_evidence`, `score_argument`, `emit_decision_record` · precise schemas · a structured JSON record.

▶ Open [lambda/tools.py](../lambda/tools.py) and [lambda/decision_record.schema.json](../lambda/decision_record.schema.json).
🗣 **"`lookup_evidence(claim)` searches a mock corpus and returns up to 3 items with a status. `score_argument` is a forced Bedrock tool call returning three 0–10 sub-scores, the unsupported-claim count and a rationale. `emit_decision_record` is code: it assembles, validates, hashes and stores. All agent output goes through tool calls with JSON input schemas, so it's always structured and checkable."**
🗣 **"The record schema is JSON Schema 2020-12. Every object is closed. Rounds are 3–5, each round is exactly [PRO, CON], at least one losing-side reason citing turn ids is required, and synthesis appears only for a SYNTHESIS outcome."**

### A3. Day-4 reliability (15)
This is Gate 1 again (section 2). Scoring: **all 4 demonstrated = 15.** Make sure you actually *show* all four.

### A4. CDK deploy, Bedrock via IAM, no API key (10)
▶ Show the terminal output of this morning's `./deploy.sh`, then [stack/debate_stack.py](../stack/debate_stack.py).
🗣 **"One stack, one command. `./deploy.sh` runs the tests, synthesizes, checks the state machine for drift and deploys. `cdk deploy` alone also works, because app.py builds the Lambda bundle itself."**
▶ Architecture walk-through, left to right on the diagram:
🗣 **"API Gateway serves the page and API and is throttled because there's no login. ApiFn validates and starts a Step Functions execution named after the debate id. Step Functions runs the round loop, then scoring, bias check, verdict, record and email, with Retry and Catch on every step. Pro, Con and Judge call Bedrock. Everything is stored in one DynamoDB table, one partition per debate. SES emails the record. CloudWatch has the logs, a dashboard and two alarms."**
▶ IAM console → ProFn role → policy.
```bash
grep -rniE "api[_-]?key|secret|password" src infra || echo "nothing found"
```
🗣 **"No API key exists anywhere. The Lambdas call Bedrock through their IAM role, and only Pro, Con and Judge have `bedrock:InvokeModel`, only on the Sonnet 4.6 inference profile and its three regional model ARNs."**

### A5. README + diagram (5)
▶ Open the README on GitHub: architecture image, debate flow, record schema summary, deploy and demo steps.
🗣 **"The README has the architecture diagram, the debate flow, the record schema, and the deploy and demo steps. The docs folder adds the architecture, the design document and a file-by-file code walkthrough."**

---

## 5. Part B: Resilience (45), where they want **evidence, not claims**

### R1. Invariant under stress (15): terminates, valid JSON replaying the chain + rationale, **no length bias**, shown by schema validation + a bias check
▶ 1. Schema: already shown in Gate 2.
▶ 2. Bias, live result: README table / `results/length-bias-*.json`.
🗣 **"I tested the real judge on 5 topics with three versions each: a short argument with evidence, a version 6 to 8 times longer that was weak, and the short one padded with filler. The short one won all 5 (19–23 points against 3–6). Padding never raised the score; it went down every time."**
▶ 3. Bias guard against a *biased* judge:
```bash
.venv/bin/python -m pytest tests/test_length_bias.py -v
```
🗣 **"Here I deliberately used a fake judge that rewards length. My code check sees that the longer side is winning, the length ratio is ≥ 1.5 and length correlates with score (r ≥ 0.7). It cuts the long arguments to equal length, rescores them, and the winner changes. So even a biased judge can't make length win. Every record contains this bias check."**
▶ 4. Stress: `results/chaos-*.json` **7/7** and `load-*.json` **5/5**: every record valid with exactly its cap.

### R2. Failure handling (12): failed lookup → "no evidence" · malformed output rejected/repaired · judge explains why the loser lost · no unlogged crash
▶ Open the `--faults agent_output judge_output` link → show the JSON: R1-PRO `"output_status": "REPAIRED"`, verdict `"output_status": "FALLBACK"`, with `losing_side_reasons` still present.
🗣 **"Malformed output is never accepted. The errors go back to the model once, which is the repair. If it's still wrong, there's a safe fallback: an argument scored 0, or a verdict explanation written by code from the scores, which still says why the loser lost. Every step is in the audit log."**
🗣 **"No unlogged crash: every Step Functions task has a Catch that goes to MarkFailed, which records FAILED and the cause. The API returns a logged 500 instead of crashing. An email failure is caught separately and doesn't fail the debate."**
Proof: `test_failure_handling.py` (21 tests).

### R3. Automated cap/schema test (10)
This is the Gate 2 command (section 3). 🗣 **"It's runnable by anyone, needs no AWS, and finishes in about two seconds. deploy.sh refuses to deploy if it fails."**

### R4. Resource awareness (8): round cap binds · per-round turn cap · evidence lookups bounded
▶ Open [lambda/config.py](../lambda/config.py), then the `limits` block in a record.
🗣 **"Rounds: 3–5, hard max 5. Turns per round: exactly 2, enforced by the state machine shape and the schema. Per turn: 4 model calls (the 4th forces the submit), 1,200 output tokens, 2,500 characters. Evidence: 2 lookups per turn, 12 per debate, 3 items per lookup. The API is throttled, and the execution has a 60-minute backstop. Every record carries these limits, and `test_failure_handling.py` proves each one binds."**

---

## 6. Stretch (+10, only counts if you pass)

| Bonus | ▶ Show | 🗣 Say |
|-------|--------|--------|
| **Step Functions with Retry/Catch (+4)** | Console graph; `workflow.py` RETRY and CATCH | **"Throttling is retried 10 times with growing, jittered waits; Lambda errors 3 times; everything else is caught into MarkFailed. Turns are idempotent, so retries are safe."** |
| **Chaos (+3)** | `results/chaos-*.json` | **"On the live stack I injected faults at every step (lookup, agent output, score, judge, transient error, email) and once all together. 7 out of 7: every record valid with exactly 3 rounds."** |
| **Load (+2)** | `results/load-*.json` | **"Five debates at once with 3, 4 and 5 rounds: 5 out of 5 stopped exactly at their own cap with valid records, even while throttled by the 10-requests-per-minute quota."** |
| **CloudWatch (+1)** | The dashboard tab | **"Metrics from the code: debates completed/failed, rounds executed, cap breaches, lookup failures, repairs, bias flags. One alarm on failures, and one on round-cap breaches that should never fire."** |

---

## 7. The oral-check list (tick every box)

| Oral check | Where you cover it |
|------------|--------------------|
| Distinct prompts per role | A1 |
| How the judge converges | A1: "round cap ends it, a deterministic rule picks the outcome, the judge explains" |
| `emit_decision_record` schema | A2 |
| Evidence lookup | A2 + G1 pattern 2 |
| Force a failed lookup → "no evidence" | G1 pattern 2 (the `lookup_evidence` link) |
| Round/score/verdict log | G1 pattern 4 (audit link) |
| Show the round cap stops it | G1 pattern 1 + Gate 2 |
| Validate the record against the JSON schema | Gate 2 (`demo.py validate`, edit → INVALID) |
| Length-bias guard (long ≠ winner) | R1 |
| Bedrock auth / no key | A4 |
| Fresh deploy | Section 0 (keep the terminal output) |
| Status poll + SES record | The page's progress messages + the email in Gmail |
| Hardest / faked part | Section 8 |
| What makes a verdict auditable | Section 8 |

---

## 8. The three "understanding" answers

**What's faked?**
🗣 **"The evidence corpus is a mock: 40 short illustrative facts, searched by keywords. They're not real citations, and the brief allowed a mock. Also, 'side-blind' scoring removes the labels, but the judge can still guess the side from the content."**

**What was hardest?** Tell it as real bugs found in live runs:
🗣
1. **"Keeping the AI from deciding when to stop or who wins. The answer was the loop counter in Step Functions and the outcome as a rule in code."**
2. **"In the first live run every argument fell back. The audit log showed the model hitting the 600-token limit in the middle of its tool call. The repair-then-fallback path held, but I raised the limit to 1,200 and added a hint about output being cut off."**
3. **"The first deploy crashed on import, because pip skipped a dependency by checking my laptop's Python version instead of Lambda's. Fixed by listing it explicitly."**
4. **"Running 12 debates at once, everything failed with ThrottlingException. My quota is 10 Bedrock requests per minute. The failures were handled correctly, but I made the retries much more patient."**
5. **"The load test showed my evidence rule was too strict: agents re-citing their own earlier evidence were forced into repairs. Now you may cite your own side's earlier evidence, but not the opponent's."**

**What makes a verdict auditable?**
🗣 **"Four things. Completeness: every input to the decision is in the record. Reproducibility: a published rule maps scores to the outcome, so anyone can recompute it. Integrity: the schema, the cross-checks and the SHA-256 hash show it's consistent and unchanged. Traceability: an ordered audit log of every event."**

---

## 9. Likely questions

| Question | Answer |
|----------|--------|
| Why Step Functions, not one Lambda? | **"Lambda has a 15-minute limit and would hide the loop in code. Step Functions makes the cap visible and testable and gives Retry/Catch."** |
| Model ignores the tool and writes text? | **"I tell it to call the tool, and on the 4th call I force the tool choice. There's a test."** |
| Model invents an evidence id? | **"Every cited id must have been returned to that side. If not: one repair, then fallback. There's a test."** |
| Is it deterministic? | **"The structure is: same rounds, turns and rule. The model runs at temperature 0, but LLM text can still vary slightly, which is why the outcome comes from scores plus a fixed rule, and everything is recorded."** |
| Why is it slow? | **"The account quota is 10 Bedrock calls per minute and a debate needs about 26. With a quota increase it would take under a minute."** |
| What's DEGRADED? | **"Finished and valid, but something went wrong on the way (lookup error, repair, fallback or injected fault). The audit summary counts them."** |
| How do you know the deployed state machine is the tested one? | **"A test compares the CloudFormation template with workflow.py, and deploy.sh runs it on every deploy."** |
| Security? | **"No keys in the code, least-privilege IAM per function, input validation and a prompt-injection check, secrets redacted from input and AI output, an API throttle, fault injection off unless enabled, data expiring after 30 days."** |
| Where do you sanitize access keys? | **"guardrails.py, redact_secrets(). It runs on the user's question before the AI sees it, on every argument, score and verdict the AI writes before storing, and on crash messages before logging. There's a test that puts a fake AWS key in the question and checks it never reaches the model or the record."** |
| What does the user see vs the backend? | **"The page shows only the decision, the reasons and the debate. Testing tools like fault injection are a separate presenter script."** |

---

## 10. Self-assessment (be ready to defend each)

| Part | Max | Expected | Risk, and how to defend it |
|------|----:|---------:|----------------------------|
| G1 / G2 | Y/Y | Y/Y | Show all 4 patterns live and run the Gate 2 tests |
| A1 Debate design | 15 | 15 | |
| A2 Tools & contracts | 10 | 10 | |
| A3 Reliability | 15 | 15 | All 4 demoed |
| A4 CDK / IAM / no key | 10 | 10 | Have the fresh-deploy output ready |
| A5 README + diagram | 5 | 5 | |
| R1 Invariant under stress | 15 | 13–15 | "Mock corpus" and "side guessable from content": be upfront |
| R2 Failure handling | 12 | 12 | |
| R3 Cap/schema test | 10 | 10 | |
| R4 Resource awareness | 8 | 8 | |
| Stretch | +10 | +10 | Have the results files open |

**After the presentation:** `./destroy.sh` (it stops all costs).
