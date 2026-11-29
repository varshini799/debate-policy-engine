# Architecture

![AWS architecture](architecture.png)

*(Vector version: [architecture.svg](architecture.svg).)*

## 1. The idea in one sentence

**The AI argues and explains; code decides when to stop and who wins.** Step Functions owns the round counter, a fixed rule turns scores into an outcome, and a JSON Schema plus a hash prove the record is complete and unchanged.

## 2. The AWS pieces

| # | Service | Resource(s) | Job |
|---|---------|-------------|-----|
| 1 | **API Gateway** (HTTP API) | 1 API, 5 routes, throttle 10 req/s (burst 20) | Front door: serves the page and the JSON API |
| 2 | **Lambda** | `ApiFn` | Validates input, creates the debate, starts the workflow, answers polls |
| 3 | **Step Functions** | `DebateStateMachine` | Runs the rounds, then scoring, bias check, verdict, record, email. Retry + Catch on every task |
| 4 | **Lambda** | `ProFn`, `ConFn` | One debate turn each (bounded tool-use loop) |
| 5 | **Lambda** | `JudgeFn` | `mode=score` (side-blind scores), `mode=bias` (length check), `mode=verdict` |
| 6 | **Lambda** | `EmitFn` | Builds the decision record, validates it, hashes it, stores it |
| 7 | **Lambda** | `NotifyFn` | Emails the record (JSON attachment) through SES |
| 8 | **Lambda** | `MarkFailedFn` | Catch target: marks the debate FAILED and logs the cause |
| 9 | **Bedrock** | model `us.anthropic.claude-sonnet-4-6` (inference profile) | The "brain" of all three agents |
| 10 | **DynamoDB** | 1 table (`pk`, `sk`, TTL) | Debate state, turns, scores, verdict, record, audit log |
| 11 | **SES** | existing verified identity | Sends the decision-record email |
| 12 | **CloudWatch** | 8 log groups, 1 dashboard, 2 alarms | Logs, metrics, alerting |
| 13 | **IAM** | 8 roles | Least privilege, no API keys |
| 14 | **CDK → CloudFormation** | 1 stack | One-command deploy |

## 3. What happens when a user asks a question

```mermaid
sequenceDiagram
    actor U as User
    participant P as Page (index.html)
    participant A as API Gateway + ApiFn
    participant S as Step Functions
    participant L as Pro / Con / Judge λ
    participant B as Bedrock
    participant D as DynamoDB
    participant E as SES
    U->>P: question, background, rounds, email
    P->>A: POST /debates
    A->>A: validate input (guardrail)
    A->>D: META status=QUEUED
    A->>S: StartExecution(name = debate_id)
    A-->>P: 202 {debate_id}
    loop every 3 s until done
        P->>A: GET /debates/{id}
        A->>D: read META (+ RECORD)
        A-->>P: progress / record
    end
    loop round = 1 .. cap (RoundCheck)
        S->>L: ProTurn, then ConTurn
        L->>B: converse (lookup_evidence / submit_argument)
        L->>D: TURN#, AUDIT#
    end
    S->>L: ScoreRounds → BiasCheck → Verdict
    L->>B: submit_score / submit_verdict
    S->>L: EmitRecord (validate + hash) → Notify
    L->>D: RECORD
    L->>E: email with record attached
```

## 4. The state machine (the deployed loop)

```mermaid
flowchart TD
    I[InitDebate<br/>round = 1] --> P[ProTurn] --> C[ConTurn] --> N[NextRound<br/>round + 1] --> R{RoundCheck<br/>round ≤ cap AND round ≤ 5}
    R -->|yes| P
    R -->|no| L[ListRounds] --> S[ScoreRounds<br/>Map, one round at a time] --> B[BiasCheck] --> V[Verdict] --> E[EmitRecord] --> M[Notify] --> D([Done])
    P & C & S & B & V & E -.->|Catch| X[MarkFailed] --> F([Failed])
    M -.->|Catch: email failure is not a debate failure| D
```

