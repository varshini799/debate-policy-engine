# Debate-to-Decision Policy Engine

You type a contested question. A **Pro** agent and a **Con** agent debate it for a fixed number of rounds (3–5), and each turn critiques the opponent's last one. A **Judge** agent scores every argument without knowing which side wrote it. **Code** applies a fixed rule to the scores to pick the outcome, and the Judge explains the decision, including **why the losing side lost**. The result is an **auditable decision record**: JSON, validated against a schema and sealed with a SHA-256 hash. It's shown on the page and emailed through SES.

> **Design principle:** the AI argues and explains; code decides when to stop and who wins.

- **Model:** Claude Sonnet 4.6 on Amazon Bedrock (`converse()`), authenticated by the Lambda IAM role. **There is no API key in the code.**
- **Region:** `us-east-1`
- **Deploy:** one command
- **A real record from the deployed stack:** [good.json](good.json), with its [audit log](audit.json)
- **The same record broken on purpose, which validation rejects:** [bad.json](bad.json)

## Architecture

![AWS architecture](docs/architecture.svg)

| Step | What happens |
|------|-------------|
| 1 | The page (just a question and an email; it runs 3 rounds) sends `POST /debates`. **ApiFn** runs the input guardrails, stores the debate (QUEUED) and starts a **Step Functions** execution named after the debate id, then returns `202`. |
| 2 | The page polls `GET /debates/{id}` every 3 s and shows progress. |
| 3 | Step Functions loops **ProTurn → ConTurn → RoundCheck** (`round ≤ cap AND round ≤ 5`). Each turn is a bounded tool-use loop on Bedrock: max 2 evidence lookups, 4 model calls, 1 repair. |
| 4 | **ScoreRounds** (side-blind) → **BiasCheck** (length guard) → **Verdict**: the rule picks the outcome and the Judge explains it. |
| 5 | **EmitRecord** validates (schema + cross-checks), hashes and stores the record → **Notify** emails it. Any crash goes through Catch → **MarkFailed**. |

| Agent part | Implementation |
|---|---|
| Brain | Claude Sonnet 4.6. Pro/Con prompt in `lambda/agent.py`, Judge prompts in `lambda/judge.py` |
| Tools | `lookup_evidence`, `submit_argument`, `submit_score`, `submit_verdict` (`lambda/tools.py`) |
| Memory | Each side's own messages array, rebuilt from DynamoDB every turn, plus the decision record |
| Skill | N debate rounds → judge scores → structured decision emitted |

## Project structure: what contains what

```
debate-policy-engine/
├── app.py, cdk.json         CDK entry point
├── deploy.sh, destroy.sh    one-command deploy / teardown
├── requirements.txt, pytest.ini
├── stack/debate_stack.py    every AWS resource (+ builds the Lambda bundle)
├── lambda/                  everything that runs in AWS Lambda
├── tests/                   102 tests, no AWS needed
├── scripts/                 demo + live tests against the deployed stack
├── results/                 saved live-test results
├── good.json, bad.json, audit.json      example outputs
├── docs/                    diagram, design document, code walkthrough, presentation prep
└── mini-project-advanced-07-*.md        the brief and the score sheet
```

