# Workflow Design: Debate-to-Decision Policy Engine (ADV07)

**Status:** v1.0, built and deployed · 2026-11-29 · Model `us.anthropic.claude-sonnet-4-6` · Region `us-east-1`

Section 11 lists the design decisions (all now decided).

---

## 1. What the system does

A user submits a contested question through a web form. A **Pro** agent and a **Con** agent argue in fixed rounds, and each turn critiques the opponent's last turn. A **Judge** agent scores every turn and explains the verdict. The system then writes a **decision record**: a JSON document that replays the whole debate, every score and the judge's reasoning, including why the losing side lost. The page polls for the result, and the record is also emailed through SES.

### The invariant (what must always hold)

| # | Rule | How it is enforced | How it is proven |
|---|------|--------------------|------------------|
| I1 | The debate stops deterministically | Round count fixed at submit time (3–5). The loop counter lives in Step Functions state, not in the model. A model can't add a round. | `test_round_cap.py`: asks for 3 rounds with stubbed agents that always "want to continue", then asserts exactly 3 rounds and 6 turns. The schema also limits `rounds` to 3–5 items and each round to exactly 2 turns. |
| I2 | The output is valid JSON that replays the full chain | `emit_decision_record` validates against [decision-record.schema.json](../schemas/decision-record.schema.json) plus cross-field checks before storing anything. An invalid record is never stored or emailed as valid. | `test_schema.py`: validates the example and a live record, and checks that 12+ malformed records are rejected. |
| I3 | The judge can't win a side over on length alone | Per-turn character cap, side-blind scoring per turn, a rubric with no length credit, and a code-side bias check that rescores at equal length when it fires (section 8). | `test_length_bias.py` (code guard, stubbed) and `eval/length_bias_probe.py` (live Bedrock: a padded weak argument vs a short strong one). |

---

## 2. Workflow map

```mermaid
flowchart TD
    U[User: index.html form] -->|POST /debates| S[ApiFn Lambda<br/>validate input]
    S -->|400 + reasons| U
    S -->|write META status=QUEUED| D[(DynamoDB)]
    S -->|StartExecution name=debate_id| SF{{Step Functions: DebateStateMachine}}
    S -->|202 debate_id| U
    U -.->|GET /debates/id every 3 s| P[ApiFn Lambda] -.-> D

    subgraph SF_LOOP [State machine]
      direction TB
      I[InitDebate<br/>round=1, cap=rounds_requested] --> PRO[ProTurn Lambda]
      PRO --> CON[ConTurn Lambda]
      CON --> INC[NextRound<br/>round = round + 1]
      INC --> C{round <= cap?}
      C -->|yes| PRO
      C -->|no| SC[ScoreRounds: Map over rounds, one at a time<br/>judge score_argument per turn]
      SC --> BC[BiasCheck Lambda<br/>pure code]
      BC --> J[JudgeVerdict Lambda]
      J --> E[EmitRecord Lambda<br/>validate + hash + store]
      E --> M[SendEmail SES]
      M --> OK([COMPLETED / DEGRADED])
    end

    SF --> I
    PRO & CON & SC & J & E -.->|Catch: States.ALL| F[MarkFailed<br/>status=FAILED + audit event]
    M -.->|Catch| OK
```

Every task writes an audit event to DynamoDB (`AUDIT#` items) before it returns, so a crash still leaves a trail up to the step that failed.

---

## 3. Step-by-step breakdown