- **Retry:** Bedrock throttling (`TransientError`) gets 10 attempts, starting at 10 s and doubling to 90 s with jitter. Lambda service errors get 3 quick attempts.
- **Timeout:** 60 minutes for the whole execution, as a backstop only.
- The definition lives in [`src/debate/asl.py`](../src/debate/asl.py). CDK deploys it, the tests execute it, and a test checks that the two are identical.

## 5. Inside one debate turn (Pro or Con)

```mermaid
flowchart LR
    M[rebuild memory<br/>from DynamoDB] --> C1[model call]
    C1 -->|lookup_evidence| L[search corpus<br/>max 2 per turn, 12 per debate<br/>never raises]
    L --> C1
    C1 -->|submit_argument| V{valid?}
    V -->|yes| S[store TURN]
    V -->|no, first time| R[send errors back<br/>= repair] --> C1
    V -->|no, again| F[FALLBACK argument<br/>scored 0] --> S
    C1 -.->|4th call| X[tool choice forced<br/>to submit_argument]
```

## 6. Data model (DynamoDB, one partition per debate)

| Sort key (`sk`) | Written by | Content |
|-----------------|-----------|---------|
| `META` | ApiFn, turns, judge, emit, notify, mark-failed | status (QUEUED → RUNNING → JUDGING → COMPLETED / DEGRADED / FAILED), cap, input, current round, email status, audit counter |
| `TURN#R1-PRO` … | ProFn / ConFn | argument, claims, evidence lookups, length, output status |
| `SCORE#R1-PRO` … | JudgeFn (score) | 3 sub-scores, total, unsupported claims, rationale |
| `RESCORE#…` | JudgeFn (bias) | only when the bias guard fires |
| `BIAS` | JudgeFn (bias) | length statistics, flag, action |
| `VERDICT` | JudgeFn (verdict) | outcome, totals, rule, rationale, why the loser lost |
| `RECORD` | EmitFn | the validated decision record |
| `AUDIT#000001` … | every function | one audit event each, in order |

The decision record's structure: [`schemas/decision-record.schema.json`](../schemas/decision-record.schema.json).

## 7. Code architecture

```mermaid
flowchart TD
    H[handlers.py<br/>Lambda entry points] --> AG[agents.py<br/>Pro/Con turn]
    H --> J[judge.py<br/>score · bias · verdict]
    H --> R[record.py<br/>decision record]
    AG --> EV[evidence.py<br/>lookup_evidence]
    AG --> PR[prompts.py]
    AG --> T[tools.py]
    J --> PR
    J --> T
    AG & J & R & H --> SC[schema.py<br/>validation + hash]
    AG & J & H --> LLM[llm.py<br/>Bedrock client]
    H --> ST[store.py<br/>DynamoDB]
    SC & EV & AG & J --> CF[config.py<br/>limits]
    ASL[asl.py<br/>state machine] -. deployed by .-> STACK[infra/stack.py]
    ASL -. executed by .-> SFL[tests/sfn_local.py]
```

## 8. Folder structure

```
debate-policy-engine/
├── README.md               start here
├── app.py  cdk.json        CDK entry point (builds the Lambda bundle, then the stack)
├── deploy.sh  destroy.sh   one-command deploy / teardown
├── requirements.txt  pytest.ini
├── infra/                  HOW it runs on AWS
│   ├── stack.py            every AWS resource
│   └── bundle.py           builds the Lambda code folder (no Docker)
├── src/debate/             WHAT runs in Lambda (and nothing else)
├── schemas/                the decision-record contract (+ one valid example)
├── data/                   the mock evidence corpus
├── web/                    the user-facing page
├── tests/                  97 fast tests, no AWS (+ the local Step Functions interpreter and fake Bedrock)
├── eval/                   live Bedrock length-bias probe + saved live results (bias, chaos, load)
├── scripts/                presenter / live-test tools for the deployed stack
├── submission/             a real decision record + its audit log
└── docs/                   architecture, design document, code walkthrough, presentation prep, assignment
```

Rules behind the layout:

- `src/debate/` is exactly the deployed code.
- Anything only used for testing lives in `tests/`.
- Anything that costs money or calls AWS lives in `eval/` or `scripts/` and is run by hand.
- The schema is plain JSON at the top level, because code, tests, docs and graders all read it.