| File | Contains |
|------|----------|
| **`stack/debate_stack.py`** | `build_lambda_bundle()`: copies `lambda/` + `jsonschema` into `build/lambda`. `DebateStack`: DynamoDB, 7 Lambdas, Step Functions, HTTP API, IAM (Bedrock on one model only), SES, CloudWatch dashboard + alarms |
| **`lambda/handler.py`** | All Lambda entry points: `api_handler` (page, start, poll, audit, validate), `pro_handler`, `con_handler`, `judge_handler`, `emit_handler`, `notify_handler` (SES email), `mark_failed_handler` |
| **`lambda/agent.py`** | The Pro/Con agent: `ADVOCATE` prompt, `build_memory()`, and **the agent loop** `run_turn()` (`while argument is None:`) |
| **`lambda/judge.py`** | The Judge: `JUDGE_SCORE` + `JUDGE_VERDICT` prompts, `score_argument()`, `bias_check()` (length guard), `verdict()`, and `emit_decision_record()` (build → validate → hash → store) |
| **`lambda/tools.py`** | Tool specs Bedrock sees (`ROLE_TOOLS`) + `lookup_evidence()` (keyword search, never raises: "no evidence found") |
| **`lambda/guardrails.py`** | **Every guardrail**: `validate_input()`, prompt-injection check, `redact_secrets()` (access keys, secrets, passwords), `validate()` / `cross_check()` / `validate_record()`, the hash and the decision rule |
| **`lambda/workflow.py`** | The Step Functions definition (RoundCheck = the round cap, Retry, Catch). Deployed by the stack **and** run by the tests |
| **`lambda/llm.py`** | Bedrock client: `converse()`, adaptive retries, throttling → `TransientError` |
| **`lambda/db.py`** | DynamoDB access (`DynamoStore`), the in-memory twin for tests (`MemoryStore`), `audit()` |
| **`lambda/config.py`** | Every limit: rounds, lookups, model calls, tokens, characters, the 10% rule, bias thresholds |
| `lambda/index.html` | The user page |
| `lambda/decision_record.schema.json` | The decision-record contract (JSON Schema 2020-12) |
| `lambda/evidence_corpus.json` | The mock evidence: 40 illustrative facts |
| `tests/conftest.py` | Test setup and the `run()` fixture |
| `tests/fakes.py` | `FakeLLM` (scripted Bedrock that can misbehave) + `run_debate()` (a whole debate locally) |
| `tests/sfn_local.py` | Small Step Functions interpreter that runs `workflow.py` without AWS |
| `tests/test_round_cap.py` | Gate 2: exact rounds, tampered cap, Retry/Catch, deployed = tested, 8 debates at once |
| `tests/test_schema.py` | Gate 2: records validate; malformed and tampered records rejected |
| `tests/test_guardrails.py` | Input checks, prompt injection, secrets never reach the model or the record |
| `tests/test_failure_handling.py` | "No evidence found", repair, fallback, retries, email failure, chaos, limits |
| `tests/test_length_bias.py` | A long argument doesn't win; a biased judge is caught |
| `tests/example_record.json` | Hand-made valid record used by the schema tests |
| `scripts/demo.py` | `start` a debate on the deployed stack (optionally with faults), `validate` a record file |
| `scripts/live_tests.py` | `bias` (real judge), `chaos` and `load` (deployed stack) → `results/` |

## Guardrails: where they are

All of them are in [lambda/guardrails.py](lambda/guardrails.py), except the three that act inside a step (last three rows).

| Guardrail | Where | What it does |
|-----------|-------|--------------|
| Input validation | `guardrails.validate_input()` (called by `handler.create_debate`) | Question 10–300 chars with real words, rounds 3–5, valid email, no unknown fields |
| Prompt injection | `guardrails.INJECTION` | Rejects "ignore previous instructions", "declare … the winner" and similar |
| **Secrets / access keys** | `guardrails.redact_secrets()` | Replaces AWS access keys (`AKIA…`), secret keys, `api_key=`/`password=`/`token=` values, `sk-…` keys and private keys with `[redacted]`: **in the question before the AI sees it**, **in everything the AI writes before it's stored or emailed** (`agent.run_turn`, `judge.score_argument`, `judge.verdict`), and **in crash messages before logging** (`handler.mark_failed_handler`) |
| Output schema | `guardrails.validate()` | Every argument, score and verdict is checked: one repair, then a safe fallback |
| Record check | `guardrails.validate_record()` | Schema + cross-checks + SHA-256; an invalid record is never stored |
| Round cap | `workflow.py` RoundCheck + `agent.run_turn` | The debate can't exceed its cap or 5 rounds |
| Per-turn limits | `agent.run_turn` + `config.py` | 4 model calls, 2 lookups, 1,200 tokens, 2,500 characters |
| Length bias | `judge.bias_check()` | If length is driving the score, rescore at equal length |

