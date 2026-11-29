# Oral presentation guide: Debate-to-Decision Policy Engine

This is your script for tomorrow. Text in **"quotes"** is what you say out loud. Lines starting with ▶ are things you *do* (click, run, point). Everything else is background, so you understand it well enough to answer questions.

Plan for about **15 minutes of talking + demo**, then questions.

---

## 0. Before you start (do this 30 minutes early)

The Bedrock quota on your account is **10 model calls per minute**, and one 3-round debate needs about 26 calls. So **a debate takes 3–5 minutes**. Don't start debates live and wait in silence: start them *before* the presentation and open the finished results during the demo.

▶ In a terminal, in the project folder:

```bash
cd ~/Documents/miniproject/debate-policy-engine
.venv/bin/python -m pytest -q          # should say: 97 passed
# start three demo debates now (each prints a link: save the links)
.venv/bin/python scripts/demo.py "Should our school ban phones in class?" --email varshini7999@gmail.com
.venv/bin/python scripts/demo.py "Should cities make public transport free?" --email varshini7999@gmail.com --faults lookup_evidence
.venv/bin/python scripts/demo.py "Should companies adopt a four-day work week?" --email varshini7999@gmail.com --faults agent_output judge_output
```

▶ Open these tabs in the browser:
1. The app: https://neprx973j2.execute-api.us-east-1.amazonaws.com/
2. The three `open page` links printed above
3. AWS console → **Step Functions** → the `DebateStateMachine…` state machine
4. AWS console → **CloudWatch** → Dashboards → `DebatePolicyEngineStack-debates`
5. AWS console → **DynamoDB** → Tables → `DebatePolicyEngineStack-Debates…` → Explore items
6. VS Code with the project open

▶ Check your inbox (varshini7999@gmail.com): the decision-record emails should arrive.

If the stack was destroyed, run `./deploy.sh varshini7999@gmail.com` first (about 5 minutes).

---

## 1. Opening (1 minute)

**"My project is a Debate-to-Decision Policy Engine. You give it a hard question, for example 'Should our school ban phones in class?'. Two AI agents debate it. A Pro agent argues for, a Con agent argues against, and in every turn each one has to answer the other's last argument. They debate for a fixed number of rounds, three to five. Then a Judge agent scores every argument and the system gives a decision."**

**"The important word is *auditable*. The output is not just an answer, it is a decision record. That is a JSON document that contains every argument, every piece of evidence, every score, the rule that picked the winner, and the reasons why the losing side lost. Anyone can read it later and see exactly how the decision was made, and check that nobody changed it afterwards."**

**"It runs fully on AWS: API Gateway, Lambda, Step Functions, Bedrock with Claude, DynamoDB, SES for email, CloudWatch for monitoring, and it is deployed with one command using CDK."**

---

## 2. The architecture and the AWS services (3 minutes)

▶ Open [README.md](../README.md) and show the architecture diagram (or draw it).

**"Here is the architecture. I'll go from left to right."**