| # | Step | Actor | Input | Output | Fails how → what happens |
|---|------|-------|-------|--------|--------------------------|
| 1 | Submit form | Browser | question, context, rounds, email | `POST /debates` | Browser checks required fields first |
| 2 | Validate input | `ApiFn` Lambda | request body | 202 `{debate_id, status_url}` or 400 | Schema `debateInput` fails → 400 listing the problems; nothing stored |
| 3 | Create debate | `ApiFn` Lambda | valid input | `META` item `QUEUED`, execution started | DynamoDB/SFN error → 500, logged; no orphan because the execution name = `debate_id` |
| 4 | Init | SFN Pass | input | `{round:1, cap:N}` | — |
| 5 | Pro turn | `pro` Lambda | debate_id, round | `TURN#R{n}-PRO` item | Lookup fails → "no evidence found" and the turn continues. Bad output → 1 repair → FALLBACK. Bedrock throttle → botocore adaptive retry ×10, then SFN Retry ×10 (10 s, doubling, max 90 s) |
| 6 | Con turn | `con` Lambda | debate_id, round | `TURN#R{n}-CON` item | same as step 5 |
| 7 | Round check | SFN Choice | round, cap | loop or exit | Pure comparison; can't fail open |
| 8 | Score turns | `judge` Lambda (`mode=score`) in a Map over rounds, MaxConcurrency 1 | one turn at a time, side hidden | `SCORE#R{n}-{SIDE}` | Invalid score → 1 repair → FALLBACK score (all zero, `output_status=FALLBACK`) |
| 9 | Bias check | `judge` Lambda (`mode=bias`), pure code | all turns + scores | `bias_check` object; may trigger an equal-length rescore | — |
| 10 | Verdict | `judge` Lambda (`mode=verdict`) | score table + turns | `verdict` | Outcome comes from the code rule; LLM writes the explanation. Invalid → repair → code FALLBACK explanation |
| 11 | Emit record | `emit` Lambda | everything in DynamoDB | `RECORD` item, status COMPLETED/DEGRADED | Schema fails after repair → status FAILED with the validation errors in the audit log |
| 12 | Email | SFN SES SDK task | record summary + JSON attachment link | email sent | Catch → `email_status=FAILED` in META; debate still COMPLETED |
| 13 | Poll | `ApiFn` Lambda | debate_id | status, current round, record when ready | Unknown id → 404 |

---

## 4. Agent design

All three agents use the same model through Bedrock `converse()`, with `temperature=0` and different system prompts and tool sets.

| | Pro | Con | Judge |
|---|-----|-----|-------|
| **Brain** | Advocate for the proposal | Advocate against it | Neutral assessor; does not argue |
| **Tools** | `lookup_evidence`, `submit_argument` | `lookup_evidence`, `submit_argument` | `score_argument`, `submit_verdict` |
| **Memory** | Own messages array, rebuilt from DynamoDB each turn: own past turns as `assistant`, opponent turns as `user` | same | Sees no conversation; gets one turn per scoring call, then the score table for the verdict |
| **Sees the other side's identity?** | yes | yes | **no** during scoring (side labels removed) |
| **Turn ends when** | it calls `submit_argument`, or the model-call cap is hit and `toolChoice` forces `submit_argument` | same | forced tool call every time |

### System prompt outlines

**Pro / Con** (one template, `{SIDE}` and `{STANCE}` swapped):
> You argue {STANCE} on: "{question}". Context: {context}. This is round {n} of {N}.
> Each turn: (1) answer the opponent's latest argument directly in `critique_points`, (2) make at most 4 claims, (3) back claims with `lookup_evidence`; you may call it at most 2 times.
> If a lookup returns NO_EVIDENCE_FOUND, do not invent facts: argue from reasoning and leave `evidence_ids` empty.
> Be concise. Arguments over {max_chars} characters are cut off, and the judge does not reward length.
> Finish by calling `submit_argument`.

