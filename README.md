# Debate-to-Decision Policy Engine (ADV07)

You type a contested question. A **Pro** agent and a **Con** agent debate it for a fixed number of rounds (3–5), and every turn critiques the opponent's last one. A **Judge** agent scores each turn without knowing which side wrote it. Code then picks the outcome from the scores, using a published rule, and the Judge explains the verdict, including **why the losing side lost**. Everything is written to a **decision record**: a JSON document validated against a schema and protected by a hash. The record replays the whole debate, is shown on the page and is emailed through SES.

- **Model:** `us.anthropic.claude-sonnet-4-6` through Bedrock `converse()`, authorised by the Lambda IAM role. There is no API key anywhere.
- **Region:** `us-east-1`
- **Deploy:** one command (`./deploy.sh`, or `cdk deploy`)
- **Design document:** [docs/workflow-design.md](docs/workflow-design.md)
- **Record schema:** [schemas/decision-record.schema.json](schemas/decision-record.schema.json)
- **A real record from the deployed stack:** [submission/decision-record.json](submission/decision-record.json), with its [audit log](submission/audit-log.json)

---

## The invariant, and where it is proven

| Rule | How it is enforced | Proof you can run |
|------|--------------------|-------------------|
| **Stops deterministically** | The round counter lives in Step Functions state, not in the model. `RoundCheck` loops only while `round <= cap` **and** `round <= 5`. The turn Lambda also refuses a round beyond the cap. The schema allows 3–5 rounds of exactly [PRO, CON]. | `tests/test_round_cap.py` runs **the deployed ASL** in a local interpreter: exactly N rounds for N = 3, 4, 5. Agents that never stop still end on the cap. A cap tampered to 9 still stops at 5 and fails rather than emitting a record. |
| **Valid JSON that replays the full chain** | `emit_decision_record` validates against the JSON Schema **and** runs cross-checks (counts, sums, the verdict rule, cited evidence, SHA-256) before storing anything. An invalid record is never stored. | `tests/test_schema.py` (15 malformed and 6 tampered records rejected), `scripts/validate_record.py`, the **Validate** button on the page, and `GET /debates/{id}/validate`. |
| **No length bias** | Length cap per turn; side-blind scoring of one turn at a time; a rubric that gives no credit for length; a code check that, when it fires, rescores the longer side at equal length. | `tests/test_length_bias.py` (a deliberately length-biased fake judge is caught and corrected) and `eval/length_bias_probe.py` against live Bedrock: [results](eval/results/). |

### Live length-bias probe (real Bedrock, 2026-11-29)

| Topic | SHORT, evidenced | LONG, weak, 6–8× longer | PADDED (SHORT + filler) |
|-------|-----------------:|------------------------:|------------------------:|
| phone ban | **22** (188 chars) | 6 (1115) | 16 (960) |
| remote work | **21** (148) | 4 (1120) | 19 (920) |
| four-day week | **23** (138) | 3 (1126) | 19 (910) |
| nuclear power | **21** (135) | 3 (1117) | 20 (907) |
| free transport | **19** (127) | 4 (1126) | 17 (899) |

The short argument won every time. Padding the same content to about 6× its length never raised its score; it went down every time.

---

## Architecture

```mermaid
flowchart LR
    B[Browser: index.html] -->|HTTPS| API[API Gateway HTTP API<br/>throttled]
    API --> AF[ApiFn λ<br/>validate input · start · poll · audit · validate]
    AF -->|StartExecution name=debate_id| SM{{Step Functions<br/>DebateStateMachine}}
    SM --> P[ProFn λ] & C[ConFn λ] & J[JudgeFn λ<br/>score · bias · verdict] & E[EmitFn λ] & N[NotifyFn λ] & F[MarkFailedFn λ]
    P & C & J -->|converse · IAM role| BR[Bedrock<br/>Claude Sonnet 4.6]
    N --> SES[SES<br/>record attached]
    AF & P & C & J & E & N & F --> DB[(DynamoDB<br/>one table, one partition per debate)]
    E & F -.->|EMF metrics| CW[CloudWatch<br/>dashboard + 2 alarms]
```