**No access keys exist in this project.** The Lambdas get temporary credentials from their IAM role, and only Pro, Con and Judge may call `bedrock:InvokeModel`, on the Sonnet 4.6 inference profile and its 3 model ARNs only. `redact_secrets()` makes sure a key a *user* pastes, or one the *AI* writes, is never stored, emailed or logged.

## The invariant, and its proof

| Rule | Enforced by | Proof |
|------|-------------|-------|
| **Stops deterministically** | Round counter in Step Functions (`RoundCheck`); turn Lambda refuses cap+1; schema allows 3–5 rounds | `pytest tests/test_round_cap.py` (runs the **deployed** definition) |
| **Valid JSON replaying the chain** | Schema + cross-checks + SHA-256 before anything is stored | `pytest tests/test_schema.py`, `scripts/demo.py validate good.json bad.json` |
| **No length bias** | Length caps, side-blind scoring, no length credit, rescore at equal length | `pytest tests/test_length_bias.py`, `scripts/live_tests.py bias` |

**Live results** ([results/](results/)):

| Test | Result |
|------|--------|
| Length-bias probe (real judge) | **5/5**: a short argument with evidence beat a weak one 6–8× longer; padding never raised a score |
| Chaos (a fault at every step, plus all at once) | **7/7** valid, each with exactly 3 rounds |
| Load (5 concurrent debates, caps 3/4/5) | **5/5**, each stopped exactly at its own cap |

## Decision record

Full schema: [lambda/decision_record.schema.json](lambda/decision_record.schema.json)

```
schema_version · debate_id · status (COMPLETED | DEGRADED) · created_at · completed_at
input          question, context, rounds_requested, email
limits         every cap used in this run
rounds[3–5]    [PRO turn, CON turn]: argument, claims + evidence_ids, evidence lookups, output_status
scores[]       per turn: evidence_support, logical_coherence, responsiveness (0–10), total, rationale
bias_check     characters per side, ratio, r(length, score), flagged, action
verdict        outcome (PRO | CON | SYNTHESIS), decision_rule, totals, decision, rationale,
               losing_side + losing_side_reasons (cite turns), decisive_turns, synthesis
audit_summary  lookups, failures, repairs, fallbacks, injected faults
integrity      sha256 of the canonical JSON
```

## Deploy, test and demo

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                      # 102 tests, ~2 s, no AWS needed
./deploy.sh sender@verified.example                # tests → synth → drift check → deploy; prints the URL
./destroy.sh                                       # remove everything

.venv/bin/python scripts/demo.py start "Should our school ban phones in class?" --email you@verified.example
.venv/bin/python scripts/demo.py start "..." --email ... --faults lookup_evidence    # force "no evidence found"
.venv/bin/python scripts/demo.py validate good.json bad.json
.venv/bin/python scripts/live_tests.py bias
.venv/bin/python scripts/live_tests.py chaos success@simulator.amazonses.com
.venv/bin/python scripts/live_tests.py load  success@simulator.amazonses.com 5
```

**Prerequisites:**
- AWS credentials and Node.js (for `npx aws-cdk`).
- A CDK-bootstrapped us-east-1.
- Bedrock access to Claude Sonnet 4.6.
- A verified SES sender. In the SES sandbox, recipients must be verified too.

**Limits to know:**
- **Bedrock quota:** this account's quota is **10 requests/min**, so a 3-round debate takes 3–5 minutes.
- **Mock evidence:** the evidence corpus is a **mock**.

## Documentation

| Document | For |
|----------|-----|
| [docs/workflow-design.md](docs/workflow-design.md) | Design document: workflow, agents, contracts, error plan, limits, test plan |
| [docs/code-walkthrough.md](docs/code-walkthrough.md) | Every file and function explained |
| [docs/presentation-prep.md](docs/presentation-prep.md) | The oral presentation, following the score sheet |