| Service | What I created | What to say |
|---------|----------------|-------------|
| **API Gateway (HTTP API)** | 1 API with 6 routes: `GET /` (the page), `POST /debates` (start), `GET /debates/{id}` (poll), `GET /debates/{id}/audit`, `GET /debates/{id}/validate`, `GET /config` | **"This is the front door. It serves the web page and the JSON API. It is throttled to 10 requests per second, because the demo has no login and I don't want anyone running up a Bedrock bill."** |
| **Lambda** | 7 functions: `ApiFn`, `ProFn`, `ConFn`, `JudgeFn`, `EmitFn`, `NotifyFn`, `MarkFailedFn`. All are Python 3.12 and share one code bundle | **"ApiFn handles the web requests. ProFn and ConFn each run one debate turn. JudgeFn scores, checks for bias and writes the verdict. EmitFn builds and validates the record. NotifyFn sends the email. MarkFailedFn records a failure if anything crashes."** |
| **Step Functions** | 1 state machine, `DebateStateMachine` | **"Step Functions is the conductor. It runs the rounds in a loop, then scoring, then the verdict, then the record, then the email. The round counter lives here, not inside the AI, so the AI can never decide to keep going. Every step has Retry and Catch."** |
| **Amazon Bedrock** | No resource created. The Lambdas call Claude Sonnet 4.6 through the `us.anthropic.claude-sonnet-4-6` inference profile | **"All three agents use the same model, Claude Sonnet 4.6, through Bedrock's Converse API. They differ only in their system prompts and tools. There is no API key anywhere: the Lambdas are allowed to call Bedrock through their IAM role."** |
| **IAM** | 8 roles (7 Lambdas + the state machine), each with least-privilege policies | **"Only the Pro, Con and Judge functions may call Bedrock, and only for this one model: the inference profile and the three regional model ARNs it routes to. Only ApiFn may start the state machine. Only NotifyFn may send email."** |
| **DynamoDB** | 1 table, pay-per-request, TTL 30 days | **"One table. Each debate is one partition. Inside it are the META item for status, one item per turn, one per score, the bias check, the verdict, the final record, and one item per audit event."** |
| **SES** | No new resource; uses the verified identity varshini7999@gmail.com; NotifyFn can send | **"When the record is ready, SES emails it as a JSON attachment. My account is in the SES sandbox, so recipients must be verified addresses."** |
| **CloudWatch** | 8 log groups (2-week retention), 1 dashboard, 2 alarms | **"Each Lambda logs here. The Emit function writes metrics like rounds executed, lookup failures, repairs and bias flags. One alarm fires if any debate fails. The second alarm fires if a record ever has more rounds than its cap, which should never happen."** |
| **CDK / CloudFormation** | 1 stack, `DebatePolicyEngineStack` | **"The whole thing is defined in Python CDK. One command builds and deploys it."** |
| **S3** | Uses the existing CDK bootstrap bucket only | **"The deployment uploads the Lambda code zip to the CDK assets bucket."** |

**Things I also did in AWS while building (say if asked):**
- Checked that the Bedrock inference profile is ACTIVE and which regions it routes to (us-east-1, us-east-2, us-west-2), so the IAM policy names exactly those.
- Checked the SES identities (5 verified) and that SES is in sandbox mode.
- Found the Bedrock quota: **10 requests per minute** for this model. This shaped the retry design (section 5).
- Deployed 4 times. Two of those deploys fixed real bugs found in live runs (section 9).
- Ran live tests: 1 normal debate, 7 chaos debates (**7/7 pass**) and 5 concurrent load debates (**5/5 pass** on the second run, after the fixes in section 9).
- Before this project I destroyed the old habitcoach stack.

---

## 3. What happens in one debate, step by step (2 minutes)

▶ Open the Step Functions console, click the latest execution, and show the graph. Or show the second diagram in the README.

**"Let me walk through one debate."**

1. **"The user fills in the form: question, optional background, rounds (3, 4 or 5) and email. The browser sends POST /debates."**
2. **"ApiFn validates the input. That's my input guardrail: the question must be 10 to 300 characters and contain real words, rounds must be 3 to 5, the email must be valid, and unknown fields are rejected. If it passes, it creates the debate in DynamoDB with status QUEUED and starts a Step Functions execution. The execution name is the debate id, so the same debate can't start twice. It returns 202 with the debate id at once."**
3. **"The page then polls GET /debates/{id} every 3 seconds and shows progress."**
4. **"In Step Functions: InitDebate sets round = 1. ProTurn runs the Pro agent, ConTurn runs the Con agent, NextRound adds one, and RoundCheck decides: if round ≤ cap AND round ≤ 5, loop again, otherwise leave the loop. That Choice state is the only way back into the loop."**
5. **"Inside a turn, the agent can call lookup_evidence up to 2 times, then must call submit_argument. On its 4th model call I force it to submit, so a turn can't run forever."**
6. **"After the last round, ScoreRounds scores every turn, one round at a time. The judge sees one argument at a time and is not told which side wrote it."**
7. **"BiasCheck is plain code. It checks whether the longer side is winning *because* it is longer. If so, it rescores the long arguments cut down to the same length."**
8. **"Verdict: code applies the rule. The higher total wins if the margin is at least 10%, otherwise the result is SYNTHESIS, a middle way. Then the Judge AI explains the decision and why the losing side lost."**
9. **"EmitRecord assembles the decision record, validates it against the JSON Schema, runs extra consistency checks, adds a SHA-256 hash, and only then saves it."**
10. **"Notify emails it. If the email fails, the debate still counts as complete."**
11. **"If any step crashes, Catch sends it to MarkFailed, which records FAILED and the reason in the audit log."**

