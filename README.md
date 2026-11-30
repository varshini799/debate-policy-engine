# Debate-to-Decision Policy Engine

You type a contested question. A **Pro** agent and a **Con** agent debate it for a fixed number of rounds (3–5), and each turn critiques the opponent's last one. A **Judge** agent scores every argument without knowing which side wrote it. **Code** applies a fixed rule to the scores to pick the outcome, and the Judge explains the decision, including **why the losing side lost**. The result is an **auditable decision record**: JSON, validated against a schema and sealed with a SHA-256 hash. It's shown on the page and emailed through SES.

> **Design principle:** the AI argues and explains; code decides when to stop and who wins.

- **Model:** `us.anthropic.claude-sonnet-4-6` on Amazon Bedrock, called through IAM (no API key)
- **Region:** `us-east-1`
- **Deploy:** one command
- **A real record from the deployed stack:** [submission/decision-record.json](submission/decision-record.json), with its [audit log](submission/audit-log.json)

## Architecture

![AWS architecture](docs/architecture.svg)

| Step | What happens |
|------|-------------|
| 1 | The page sends `POST /debates`. **ApiFn** validates the input, stores the debate (status QUEUED) and starts a **Step Functions** execution named after the debate id, then returns `202`. |
| 2 | The page polls `GET /debates/{id}` every 3 seconds and shows progress. |
| 3 | Step Functions loops **ProTurn → ConTurn → RoundCheck** (`round ≤ cap AND round ≤ 5`). Each turn is a bounded tool-use loop on Bedrock: max 2 evidence lookups, 4 model calls, 1 repair. |
| 4 | **ScoreRounds** (side-blind) → **BiasCheck** (length guard) → **Verdict**: the rule picks the outcome and the judge explains it. |
| 5 | **EmitRecord** validates (schema + cross-checks), hashes and stores the record → **Notify** emails it. Any crash goes through Catch → **MarkFailed**. |

More detail: [docs/architecture.md](docs/architecture.md) (sequence diagram, state machine, data model, code layers).

## The invariant, and its proof

| Rule | Enforced by | Proof you can run |
|------|-------------|-------------------|
| **Stops deterministically** | The round counter is in Step Functions (`RoundCheck`), the turn Lambda refuses cap+1, and the schema allows 3–5 rounds of exactly [PRO, CON] | `pytest tests/test_round_cap.py`: it runs the **deployed** state-machine definition |
| **Valid JSON replaying the chain** | JSON Schema + cross-checks + SHA-256 before anything is stored | `pytest tests/test_schema.py`, `scripts/validate_record.py <file>` |
| **No length bias** | Length caps, side-blind per-turn scoring, a rubric with no length credit, and a code check that rescores at equal length | `pytest tests/test_length_bias.py`, `eval/length_bias_probe.py` (live) |

**Live results** ([eval/results/](eval/results/)):

| Test | Result |
|------|--------|
| Length-bias probe | **5/5**: a short argument with evidence beat a weak argument 6–8× longer in every topic, and padding never raised a score |
| Chaos (a fault at every step, plus all at once) | **7/7** valid, each with exactly 3 rounds |
| Load (5 concurrent debates, caps 3/4/5) | **5/5**, each stopped exactly at its own cap |

## Reliability patterns

| Pattern | Where |
|---------|-------|
| Max iterations | `asl.py` RoundCheck · `agents.run_turn` cap check · schema · per-turn caps in `config.py` |
| Error recovery | `evidence.lookup_evidence` never raises ("no evidence found") · throttling retried by the client and by Step Functions |
| Guardrails | `handlers.validate_input` (input) · schema check on every agent/judge output, then repair, then fallback · `record.emit_decision_record` (final) |
| Audit log | one `AUDIT#` DynamoDB item per event (`store.audit`), readable at `GET /debates/{id}/audit` |

## Decision record (summary)

Full schema: [schemas/decision-record.schema.json](schemas/decision-record.schema.json)