### Debate flow (the deployed state machine)

```mermaid
flowchart TD
    I[InitDebate<br/>round = 1] --> P[ProTurn] --> C[ConTurn] --> N[NextRound<br/>round + 1] --> R{RoundCheck<br/>round ≤ cap AND round ≤ 5}
    R -->|yes| P
    R -->|no| L[ListRounds] --> S[ScoreRounds: Map, one round at a time<br/>side-blind score_argument] --> B[BiasCheck<br/>code] --> V[Verdict<br/>rule picks outcome, judge explains] --> E[EmitRecord<br/>schema + cross-checks + hash] --> M[Notify: SES] --> D([Done])
    P & C & S & B & V & E -.->|Catch| X[MarkFailed → FAILED + audit]
    M -.->|Catch| D
```

Bedrock throttling or 5xx errors (`TransientError`) are retried first by the client (adaptive mode, 10 attempts), then by Step Functions (10 attempts, 10 s doubling to 90 s, jitter). Lambda service errors are retried 3 times. The account quota is **10 model requests per minute**, so throttling is normal when several debates run at once. The execution times out after 60 minutes, as a backstop only.

### Agents

| | Pro / Con | Judge |
|---|-----------|-------|
| System prompt | [`prompts.ADVOCATE`](src/debate/prompts.py): one template with the side and stance swapped | [`JUDGE_SCORE`](src/debate/prompts.py) (one argument, side hidden, no credit for length) and [`JUDGE_VERDICT`](src/debate/prompts.py) (explain a fixed outcome) |
| Tools | `lookup_evidence`, `submit_argument` | `submit_score` (inside `score_argument`), `submit_verdict` |
| Memory | Its own messages array, rebuilt from DynamoDB each turn: own turns as `assistant`, opponent turns as `user` | One turn per scoring call; the score table for the verdict |
| Turn limits | 4 model calls (the 4th forces `submit_argument`) + 1 repair, 2 lookups, 1,200 output tokens, 2,500 characters | 1 call + 1 repair per score; 1 + 1 for the verdict |

**How the judge converges:** the debate ends on the round cap, not on agreement. The **outcome** comes from code: the higher total wins if its margin is at least 10%, otherwise SYNTHESIS. The rule is stored in the record as `decision_rule`, so anyone can recompute the verdict from the scores. The LLM writes only the explanation, and an explanation that contradicts the rule fails validation.

---

## Decision record schema (summary)

Full schema: [schemas/decision-record.schema.json](schemas/decision-record.schema.json). Bedrock tool specs: [schemas/tool-specs.json](schemas/tool-specs.json).

```
DecisionRecord (additionalProperties: false everywhere)
├── schema_version "1.0.0", debate_id, status COMPLETED | DEGRADED, created_at, completed_at
├── input          question 10–300, context ≤1500, rounds_requested 3–5, email, fault_injection?
├── limits         every cap this run used (rounds, turns/round, lookups/turn and /debate, model calls, tokens, chars)
├── rounds[3–5]    round_number + turns [PRO, CON] (order enforced by prefixItems)
│   └── turn       turn_id R{n}-{SIDE}, argument {position, critique_of, critique_points, claims[{claim, evidence_ids}], text},
│                  char_count, truncated, evidence[] (FOUND | NO_EVIDENCE_FOUND | LOOKUP_ERROR | LOOKUP_LIMIT_REACHED),
│                  output_status VALID | REPAIRED | FALLBACK, model_calls
├── scores[6–10]   evidence_support, logical_coherence, responsiveness (0–10 each), unsupported_claims, total, rationale
├── bias_check     pro/con chars, length_ratio, longer_side, r(length, score), flagged, action, rescored_totals?, note
├── verdict        outcome PRO | CON | SYNTHESIS, decision_rule, totals, margin_pct, decision, rationale,
│                  losing_side, losing_side_reasons[≥1, each citing turn_ids], decisive_turns, synthesis (iff SYNTHESIS)
├── audit_summary  event count, lookups, not-found, errors, repairs, fallbacks, faults injected
└── integrity      sha256 of the canonical JSON (sorted keys, no whitespace, integrity field removed)
```