---

## 4. The agents: brain, tools, memory (1.5 minutes)

▶ Open [src/debate/prompts.py](../src/debate/prompts.py).

**"There are three agents with distinct system prompts."**

- **"Pro and Con share one template with the side swapped. The rules: answer the opponent's latest argument first, make at most 4 claims, back claims with evidence, never invent evidence, and be concise, because the judge gives no credit for length."**
- **"The Judge has two modes. In score mode it scores one argument from 0 to 10 on evidence support, logical coherence and responsiveness, and counts unsupported claims. The prompt says length earns nothing. In verdict mode it is told the outcome is already decided and it must explain it without changing it."**

**"Tools: Pro and Con have lookup_evidence and submit_argument. The Judge has submit_score and submit_verdict. Forcing the output through a tool call means I always get structured JSON that I can validate."**

**"Memory: each agent keeps its own message history. Lambda is stateless, so before every turn I rebuild it from DynamoDB: the agent's own past arguments become 'assistant' messages and the opponent's arguments become 'user' messages. The long-term memory is the decision record in DynamoDB."**

**"The pattern is the Collaborative/Debate pattern, peers challenging each other, plus a judge for convergence. Convergence doesn't depend on the agents agreeing. The round cap ends the debate, and a fixed rule picks the outcome."**

---

## 5. The four reliability rules and the invariant (3 minutes)

**"The brief requires four reliability patterns and an invariant. Here is each one and where it lives."**

**1. Max iterations.** **"The round cap is enforced in three places: the Step Functions Choice state, the turn Lambda (it refuses a round above the cap), and the record schema (it only allows 3 to 5 rounds of exactly Pro then Con). There are also per-turn caps: 4 model calls, 2 lookups, 1,200 output tokens and 2,500 characters. Across the whole debate there's a cap of 12 lookups."**

**2. Error recovery.** **"lookup_evidence never throws. If the corpus fails, it returns status LOOKUP_ERROR with the message 'no evidence found', and the agent keeps arguing without evidence. Bedrock throttling is retried: first by the AWS client, up to 10 times, then by Step Functions, up to 10 times with waits growing to 90 seconds."**

**3. Guardrails.** **"Input: the API validates and trims. Output: every agent and judge output is validated against the JSON Schema. If it's invalid, I send the errors back once and ask for a fix, which is the 'repair'. If it's still invalid, I use a safe fallback: a placeholder argument scored 0, or a verdict explanation written by code. And the final record must pass the schema and the cross-checks or it's never stored."**

**4. Audit log.** **"Every event is a separate item in DynamoDB: each turn start and end, each model call with its token usage, each lookup with what it found, each invalid output, each score, the bias check, the verdict, the email and any injected fault. They have sequence numbers, so you can replay the order."**

**The invariant:**
- **"Stops deterministically:** the loop counter is in Step Functions, so the AI can't add rounds."
- **"Valid JSON that replays the chain:** schema validation plus cross-checks, for example that the totals add up, the outcome follows the rule, every cited evidence ID was really returned, and the hash matches."
- **"No length bias:** length caps, side-blind scoring, a rubric with no length credit, and a code check that rescores at equal length."