```
schema_version · debate_id · status (COMPLETED | DEGRADED) · created_at · completed_at
input          question, context, rounds_requested, email
limits         every cap used in this run
rounds[3–5]    [PRO turn, CON turn]: argument (position, critique_of, critique_points, claims+evidence_ids, text),
               evidence lookups (FOUND / NO_EVIDENCE_FOUND / LOOKUP_ERROR / LOOKUP_LIMIT_REACHED), output_status
scores[]       per turn: evidence_support, logical_coherence, responsiveness (0–10), unsupported_claims, total, rationale
bias_check     characters per side, ratio, r(length, score), flagged, action
verdict        outcome (PRO | CON | SYNTHESIS), decision_rule, totals, margin, decision, rationale,
               losing_side + losing_side_reasons (cite turns), decisive_turns, synthesis (only for SYNTHESIS)
audit_summary  lookups, failures, repairs, fallbacks, injected faults
integrity      sha256 of the canonical JSON
```

## Deploy, test and demo

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                       # 97 tests, ~2 s, no AWS needed
./deploy.sh sender@verified.example                 # tests → synth → drift check → deploy; prints the URL
#   or: npx aws-cdk deploy -c sender_email=sender@verified.example
./destroy.sh                                        # remove everything

# presenter tools (deployed stack)
.venv/bin/python scripts/demo.py "Should our school ban phones in class?" --email you@verified.example
.venv/bin/python scripts/demo.py "..." --email ... --faults lookup_evidence     # force "no evidence found"
.venv/bin/python scripts/validate_record.py submission/decision-record.json
.venv/bin/python scripts/live_tests.py chaos success@simulator.amazonses.com
.venv/bin/python scripts/live_tests.py load  success@simulator.amazonses.com 5
.venv/bin/python eval/length_bias_probe.py
```

**Prerequisites:**
- AWS credentials and Node.js (for `npx aws-cdk`).
- A CDK-bootstrapped us-east-1.
- Bedrock access to Claude Sonnet 4.6.
- A verified SES sender. In the SES sandbox, recipients must be verified too.

**Limits to know:**
- **Bedrock quota:** this account's quota is **10 requests/min**, so a 3-round debate takes 3–5 minutes.
- **Mock evidence:** the evidence corpus is a **mock** of 40 illustrative facts.

## Repository layout

```
app.py, cdk.json         CDK entry point (builds the Lambda bundle, then the stack)
deploy.sh, destroy.sh    one-command deploy / teardown
infra/                   stack.py (all AWS resources) · bundle.py (Lambda code bundle, no Docker)
src/debate/              the Lambda code, and nothing else
  handlers.py            entry points + input guardrail + email
  agents.py              Pro/Con bounded turn loop, memory, repair, fallback
  judge.py               side-blind scoring, length-bias guard, verdict
  evidence.py            lookup_evidence (mock corpus, never raises)
  record.py              emit_decision_record
  schema.py              JSON Schema + cross-checks + hash + decision rule
  asl.py                 the Step Functions definition (deployed AND tested)
  prompts.py, tools.py   system prompts, Bedrock tool specs
  llm.py, store.py       Bedrock client, DynamoDB access
  config.py              every limit
schemas/                 decision-record schema + one valid example
data/                    mock evidence corpus
web/index.html           the user page
tests/                   97 tests + local Step Functions interpreter + fake Bedrock
eval/                    live length-bias probe + saved live results
scripts/                 demo, live tests, record validator
submission/              a real decision record + audit log
docs/                    architecture · workflow design · code walkthrough · presentation prep · assignment brief
```

## Documentation

| Document | For |
|----------|-----|
| [docs/architecture.md](docs/architecture.md) | How it fits together: AWS, flow, state machine, data, code layers |
| [docs/workflow-design.md](docs/workflow-design.md) | The design document: agents, contracts, error plan, limits, test plan |
| [docs/code-walkthrough.md](docs/code-walkthrough.md) | Every file and function explained |
| [docs/presentation-prep.md](docs/presentation-prep.md) | The oral presentation, following the score sheet |
| [docs/assignment/](docs/assignment/) | The brief and the score sheet |