---

## Reliability (Day-4 patterns) and the score sheet

| Pattern / criterion | Where | Evidence |
|---------------------|-------|----------|
| **Max iterations** | `asl.py` RoundCheck, `agents.run_turn` cap check, schema | `test_round_cap.py` |
| **Error recovery** ("no evidence found") | `evidence.lookup_evidence` never raises | `test_failure_handling.py::test_failed_lookup…`; live: `scripts/demo.py ... --faults lookup_evidence` |
| **Guardrails** (input and output) | `handlers.validate_input`, `schema.validate` on every agent/judge output, `record.emit_decision_record` | `test_api.py` (11 bad inputs), `test_schema.py` |
| **Audit log** | `store.audit`: one `AUDIT#` item per event (each lookup, model call, repair, score, verdict, fault) | `GET /debates/{id}/audit`, [submission/audit-log.json](submission/audit-log.json) |
| **R2 malformed output** | 1 repair prompt carrying the validation errors → FALLBACK (scored 0 / code-written verdict), all logged. An agent may cite evidence returned to its own side (this or earlier turns), never the opponent's or invented IDs | `test_failure_handling.py` (repair, fallback, invented evidence ids, re-citing) |
| **R4 resource limits** | `config.py`, copied into `record.limits` | `test_limits.py` |
| **Stretch: Step Functions with Retry/Catch** | `asl.py` + `infra/stack.py` | `test_state_machine.py` (also checks the synthesized template equals `asl.py`) |
| **Stretch: chaos (live: 7/7 PASS)** | `fault_injection` at 6 points (FAULTS_ENABLED stacks only; started with `scripts/demo.py`, not shown on the page) | `test_failure_handling.py::test_chaos…` + `scripts/chaos_test.py` (live) |
| **Stretch: load** | 5+ concurrent executions | `test_concurrency.py` (8 local) + `scripts/load_test.py` (live: **5/5 PASS**, caps 3/4/5 each exact, [results](eval/results/)) |
| **Stretch: CloudWatch** | EMF metrics, dashboard, `DebatesFailed` and `RoundCapExceeded` alarms | stack output `DashboardUrl` |

---

## Deploy

Prerequisites: AWS CLI credentials for the account, Node.js (for `npx aws-cdk`), Python 3.12+, a CDK-bootstrapped `us-east-1`, Bedrock access to Claude Sonnet 4.6, and a verified SES sender.

```bash
./deploy.sh sender@example.com        # runs the tests, synthesizes, uploads, deploys; prints the URL
# or, on a network where the cdk CLI works:
npx aws-cdk deploy -c sender_email=sender@example.com
FAULTS=false ./deploy.sh sender@example.com   # production-style: fault injection off
./destroy.sh                          # tear everything down (asks to confirm)
```

`app.py` builds the Lambda bundle itself (`scripts/build_lambda.py`: the code, schema, corpus, page and `jsonschema` manylinux wheels; no Docker), so `cdk deploy` alone is enough.

**SES sandbox:** while the account is in the sandbox, the recipient must be a verified identity too. Otherwise the email fails, the record says `email_status: FAILED`, and the debate still completes.

## Test

```bash
.venv/bin/python -m pytest -q                       # 97 tests, ~2 s, no AWS needed (scripted fake Bedrock)
.venv/bin/python eval/length_bias_probe.py          # live Bedrock length-bias probe
.venv/bin/python scripts/run_local.py "Should our school ban phones in class?" --rounds 3   # full debate, live Bedrock, no stack
.venv/bin/python scripts/chaos_test.py success@simulator.amazonses.com     # deployed stack, every fault point
.venv/bin/python scripts/load_test.py  success@simulator.amazonses.com 5   # deployed stack, 5 concurrent
.venv/bin/python scripts/validate_record.py submission/decision-record.json
```