**Judge (score mode):**
> You score ONE debate argument. You do not know which side wrote it.
> Score 0–10 each: evidence_support (cited evidence really supports the claim), logical_coherence, responsiveness (engages the opponent's strongest point).
> Length, repetition, confident tone and number of claims earn nothing. A short argument with one well-supported point beats a long one with many unsupported points.
> Count unsupported claims. Give a rationale under 600 characters. Call `submit_score`.

**Judge (verdict mode):**
> The outcome is {outcome}, decided by the rule: higher total wins if the margin is at least 10%, otherwise SYNTHESIS. Do not change it.
> Explain the decision, why {losing_side} lost (cite turn_ids), and which turns were decisive. For SYNTHESIS, say what you take from each side. Call `submit_verdict`.

### How the judge converges

Convergence does not depend on the agents agreeing. The round cap ends the debate. The **outcome** is computed by code from the per-turn totals (a deterministic, documented rule stored in the record as `decision_rule`), and the judge LLM only explains it. So the same scores always give the same outcome, and a reader can recompute the verdict from the record.

---

## 5. Tools and data contracts

Full definitions: [decision-record.schema.json](../schemas/decision-record.schema.json) (all records) and [src/debate/tools.py](../src/debate/tools.py) (Bedrock tool specs).

| Tool | Kind | Input | Output (`$defs`) | Never does |
|------|------|-------|------------------|------------|
| `lookup_evidence` | Code, mock corpus (`data/evidence_corpus.json`, ~40 items tagged by topic) | `claim: string` | `evidenceResult` (status FOUND / NO_EVIDENCE_FOUND / LOOKUP_ERROR / LOOKUP_LIMIT_REACHED) | raise an exception to the agent |
| `score_argument` | Bedrock | `argument`, `evidence[]`, `opponent_previous?` | `argumentScore` (3 sub-scores 0–10, total 0–30) | see the side name or turn id |
| `emit_decision_record` | Code (+ the Bedrock verdict text it is given) | `rounds[]`, `verdict` | `DecisionRecord` | store a record that fails validation |

### Decision record outline

```
DecisionRecord
├── schema_version, debate_id, status (COMPLETED | DEGRADED), created_at, completed_at
├── input        question, context, rounds_requested, email, fault_injection?
├── limits       every cap in force for this run (proves R4)
├── rounds[3–5]  each: round_number, turns[PRO, CON]
│                each turn: argument{position, critique_of, critique_points, claims[], text},
│                char_count, truncated, evidence[lookups], output_status, model_calls
├── scores[6–10] per turn: 3 sub-scores, total, unsupported_claims, rationale
├── bias_check   char totals, length_ratio, length/score correlation, flagged, action
├── verdict      outcome, decision_rule, totals, margin, decision, rationale,
│                losing_side, losing_side_reasons[] (cite turn_ids), decisive_turns, synthesis?
├── audit_summary counts of lookups, misses, errors, repairs, fallbacks, injected faults
└── integrity    sha256 of the canonical JSON
```

The schema forces: exactly PRO then CON in each round; at least one losing-side reason; `synthesis` present only for SYNTHESIS; closed objects (`additionalProperties: false`). Checks JSON Schema can't express run in code in `emit`: `len(rounds) == rounds_executed`, round numbers run 1..N, cited `evidence_ids` exist in that turn's lookups, `total` = sum of sub-scores, the verdict totals and outcome match the scores and the rule, and the hash matches.

A worked example: [decision-record.example.json](../schemas/examples/decision-record.example.json) (hand-built and validated; the submission needs a real one from a deployed run).

### DynamoDB layout (single table `Debates`)

| PK | SK | Holds |
|----|----|-------|
| `DEBATE#{id}` | `META` | status, current_round, cap, email_status, timestamps, TTL |
| `DEBATE#{id}` | `TURN#R{n}-{SIDE}` | the turn object |
| `DEBATE#{id}` | `SCORE#R{n}-{SIDE}` | the score object (and `RESCORE#…` if the bias check fired) |
| `DEBATE#{id}` | `AUDIT#{seq:06d}` | `{ts, step, actor, event, detail}`: one per lookup, model call, repair, score, verdict, fault |
| `DEBATE#{id}` | `RECORD` | the validated decision record |

### API

| Method | Path | Response |
|--------|------|----------|
| POST | `/debates` | 202 `{debate_id, status_url}` · 400 `{errors[]}` |
| GET | `/debates/{id}` | 200 `{status, current_round, cap, record?}` · 404 |
| GET | `/debates/{id}/audit` | 200 `{events[]}` (for the demo and submission) |

---

## 6. Error-handling plan

| Failure | Detected by | Response | Recorded as |
|---------|-------------|----------|-------------|
| Empty, too short or too long question; rounds outside 3–5; bad email; unknown fields | `debateInput` schema + `validate_input` in `ApiFn` | 400 with reasons; no debate created | API log only |
| Evidence lookup throws or times out | try/except in `lookup_evidence` | Returns `LOOKUP_ERROR`, message "no evidence found"; agent carries on | evidence item + `AUDIT` event; record status DEGRADED |
| Lookup matches nothing | corpus search | `NO_EVIDENCE_FOUND` | evidence item |
| Agent asks for a 3rd lookup, or the debate total is reached | per-turn and per-debate counters | `LOOKUP_LIMIT_REACHED` returned to the agent | evidence item + audit |
| Agent keeps calling tools | model-call counter (max 4) | Next call sets `toolChoice` to force `submit_argument` | `model_calls` on the turn |
| Agent/judge output fails schema | `jsonschema` after each tool call | One repair: re-prompt with the validation errors. Still bad → FALLBACK (placeholder argument scored 0 / zero score / code-written verdict text) | `output_status` REPAIRED or FALLBACK, `audit_summary.output_repairs` / `fallbacks_used` |
| Argument over the character cap | length check | Cut at the cap (on a sentence boundary) | `truncated: true` |
| Bedrock throttling or 5xx (account quota is **10 requests/min** for this model) | botocore `adaptive` retries (10 attempts) inside the call; then `TransientError` → Step Functions `Retry` (10 tries, 10 s doubling to 90 s, full jitter) | Retry, then Catch → MarkFailed | SFN history + audit event |
| Lambda crash or timeout | SFN `Catch: States.ALL` | MarkFailed: status FAILED, error saved; the page shows the failure | `META.status=FAILED` + audit event |
| Final record fails validation | `emit` | Not stored as RECORD; status FAILED with errors | audit event with the validation errors |
| SES fails (for example, unverified address in sandbox) | Catch on the SES task | Debate still completes | `META.email_status=FAILED` |
| Runaway execution | SFN `TimeoutSeconds: 3600` | Execution ends → FAILED | SFN history |

**Fault injection (demo and chaos bonus).** When the stack is deployed with `FAULTS_ENABLED=true`, `input.fault_injection` can name any of `lookup_evidence`, `agent_output`, `score_argument`, `judge_output`, `ses_email`. Each handler checks the list and simulates that failure. The record lists them in `audit_summary.faults_injected`. This is how the oral demo shows "force a failed lookup → no evidence found".

---

## 7. Resource limits (R4)

| Limit | Value | Enforced in |
|-------|-------|-------------|
| Rounds | `rounds_requested`, 3–5; hard max 5 | input schema + SFN Choice + record schema |
| Turns per round | 2 (PRO, CON) | state machine shape + record schema |
| Model calls per turn | 4 | agent loop |
| Output tokens per turn | 1,200 (`maxTokens`); 600 cut tool calls off mid-argument in the first live run | Converse `inferenceConfig` |
| Argument length | asked for ≤1,200; hard cut at 2,500 characters | prompt + code truncation |
| Evidence lookups | 2 per turn, 12 per debate | lookup counters |
| Evidence items per lookup | 3 | corpus search |
| Score Map concurrency | 2 | SFN Map `MaxConcurrency` |
| Execution time | 60 minutes (backstop for queued throttling) | SFN `TimeoutSeconds` |
| Lambda | 300 s per turn, 600 s judge, 512 MB | CDK |

All values are copied into `record.limits`, so each record shows the caps it ran under.

---

## 8. Length-bias guard (I3)

Four layers, cheapest first:

1. **Cap the input.** 1,200 output tokens and 2,500 characters per turn, so one side can't flood the judge.
2. **Blind, per-turn scoring.** The judge scores one argument at a time with no side label and no view of the other side's totals. This prevents a long side from dominating a single combined prompt.
3. **Rubric without length credit.** Scores are for evidence, logic and responsiveness only. The prompt says outright that length earns nothing. Unsupported claims lower the score, so padding with claims hurts.
4. **Code check after scoring.** Compute each side's total characters, the ratio, and the Pearson correlation between turn length and score. If the longer side leads **and** the ratio is at least 1.5 **and** r is at least 0.7, the check is `flagged`. The longer side's turns are then cut to the shorter side's median length and rescored, and the verdict uses the rescored totals. The record keeps both, plus `winner_changed`.

**Proof for grading:**
- `tests/test_length_bias.py` (stubbed, runs in CI): the guard flags and rescores when it should, doesn't fire when it shouldn't, and truncation works.
- `eval/length_bias_probe.py` (live Bedrock): scores a short, well-evidenced argument against the same weak argument padded to 3× length with filler and unsupported claims. Pass = the short one scores higher in every case of a 5-question set; results saved to `eval/results/`.

---

## 9. AWS architecture

```mermaid
flowchart LR
    B[Browser<br/>index.html] -->|HTTPS| APIGW[API Gateway<br/>HTTP API]
    APIGW --> L1[start λ]
    APIGW --> L2[status λ]
    APIGW --> L0[ui λ<br/>serves index.html]
    L1 --> SFN[Step Functions<br/>DebateStateMachine]
    SFN --> LP[pro λ] & LC[con λ] & LJ[judge λ] & LE[emit λ]
    LP & LC & LJ -->|converse<br/>IAM role| BR[Amazon Bedrock<br/>Claude Sonnet 4.6]
    L1 & L2 & LP & LC & LJ & LE --> DDB[(DynamoDB<br/>Debates)]
    SFN -->|SendEmail| SES[Amazon SES]
    LP & LC & LJ & LE --> CW[CloudWatch<br/>logs, metrics, alarms]
```

- **Bedrock through IAM, no API key.** Only the pro, con and judge roles get `bedrock:InvokeModel` / `bedrock:Converse`, scoped to the inference profile ARN for `us.anthropic.claude-sonnet-4-6` and the foundation-model ARNs it routes to.
- **Least privilege.** Each Lambda gets read/write only on the `Debates` table. Only `start` gets `states:StartExecution`. Only the state machine role gets `ses:SendEmail`, scoped to the verified identity.
- **One command.** `cdk deploy` creates the table, Lambdas, state machine, API, SES identity, IAM roles and the dashboard. The output is the page URL.
- **UI hosting.** `index.html` is served by `ApiFn` behind the same API, so there is one URL and no CORS setup.
- **Throttling.** API Gateway default route throttle is 10 requests/s (burst 20), because the demo is unauthenticated.
- **Observability (bonus +1).** Embedded-metric-format metrics `DebatesCompleted`, `DebatesFailed`, `RoundsExecuted`, `RoundCapExceeded`, `LookupFailures`, `OutputRepairs`, `Fallbacks`, `BiasFlagged`; one dashboard; alarms on `DebatesFailed >= 1` and `RoundCapExceeded >= 1` (which should never fire).

---

## 10. Test plan and score-sheet mapping

| Test / artefact | Proves | Score sheet |
|-----------------|--------|-------------|
| `tests/test_round_cap.py`: stubbed Bedrock, rounds 3/4/5; exactly N rounds and 2N turns; rounds=6 and rounds=2 rejected at input | I1 | **G2**, R1, R3, R4 |
| `tests/test_schema.py`: example + generated records pass; 12+ mutated records fail; cross-field checks fail on tampered totals/hash | I2 | **G2**, R1, R3 |
| `tests/test_failure_handling.py`: lookup fault/corpus crash → `LOOKUP_ERROR` "no evidence found"; invalid output → REPAIRED; twice invalid → FALLBACK; invented evidence rejected; transient error retried; SES failure tolerated; invalid record never stored; chaos at every fault point | error recovery, malformed output | G1, R2, bonus +3 |
| `tests/test_api.py`: 11 bad inputs rejected; trimming; status/audit/validate endpoints | input guardrail | G1 |
| `tests/test_limits.py`: 3rd lookup → LIMIT_REACHED; 5th model call forced to submit; truncation | resource limits | R4 |
| `tests/test_length_bias.py` + `eval/length_bias_probe.py` | I3 | R1 |
| `tests/test_state_machine.py`: the ASL Choice compares to `cap`; every Task has Retry and Catch | determinism in the deployed path | G2, bonus +4 |
| `scripts/live_tests.py chaos`: one live run per fault point, plus all at once | invariant holds under faults | bonus +3 |
| `tests/test_concurrency.py` (8 local) + `scripts/live_tests.py load` (5 live): every record valid, each has exactly its requested rounds | determinism under load | bonus +2 |
| `submission/decision-record.json` + `submission/audit-log.json` from a real deployed run | submission items | §8 |

Tests run with `pytest` and a stub Bedrock client, so they need no AWS account. The live probes are separate scripts.

---

## 11. Decisions

| # | Decision | Chosen |
|---|----------|----------------|
| D1 | Orchestrate with Step Functions (stretch) or one Lambda loop | **Step Functions.** It is the natural design for "round loop → judge", makes the round cap visible in the ASL, earns +4, and gives Retry/Catch for free. A single-Lambda loop risks the 15-minute timeout at 5 rounds. |
| D2 | Language | **Python** for CDK and Lambdas, matching earlier mini-projects. `jsonschema` is available for validation. |
| D3 | How to host `index.html` | **Lambda behind the same HTTP API** (one URL, no CORS). The alternative is S3 + CloudFront: more resources, no marks gained. |
| D4 | SES sandbox | Verify the sender and demo recipient addresses in CDK/console. Unverified recipients fail, and the Catch records `email_status=FAILED` (this also doubles as a failure demo). |
| D5 | Rounds range | 3–5. The spec needs at least 3 critique rounds. Since every turn after R1-PRO critiques the previous one, 3 rounds = 5 critiques. |
| D6 | SYNTHESIS margin | 10% of the higher total. Tune after the first live runs; the value is recorded in `decision_rule`. |