---

## 6. Live demo (4 minutes)

### 6.1 The normal flow
▶ Show the app tab. Fill in the form (don't submit, or submit and say it takes a few minutes). Then open the first prepared link.

**"Here's a finished debate. At the top is the decision: who won, the scores, the decision in plain words, why, and why the losing side lost. Below is the full debate round by round, with the sources each side used."**

▶ Click **Show decision record (JSON)**.
**"This is the raw decision record the user can download, and the same JSON was emailed."**

▶ Show the email in your inbox, with the attachment.

### 6.2 Show the round cap stopping the debate
▶ Step Functions console → the execution → graph view. Point at RoundCheck → ListRounds after the third ConTurn.
**"You can see it ran ProTurn and ConTurn exactly 3 times, and RoundCheck sent it out of the loop."**

▶ Terminal:
```bash
.venv/bin/python -m pytest tests/test_round_cap.py -v
```
**"These tests run the same state machine definition that is deployed, in a small local interpreter I wrote. For 3, 4 and 5 rounds the count is exact. Agents that never want to stop still stop. And even if someone tampered with the cap and set it to 9, it stops at 5 and fails safely instead of producing a long record."**

### 6.3 Force a failed lookup → "no evidence found"
▶ Open the second prepared link (`--faults lookup_evidence`).
**"Here I injected a fault into the evidence lookup. Every argument shows 'No evidence found', and the debate still completed with a valid record. It didn't crash."**

▶ Optional: open `…/debates/<id>/audit` and point at `LOOKUP_LOOKUP_ERROR` events with message "no evidence found".
**"Fault injection is a demo feature only. Normal users can't see it, and it's ignored unless the stack is deployed with FAULTS_ENABLED."**

### 6.4 Validate the JSON live
▶ Click **Download decision record** on the page, then in the terminal:
```bash
.venv/bin/python scripts/validate_record.py ~/Downloads/decision-record.json
```
**"VALID."** ▶ Now open the file, change one letter in any argument, save, and run it again.
**"INVALID: the integrity hash doesn't match. So you can't edit a record without it being detected."**

(Alternative: open `…/debates/<id>/validate` in the browser, which runs the same check on the server.)

### 6.5 Prove a long argument doesn't win
▶ Show the table in the README ("Live length-bias probe"), or run it live (it takes about 2 minutes because of the quota):
```bash
.venv/bin/python eval/length_bias_probe.py
```
**"I gave the real judge three versions on 5 topics: a short argument with evidence, a version 6 to 8 times longer that was weak, and the short one padded with filler. The short one won every time, 19 to 23 points against 3 to 6. Padding never raised the score; it went down every time."**

▶ Then:
```bash
.venv/bin/python -m pytest tests/test_length_bias.py -v
```
**"And here I deliberately used a fake judge that *is* biased, giving more points for more characters. My code check catches it, rescores at equal length, and the winner changes. So even a biased judge can't make length win."**

### 6.6 Malformed output repaired / fallback
▶ Open the third prepared link (`agent_output judge_output`). The page looks normal; show the JSON: `"output_status": "REPAIRED"` on R1-PRO and `"output_status": "FALLBACK"` on the verdict.
**"Here the first argument came back malformed. The system sent the errors back once and the model fixed it, so it's marked REPAIRED. The judge's explanation was broken twice, so the system wrote a fallback explanation from the scores, which still says why the loser lost. Both are logged."**

### 6.7 Bedrock with no API key
```bash
grep -rniE "api[_-]?key|secret|password" src infra || echo "nothing found"
```
**"No keys. The permission comes from IAM."** ▶ IAM console → Roles → `…ProFnServiceRole…` → show the policy: `bedrock:InvokeModel` on 4 ARNs only.

---

## 7. Every file, explained

Say this part only if they ask "walk me through the code", or pick the files they ask about. Order: entry → flow → helpers.

### Root files
| File | What it is | What to say |
|------|-----------|-------------|
| `app.py` | CDK entry point | **"It first builds the Lambda bundle, then creates the stack. That's why `cdk deploy` alone is enough."** |
| `cdk.json` | CDK settings | Tells CDK how to run `app.py`; default context `faults=true`. |
| `deploy.sh` | One-command deploy | **"It runs all tests first and refuses to deploy if any fail. Then it synthesizes the template, checks that the deployed state machine equals the tested one, uploads the code and deploys with CloudFormation. I use the AWS CLI for the upload because the CDK CLI times out on my network."** |
| `destroy.sh` | Tear down | Deletes the stack after you type 'delete'. |
| `requirements.txt` | Python packages | aws-cdk-lib, constructs, boto3, jsonschema, pytest. |
| `pytest.ini` | Test settings | Only look in `tests/`. |
| `README.md` | Main documentation | Diagrams, schema, how each criterion is met, deploy and demo steps. |

### `infra/stack.py`: the AWS resources
**"All AWS resources are defined here in about 120 lines."**
- `ddb.Table` creates the DynamoDB table (pk/sk, pay per request, TTL).
- The `fn(...)` helper makes each Lambda with its own log group and gives it read/write on the table.
- The `bedrock` policy statement gives InvokeModel on the inference profile and the 3 model ARNs, attached only to Pro, Con and Judge.
- The SES policy is attached only to Notify.
- `sfn.StateMachine` uses the definition from `asl.py`, with the Lambda ARNs substituted in.
- `apigw.HttpApi` creates the 6 routes plus the throttle override.
- `cw.Alarm` ×2 and `cw.Dashboard` set up monitoring.
- `CfnOutput` prints the URL, ARN, table name and dashboard link.

### `src/debate/`: the Lambda code (the core)
| File | What it does | Key points to say |
|------|-------------|-------------------|
| `config.py` | **All limits in one place** | **"Max 5 rounds, 2 turns per round, 2 lookups per turn, 12 per debate, 4 model calls per turn, 1,200 output tokens, 2,500 characters, the 10% synthesis margin, and the bias thresholds. These numbers are copied into every record, so the record proves which limits applied."** |
| `handlers.py` | **Lambda entry points** | `api_handler` routes HTTP requests. `validate_input` is the input guardrail. `create_debate` writes META and starts the execution. `pro_handler`/`con_handler` run a turn (and the `transient_error` fault). `judge_handler` has 3 modes. `emit_handler` writes metrics. `notify_handler` + `send_email` build the email with the JSON attached. `mark_failed_handler` records the failure. |
| `agents.py` | **Pro/Con turn loop** | `build_memory` rebuilds each agent's own history. `run_turn` checks the cap, is idempotent (if the turn already exists it returns it, which keeps retries safe), and checks the turn order. Then the bounded loop: call the model → run lookups → validate the submit → repair once → fallback. `truncate` cuts long text at a sentence boundary. It refuses to store a turn that fails its own schema. |
| `evidence.py` | **lookup_evidence** | Keyword search over the mock corpus, with synonyms (smartphone → phone). Needs a keyword match. Returns at most 3 items in a fixed order. **Never raises**: every failure becomes "no evidence found". It also enforces the per-turn and per-debate lookup limits. |
| `judge.py` | **Scoring, bias check, verdict** | `blind()` removes PRO/CON words. `score_argument` makes one Bedrock call, plus one repair; code computes the total. `score_round` scores both turns of a round. `length_stats`/`is_flagged`/`bias_check` are the length-bias guard and rescore at equal length. `verdict`: code computes the outcome and loser, the LLM explains, and `_check_verdict` validates. `_fallback_explanation` is used if the LLM fails twice. |
| `record.py` | **emit_decision_record** | `assemble` collects all items, counts repairs, fallbacks and faults, sets COMPLETED or DEGRADED, and adds the hash. `emit_decision_record` validates and refuses to store an invalid record (it raises, so Step Functions marks the debate FAILED). |
| `schema.py` | **Validation** | `validate` checks the JSON Schema (also for parts like one argument). `cross_check` checks the rules a schema can't express: rounds equal the requested number, turn ids match, char counts, cited evidence exists, totals are the sum of sub-scores, the verdict totals match, the outcome follows the rule, the reasons cite real turns, and the hash matches. `canonical_hash` is the SHA-256 of sorted-key JSON. |
| `asl.py` | **The state machine as data** | **"This one dictionary is deployed by CDK *and* run by my tests. So the round cap I test is exactly the round cap in AWS."** It defines Retry (patient for throttling, quick for Lambda errors), Catch → MarkFailed, and RoundCheck with two guards. |
| `prompts.py` | System prompts | Advocate template, judge score prompt, judge verdict prompt. |
| `tools.py` | Bedrock tool specs | The JSON input schemas for lookup_evidence, submit_argument, submit_score and submit_verdict, and which role gets which tools. |
| `llm.py` | Bedrock wrapper | `BedrockLLM.converse` builds the Converse request (temperature 0, max tokens, forced tool choice). Throttling and 5xx errors become `TransientError`, which Step Functions retries. Adaptive retries, up to 10. |
| `store.py` | DynamoDB access | `DynamoStore` handles real DynamoDB: JSON stored in a `data` attribute, an atomic audit sequence number, consistent reads, and a conditional put for idempotency. `MemoryStore` is the same interface in memory, for tests. `audit()` writes one audit event. |
| `sfn_local.py` | Local Step Functions interpreter | **"A small interpreter for the parts of the States Language I use: Pass, Task, Choice, Map, Retry, Catch, and the MathAdd and ArrayRange functions. It lets tests run the real definition without AWS."** |
| `local.py` | Local runner | Runs a whole debate on my laptop with the real handlers and ASL, an in-memory store, and either the fake or the real Bedrock. |

### Data, schema, UI
| File | What to say |
|------|-------------|
| `schemas/decision-record.schema.json` | **"The contract. Draft 2020-12. Every object is closed (no extra fields). Rounds are 3 to 5, each round is exactly [PRO, CON], scores are 0–10, there must be at least one losing-side reason citing turns, and a synthesis block appears only when the outcome is SYNTHESIS."** |
| `schemas/tool-specs.json` | Generated copy of the tool specs, for documentation. |
| `schemas/examples/decision-record.example.json` | A hand-made valid example used by the tests. |
| `data/evidence_corpus.json` | **"The mock evidence: 40 short facts on 10 topics, each with keywords and a stance. They're illustrative, not real citations. The brief allowed a mock corpus."** |
| `web/index.html` | **"The thin UI. A form, progress while it polls, and a clean result: the decision, why, why the loser lost, the debate with sources, and a JSON toggle and download. No login. It shows only what a user needs; testing tools like fault injection are in a separate script."** |

### Tests (`tests/`, 97 tests, ~2 seconds, no AWS needed)
| File | Proves |
|------|--------|
| `fakes.py` | A scripted fake Bedrock that looks up evidence, then submits. It can be told to misbehave: never submit, bad output, invented evidence, text only, or length-biased scoring. |
| `conftest.py` | Shared setup: the `run()` fixture runs a whole debate locally. |
| `test_round_cap.py` | **Gate 2**: exact rounds for 3/4/5; agents that never stop; bad round counts rejected; the handler refuses cap+1; tampered cap; the Choice has two guards; same input gives the same result. |
| `test_schema.py` | **Gate 2**: the schema is valid; example and generated records pass; the full chain replays; 15 broken records and 6 tampered records are rejected; the hash detects edits. |
| `test_failure_handling.py` | Re-citing your own earlier evidence is allowed, the opponent's is not; lookup failure → "no evidence found"; corpus crash; repair; fallback; invented evidence; score repair; judge fallback still explains the loser; transient retry; email failure; invalid record never stored; faults ignored when disabled; chaos at every fault point and all at once. |
| `test_limits.py` | Per-turn lookup and model-call caps, the debate-wide lookup cap, truncation, text-only replies forced back to the tool, limits recorded. |
| `test_length_bias.py` | The judge can't see sides; the rubric gives no length credit; a biased judge is caught and corrected; long ≠ win; short with evidence beats long without; the flag rule. |
| `test_api.py` | 11 kinds of bad input rejected; trimming; the status, audit and validate endpoints; 404s; page and config served. |
| `test_concurrency.py` | 8 debates at once, each with the right rounds, valid and deterministic. |
| `test_state_machine.py` | Every task retries and is caught; the loop has a single entry point; **the synthesized CloudFormation template equals asl.py**. |

### Scripts and evaluation
| File | What it does |
|------|-------------|
| `scripts/build_lambda.py` | Builds the Lambda zip folder: code + schema + corpus + page + jsonschema wheels for Linux. No Docker. |
| `scripts/run_local.py` | A full debate on your laptop against real Bedrock. |
| `scripts/demo.py` | **Presenter tool**: starts a deployed debate, optionally with faults, and prints the page link. |
| `scripts/chaos_test.py` | Live: one debate per fault point plus all at once; checks each is valid with exactly 3 rounds. |
| `scripts/load_test.py` | Live: 5 concurrent debates with 3/4/5 rounds; checks each stops at its own cap. |
| `scripts/export_submission.py` | Saves a deployed debate's record + audit log into `submission/`. |
| `scripts/validate_record.py` | Validates any record file from the command line. |
| `scripts/dump_tool_specs.py` | Regenerates `schemas/tool-specs.json`. |
| `scripts/remote.py` | Small HTTP client with retries, used by the scripts above. |
| `scripts/make_example_record.py` | Generated the example record. |
| `eval/length_bias_probe.py` | Live length-bias test (results in `eval/results/`). |
| `submission/` | The real decision record, its audit log and validation result from the deployed stack (plus one local run). |
| `docs/workflow-design.md` | The design document: workflow map, steps, agents, contracts, error plan, limits, bias guard, AWS diagram, test plan. |

---

## 8. Score-sheet checklist (how each mark is earned)

| Item | Where you show it |
|------|-------------------|
| **G1 Reliability** (≥3 of 4 working) | All 4: round cap (6.2), "no evidence found" (6.3), JSON validation and repair (6.4, 6.6), audit log (6.3 audit link) |
| **G2 Invariant proven by a test** | `pytest tests/test_round_cap.py tests/test_schema.py -v` |
| A1 Debate design (15) | Section 4: three distinct prompts, N rounds → scores → structured decision, judge converges |
| A2 Tools & contracts (10) | `tools.py`, `schemas/` |
| A3 Reliability (15) | Section 5 |
| A4 CDK, no API key, Bedrock via IAM (10) | `deploy.sh`, `infra/stack.py`, 6.7 |
| A5 README + diagram (5) | README |
| R1 Invariant under stress (15) | Schema tests + length-bias probe + chaos results |
| R2 Failure handling (12) | 6.3, 6.6, `test_failure_handling.py` |
| R3 Automated cap/schema test (10) | Gate 2 command |
| R4 Resource limits (8) | `config.py`, `record.limits`, `test_limits.py` |
| Bonus: Step Functions +4 | Console graph, Retry/Catch in `asl.py` |
| Bonus: Chaos +3 | `eval/results/chaos-*.json`: **7/7 PASS** on the live stack |
| Bonus: Load +2 | `eval/results/load-*.json`: **5/5 PASS**, 5 concurrent debates with 3/4/5 rounds, each stopped exactly at its cap |
| Bonus: CloudWatch +1 | The dashboard tab + 2 alarms |

---

## 9. "What was hardest?" and "What is faked?" (have these ready)

**Faked:**
**"The evidence corpus is a mock. It's 40 short, illustrative facts, searched by keywords, not a real search engine or real citations. The brief allowed this. Also, 'side-blind' scoring hides the labels, but the judge can still guess the side from the content."**

**Hardest (tell it as a story, examiners like real bugs):**
1. **"Making sure the AI is never the one deciding when to stop or who wins. I solved it by putting the round counter in Step Functions and making the outcome a fixed rule in code. The AI only explains."**
2. **"In my first live run, every argument came back broken. The audit log showed the model was hitting the 600-token output limit in the middle of writing its tool call, so fields were missing. My repair-and-fallback path worked, and the record was still valid, but every argument was a placeholder. I raised the limit to 1,200 and added a hint to the repair message when the output was cut off."**
3. **"On the first deploy, the Lambdas crashed on import. pip had skipped a dependency because it evaluated a Python-version condition against my laptop's Python 3.14 instead of Lambda's 3.12. I fixed it by listing that package explicitly."**
4. **"When I ran 12 debates at once, they all failed with ThrottlingException. My account's quota is only 10 Bedrock requests per minute. The system handled it correctly: each failure was caught, logged and marked FAILED. But I made the retries more patient: adaptive client retries, then Step Functions retries up to 60 seconds apart. After that, all 7 chaos debates passed."**
5. **"The load test showed my evidence rule was too strict. In later rounds the agents re-cited evidence they had found in their own earlier turns, and my validator rejected it, which caused needless repairs. I changed the rule: you may cite evidence returned to your own side in any of your turns, but never the opponent's. There's a test for both halves."**

**What makes a verdict auditable:**
**"Four things. First, completeness: every input to the decision is in the record, every argument, every lookup including failures, and every sub-score with its reason. Second, reproducibility: the winner comes from a published rule, so anyone can recompute it from the scores. Third, integrity: the SHA-256 hash and the cross-checks show nothing was changed or made inconsistent. Fourth, traceability: the audit log in DynamoDB has every event in order, with timestamps."**

---

## 10. Likely questions and short answers

- **"Why Step Functions and not one Lambda?"** **"One Lambda has a 15-minute limit and would hide the loop inside code. Step Functions makes the round cap visible and testable, gives Retry and Catch for free, and shows every step in the console."**
- **"What if the model ignores the tool and just writes text?"** **"I tell it to call the tool, and on the 4th call I force the tool choice. There's a test for that."**
- **"What stops the model inventing evidence IDs?"** **"Every cited ID must be one returned by a lookup in that same turn. If not, it's a validation error: one repair, then fallback. There's a test for that too."**
- **"Is the result deterministic?"** **"The structure is fully deterministic: the same number of rounds and turns, the same rule. The model runs at temperature 0, but LLM text can still vary slightly between runs. That's why the outcome comes from scores plus a fixed rule, and everything is recorded."**
- **"Why does a debate take minutes?"** **"My account quota is 10 Bedrock calls per minute, and a 3-round debate needs about 26 calls. With a quota increase it would take under a minute."**
- **"What does DEGRADED mean?"** **"The debate finished and the record is valid, but something went wrong along the way: a lookup error, a repair, a fallback or an injected fault. The audit summary counts them."**
- **"How do you know the deployed state machine is the tested one?"** **"There's a test that reads the CloudFormation template CDK generated and compares the state machine with asl.py. deploy.sh runs it on every deploy."**
- **"Security?"** **"No API keys; least-privilege IAM per function; input validation; API throttling; fault injection is off unless explicitly enabled; data expires after 30 days."**

---

## 11. After the presentation

```bash
./destroy.sh        # deletes everything so it stops costing money
```