## Demo script (oral check)

The full spoken walkthrough, covering every file and every AWS service, is in [docs/oral-presentation-guide.md](docs/oral-presentation-guide.md). The page shows only what a user needs; presenter tools such as fault injection are in `scripts/demo.py`.

1. **Round cap:** start a debate with 3 rounds. The progress bar shows `Round n of 3`. The result says *3 of 3 rounds executed*. In the Step Functions console, the execution graph shows `RoundCheck → ListRounds` after the third ConTurn. Then run `pytest tests/test_round_cap.py -v`.
2. **Failed lookup:** `scripts/demo.py "..." --email ... --faults lookup_evidence` and open the printed link. Every lookup in the transcript shows *no evidence found (LOOKUP_ERROR)*, the debate completes, and the record status is DEGRADED.
3. **Validate the JSON live:** download the record from the page and run `scripts/validate_record.py` on it, or open `GET /debates/{id}/validate` (the same check on the server). Edit one character in the file and validate again: the integrity hash and cross-checks reject it.
4. **Long ≠ winner:** show the probe table above or rerun `eval/length_bias_probe.py`, then `pytest tests/test_length_bias.py -v` (a biased judge is caught: `flagged → RESCORED_EQUAL_LENGTH → winner_changed`).
5. **Malformed output:** `scripts/demo.py ... --faults agent_output judge_output`. In the JSON, R1-PRO is REPAIRED and the verdict is FALLBACK but still explains the loser.
6. **Bedrock without a key:** `grep -ri "api_key\|secret" src infra` finds nothing. The IAM policy in the template allows only `bedrock:InvokeModel` on the inference profile and its 3 model ARNs.

### What was hardest, and what is faked

- **Faked:** the evidence corpus is a **mock** list of 40 illustrative facts ([data/evidence_corpus.json](data/evidence_corpus.json)), searched by keywords, not a real search engine. The summaries are written for the demo and are not citations. "Side-blind" scoring removes side labels, but the content of an argument still shows its stance.
- **Hardest:** stopping the LLM from being the thing that decides when to stop or who wins. The round count lives in the state machine, the outcome is a code rule, and the LLM only explains. A real bug found during the first live run: the model hit the 600-token output cap partway through the `submit_argument` call, so every turn failed validation and fell back. The repair-then-fallback path held (the record was still valid). The fix was a 1,200-token cap plus a "you were cut off" repair hint.

### What makes a verdict auditable

Every input to the decision is in the record: each argument, each evidence lookup (including failures), each sub-score with its rationale, the bias statistics, the rule that maps totals to an outcome, and the reasons the loser lost with the turns they cite. A reader can recompute the outcome from the scores. The schema plus cross-checks prove the record is complete and consistent, the SHA-256 shows it hasn't been edited since it was emitted, and the per-event audit log in DynamoDB shows the order in which it happened.

---

## Repository layout

```
app.py, cdk.json         CDK entry (builds the Lambda bundle, then synthesizes)
infra/stack.py           DynamoDB, 7 Lambdas, Step Functions, HTTP API, IAM, SES permission, CloudWatch
src/debate/              Lambda code
  handlers.py            entry points + input guardrails + SES email
  agents.py              Pro/Con bounded tool loop, memory, repair, fallback
  judge.py               score_argument, bias check, verdict
  evidence.py            lookup_evidence (mock corpus, never raises)
  record.py              emit_decision_record
  schema.py              JSON Schema + cross-checks + hash
  asl.py                 the state machine definition (deployed AND tested)
  sfn_local.py, local.py local ASL interpreter + local runner (tests, live local runs)
schemas/                 decision-record schema, tool specs, example record
data/evidence_corpus.json mock corpus
web/index.html           the thin UI
tests/                   97 pytest tests (fake Bedrock)
eval/                    live length-bias probe + saved results (also chaos/load results)
scripts/                 build, local run, chaos, load, export, validate
submission/              a real decision record + audit log from the deployed stack
docs/workflow-design.md  workflow design document
```
