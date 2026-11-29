# Code walkthrough: every file, every function

Read this top to bottom once and you'll know the whole codebase. Files are in the order a request travels through them. For each file:
- **Purpose**: one line on what the file is for.
- **Functions**: what each function does and why.
- **Say it like this**: a sentence you can use in the oral exam.

Line counts are approximate. The whole project is about 3,000 lines of Python, and half of that is tests.

---

## Part 1: Infrastructure (how it gets onto AWS)

### `app.py` (15 lines): CDK entry point
- **Purpose:** the program CDK runs when you type `cdk synth` or `cdk deploy` (`cdk.json` says `"app": ".venv/bin/python app.py"`).
- **What it does:**
  1. Calls `infra.bundle.build()` to create the Lambda code folder.
  2. Creates `DebateStack` in us-east-1.
  3. Calls `app.synth()` to produce the CloudFormation template.
- **Say it like this:** **"app.py builds the Lambda bundle first, so `cdk deploy` really is one command."**

### `infra/bundle.py` (43 lines): builds the Lambda code folder
- **Purpose:** put everything the Lambdas need into `build/lambda/`, without Docker.
- **`build()`:**
  1. pip-installs `jsonschema` and `typing-extensions` as **Linux / Python 3.12 wheels** (`--platform manylinux2014_x86_64 --only-binary`), because Lambda runs on Linux, not on my laptop. The result is cached in `build/deps`.
  2. Copies `src/debate/` into the bundle.
  3. Copies the schema, the evidence corpus and `index.html` inside the package, so the code can find them at runtime.
- **The `typing-extensions` story:** pip checks the condition "only needed if Python < 3.13" against the *local* Python (3.14), so it skipped the package. The first deploy then crashed on import. It's now listed explicitly, with a comment.

### `infra/stack.py` (115 lines): every AWS resource
- **Purpose:** the CDK stack. Everything in AWS is created here.
- **Walkthrough, top to bottom:**
  - `sys.path.insert` + `from debate import asl, config`: the stack reuses the *same* state-machine definition and model id as the code.
  - `FM_REGIONS`, `FM_ID`: the three regions the `us.` inference profile routes to. Needed for the exact IAM policy.
  - **DynamoDB** `ddb.Table`: partition key `pk`, sort key `sk`, pay per request, `ttl` attribute, `DESTROY` on delete.
  - **`fn(name, handler, timeout, …)` helper:** creates one Lambda (Python 3.12, shared code bundle, handler `debate.handlers.<name>`) with its own log group (2-week retention), and grants it read/write on the table.
  - **7 functions:** ApiFn 15 s; Pro/Con 300 s; Judge 600 s (long because they may wait out Bedrock throttling); Emit 30 s; Notify 30 s (gets `SENDER_EMAIL`); MarkFailed 15 s.
  - **Bedrock policy:** `bedrock:InvokeModel` on the inference-profile ARN plus the 3 foundation-model ARNs, attached to Pro, Con and Judge **only**.
  - **SES policy:** `ses:SendRawEmail` / `SendEmail`, attached to Notify only.
  - **State machine:** `DefinitionBody.from_string(json.dumps(asl.definition()))` with `definition_substitutions` that put each Lambda's ARN into `${ProFn}` etc. It also turns on logging and X-Ray tracing. `f.grant_invoke(sm)` lets the state machine call each Lambda. `sm.grant_start_execution(api_fn)` lets only ApiFn start it, and the state machine ARN goes into ApiFn's environment.
  - **HTTP API:** 5 routes, all pointing at ApiFn. `add_property_override("DefaultRouteSettings", …)` sets the throttle to 10 req/s, burst 20.
  - **CloudWatch:** `m(name)` makes a metric in namespace `DebateEngine`. There are 2 alarms (`DebatesFailed ≥ 1`, `RoundCapExceeded ≥ 1`) and a dashboard with 5 widgets.
  - **`CfnOutput`:** prints the URL, state machine ARN, table name and dashboard link after deploy.
- **Say it like this:** **"Each function gets exactly the permissions it needs. Bedrock access is scoped to one model, and there's no API key anywhere."**

### `deploy.sh` / `destroy.sh`
- **`deploy.sh <sender>`:**
  1. Clears any stale `cdk.out`.
  2. Runs all tests (a failure stops the deploy).
  3. `cdk synth`.
  4. Re-runs the state-machine drift test against the fresh template.
  5. Zips and uploads the Lambda asset to the CDK bootstrap bucket.
  6. `aws cloudformation deploy`, then prints the outputs.

  It uses the AWS CLI for steps 5–6 because the CDK CLI's HTTP client times out on my network. `cdk deploy -c sender_email=…` does the same thing on a normal network.
- **`destroy.sh`:** asks you to type `delete`, then deletes the stack and waits.

### `cdk.json`, `requirements.txt`, `pytest.ini`, `.gitignore`
- `cdk.json`: how to run the app, plus the default context `faults=true`.
- `requirements.txt`: aws-cdk-lib, constructs, boto3, jsonschema, pytest.
- `pytest.ini`: only collect `tests/`. Without it, pytest also finds the test files inside the bundled dependencies in `cdk.out`.
- `.gitignore`: `.venv`, `build/`, `cdk.out/` and caches are generated, so they're never committed.

---

## Part 2: The Lambda code (`src/debate/`, the actual system)

### `__init__.py`
Only a docstring that lists the layers. Each module imports only the ones below it.

### `config.py` (45 lines): every limit in one place
- **Constants:**
  - Model and runtime: `MODEL_ID`, `REGION`, `TEMPERATURE = 0`.
  - Rounds: `HARD_MAX_ROUNDS = 5`, `TURNS_PER_ROUND = 2`.
  - Lookups: `MAX_LOOKUPS_PER_TURN = 2`, `MAX_LOOKUPS_TOTAL = 12`, `MAX_EVIDENCE_ITEMS = 3`.
  - Per turn: `MAX_MODEL_CALLS_PER_TURN = 4`, `MAX_OUTPUT_TOKENS_TURN = 1200`, `MAX_OUTPUT_TOKENS_JUDGE = 700`, `MAX_ARGUMENT_CHARS = 2500` (hard cut), `TARGET_ARGUMENT_CHARS = 1200` (what the prompt asks for).
  - Verdict: `SYNTHESIS_MARGIN_PCT = 10`, `DECISION_RULE` (the sentence stored in every record).
  - Bias guard: `BIAS_LENGTH_RATIO = 1.5`, `BIAS_CORRELATION = 0.7`.
- **`faults_enabled()`:** true only if the environment variable `FAULTS_ENABLED=true`.
- **`limits_for(cap)`:** the dictionary copied into `record.limits`, so every record shows the caps it ran under.
- **Say it like this:** **"R4, resource limits: every cap is here, and every record carries a copy of them."**

### `handlers.py` (265 lines): all Lambda entry points
The top of the file has `STORE`, `LLM`, `store()` and `llm()`: real DynamoDB and Bedrock in production, replaceable by tests. `faults_for(meta)` returns the injected faults only if faults are enabled. `_metric(**values)` prints one CloudWatch Embedded Metric Format line, which CloudWatch turns into metrics; it only runs inside Lambda.

**API side (ApiFn):**
- `_resp(code, body)`: builds an HTTP response with `cache-control: no-store`.
- **`validate_input(body)`: the input guardrail.**
  1. Collapses whitespace and trims.
  2. Turns `"3"` into `3` and lowercases the email.
  3. Validates against the schema's `debateInput`: question 10–300 characters and not blank, rounds 3–5, a valid email, no unknown fields.
  4. Also requires at least 5 letters in the question and a real-looking email.
  5. Drops `fault_injection` unless faults are enabled.
- `_start_execution(id, cap, starter)`: calls Step Functions `start_execution` with **`name = debate_id`**, so the same debate can never run twice. Tests pass a local `starter` instead.
- **`create_debate(body)`:** validate → new UUID → write META (`QUEUED`, cap, input, `email_status=PENDING`) → audit `DEBATE_CREATED` → start the execution → return `202 {debate_id, status_url}`.
- `debate_status(id)`: reads META, counts turns done, and attaches the RECORD if it exists. Returns 404 for unknown ids.
- **`api_handler(event)`:** the router.
  - `GET /` → the page.
  - `POST /debates` → `create_debate`.
  - `GET /debates/{id}` → status.
  - `/audit` → all audit events.
  - `/validate` → `schema.validate_record` on the stored record.

  Ids must be UUIDs. Any unexpected error is logged and returned as a 500: no unlogged crash.
- `_index_html()`: reads `web/index.html` from the bundle.

**Step Functions side:**
- `_turn(event, side)`: loads META and faults. It handles the **`transient_error` fault**, which raises `TransientError` once to prove Step Functions retries. Then it calls `agents.run_turn`.
- `pro_handler` / `con_handler`: one line each, `_turn(event, "PRO")` and `_turn(event, "CON")`.
- `judge_handler(event)`: `mode` is `score` → `judge.score_round`, `bias` → `judge.bias_check`, or `verdict` → `judge.verdict`.
- `emit_handler`: `record.emit_decision_record`, then the metrics (rounds executed, cap exceeded, lookup failures, repairs, fallbacks, bias flagged).
- **`notify_handler`:** with no sender it records `SKIPPED`. Otherwise it calls `send_email` and records `SENT`. On any error (including the `ses_email` fault) it records `FAILED` and re-raises; the state machine's Catch then goes to Done, because an email failure is not a debate failure.
- `send_email(sender, rec)`: a MIME email with a plain-text summary (outcome, scores, rule, decision, rationale, why the loser lost, round count, bias note, hash) and the **record as a JSON attachment**, sent with `ses.send_raw_email`.
- `mark_failed_handler`: the Catch target. Sets status `FAILED` with the error and cause, writes an audit `DEBATE_FAILED` event and the `DebatesFailed` metric.

### `agents.py` (200 lines): the Pro and Con agents
- `turn_id(round, side)` → `"R2-CON"`. `previous_turn_id` returns the turn this one must answer: CON answers the same round's PRO, PRO answers the previous round's CON, and R1-PRO answers nothing.
- `truncate(text, limit)`: cuts at the last sentence end if that's reasonably close to the limit, otherwise a hard cut. Returns `(text, was_truncated)`.
- **`build_memory(...)`: the agent's memory.** Lambda is stateless, so the history is rebuilt from stored turns. **Own turns become `assistant` messages, opponent turns become `user` messages**, then comes the task for this round ("Round 2 of 3. Critique CON's latest argument…"). Each agent therefore has its own messages array.
- `_normalise(raw, critique_of)`: clamps lengths that are safe to clamp (text, position, up to 4 claims, 4 critique points). It sets `critique_of` by code, so the chain can't be faked.
- `_check_argument(arg, returned_ids)`: validates against the schema's `argument` and checks **every cited evidence id was really returned to this side**.
- `_fallback_argument`: the placeholder used when output is still invalid after repair (it will score 0).
- **`run_turn(...)`: the bounded tool-use loop.**
  1. **Guards:**
     - the debate exists;
     - the **round is within the cap and ≤ 5** (otherwise it audits `ROUND_CAP_REFUSED` and raises);
     - **idempotent**: if this turn is already stored, return it, which keeps Step Functions retries safe;
     - **order**: the previous turn must exist.
  2. Sets META to RUNNING and audits `TURN_STARTED`. Counts lookups already used in the debate, builds the system prompt and memory, and collects the evidence ids this side already found earlier.
  3. **Loop:**
     - If the call count reached the cap (4, or 5 when a repair is pending), use FALLBACK.
     - Tool choice is `any` (must call some tool), but on the 4th call or after a repair it's **forced to `submit_argument`**.
     - Call Bedrock and audit `MODEL_CALL` (including the stop reason and token usage).
     - No tool used → "Call submit_argument now."
     - For each `lookup_evidence` call: run it with the per-turn and per-debate counters (and the `lookup_evidence` fault), record the result, audit `LOOKUP_<STATUS>`, and send the result back as a `toolResult`.
     - For `submit_argument`: apply the `agent_output` fault if set (drops claims), normalise, check. If the output was cut off at the token limit, add a hint. **Valid → done (VALID or REPAIRED). Invalid the first time → send the errors back (repair). Invalid again → FALLBACK.** Each step is audited.
  4. Builds the turn object, **validates the turn against its own schema** (never stores an invalid turn), stores it with `put_if_absent`, and audits `TURN_COMPLETED`.
- **Say it like this:** **"A turn can't run forever: 4 model calls, then the tool choice is forced, plus at most one repair. It can't invent evidence, and it can't be stored invalid."**

### `evidence.py` (80 lines): the `lookup_evidence` tool
- `corpus()`: loads `data/evidence_corpus.json` once (cached). It works both in the bundle and in the repo.
- `_tokens(text)`: lowercases, maps synonyms (`smartphone` → `phone`, `pupils` → `students`, …), drops stop-words and short words, and adds singular forms.
- `search(claim)`: scores each item by keyword overlap (keywords count double) plus summary overlap. It requires at least one keyword hit and two overlaps in total, sorts **deterministically** (score, then id), and returns the top 3.
- **`lookup_evidence(claim, lookup_id, turn_count, debate_count, inject_fault)`:**
  - over a limit → `LOOKUP_LIMIT_REACHED` ("no evidence found: per-turn/per-debate lookup limit reached");
  - any exception (or the injected fault) → `LOOKUP_ERROR` ("no evidence found (lookup failed: …)");
  - nothing matched → `NO_EVIDENCE_FOUND`;
  - otherwise `FOUND` with the items.

  **It never raises.**
- **Say it like this:** **"Error recovery: a failed lookup becomes 'no evidence found' and the agent keeps arguing."**

### `prompts.py` (60 lines): the three system prompts
- `ADVOCATE` (Pro and Con, with side and stance swapped): answer the opponent first, at most 4 claims, cite evidence, never invent it, be concise, no credit for length, stay on your side, finish with `submit_argument`.
- `JUDGE_SCORE`: score ONE argument without knowing the side. Rubric: evidence_support, logical_coherence, responsiveness (0–10), plus a count of unsupported claims. **"Length earns nothing… a short argument with one well-supported point should outscore a long argument with many unsupported points."**
- `JUDGE_VERDICT`: the outcome is already decided by the rule. Explain it, list why the loser lost (citing turn ids), list the decisive turns, and add a synthesis only for SYNTHESIS.
- `advocate_system(side, question, context)` fills in the template.

### `tools.py` (73 lines): the Bedrock tool specifications
JSON input schemas for `lookup_evidence(claim)`, `submit_argument(position, critique_points, claims[{claim, evidence_ids}], text)`, `submit_score(...)` and `submit_verdict(...)`. `ROLE_TOOLS` decides who gets which tool:
- PRO and CON: lookup + submit_argument;
- JUDGE_SCORE: submit_score;
- JUDGE_VERDICT: submit_verdict.

**Forcing output through a tool means the model must produce structured JSON that I can validate.**

### `llm.py` (70 lines): the Bedrock client
- `TransientError`: retryable. Its **class name is the error name Step Functions sees**, and the state machine retries on it. `PermanentError`: never retried.
- `BedrockLLM.__init__`: a boto3 `bedrock-runtime` client with a 60 s read timeout and **adaptive retries (10 attempts)**, because the account quota is 10 requests per minute.
- `converse(system, messages, tools, tool_choice, max_tokens)`: builds the Converse request (temperature 0; tool choice `any` or a specific tool). Throttling, 5xx and timeouts become `TransientError`; anything else is re-raised.
- `tool_uses(response)` / `usage_of(response)`: pull out the tool calls and the token counts.
- `default_llm()`: one shared client per Lambda container.

### `judge.py` (320 lines): scoring, the bias guard and the verdict
**Scoring:**
- `blind(text)`: replaces PRO/CON words with "the other speaker", so **the judge doesn't see which side wrote it**.
- `_evidence_block(turn, known)`: lists each claim with the evidence it cites (and "(no evidence cited)"), plus every lookup the author made and its result.
- `scoring_message(...)`: argument + evidence block + the previous argument it answers.
- `_zero_score`: used for FALLBACK turns, which aren't sent to the model.
- **`score_argument(...)`:** one forced `submit_score` call. Code adds the turn id and side **after** scoring and computes the total. Validated against `argumentScore`; on failure, one repair, then zero with FALLBACK. The `score_argument` fault makes the first attempt out of range (15).
- `_prev_turn`, `known_evidence`: helpers. `known_evidence` returns what this side found earlier, so re-cited evidence is shown.
- `score_round(id, round)`: scores PRO and CON of one round (idempotent) and audits `TURN_SCORED`.

**Bias guard:**
- `totals(scores)` → `(pro, con)`.
- `length_stats` → characters per side, the ratio, the longer side, and the **Pearson correlation between turn length and turn score**.
- `is_flagged`: **the longer side is leading AND the ratio is ≥ 1.5 AND r ≥ 0.7.**
- **`bias_check`:** if flagged, the longer side's turns are cut to the shorter side's median length and **rescored**. It stores `RESCORE#` items and `rescored_totals`, notes whether the winner changed, and the verdict then uses the rescored totals.

**Verdict:**
- `effective_totals`: the rescored totals if the guard fired, otherwise the normal ones.
- `losing_side`: the lower total. On an exact tie it's the side with more unsupported claims, and failing that PRO, because the proposal carries the burden of proof.
- `_fallback_explanation`: a code-written decision, rationale, the 2 lowest-scoring loser turns as reasons, the decisive turns, and a synthesis if needed.
- `_check_verdict`: the schema check plus "every cited turn id exists".
- **`verdict(...)`:**
  1. **Outcome = `schema.outcome_for(pro, con)`, decided by code.**
  2. The LLM is given the score table, the arguments and the bias note, and told the outcome; for SYNTHESIS it's told the synthesis field is required.
  3. Up to 2 attempts (the `judge_output` fault breaks both), then FALLBACK.
  4. Stores VERDICT and audits `VERDICT_DECIDED`.

### `record.py` (65 lines): `emit_decision_record`
- `assemble(id, store)`: collects the turns into rounds, sorts the scores, and counts lookups, not-found results, errors, repairs and fallbacks. The status is **DEGRADED** if anything went wrong, otherwise COMPLETED. It copies the limits (with the real `rounds_executed`), adds the bias check, verdict and audit summary, and finally the **SHA-256 integrity hash**.
- **`emit_decision_record`:**
  1. Runs `schema.validate_record`.
  2. If invalid: audit `RECORD_INVALID` and raise `RecordInvalid`, so the record is **never stored**; Step Functions marks the debate FAILED.
  3. If valid: store RECORD, audit `RECORD_EMITTED`, and set the final status.

### `schema.py` (150 lines): validation and integrity
- `record_schema()`: loads the JSON Schema (from the bundle or the repo).
- `validate(obj, def_name)`: validates a whole record, or one part such as `"argument"` or `"verdict"`, using `$defs`, and returns readable errors.
- `canonical_hash(record)`: SHA-256 of the JSON with sorted keys and no spaces, with the `integrity` field removed.
- `margin_pct`, **`outcome_for`**: the **decision rule** (≥ 10% margin wins, otherwise SYNTHESIS).
- **`cross_check(rec)`: everything a schema can't express:**
  - the number of rounds equals `rounds_executed` and `rounds_requested`, never above the cap, numbered 1..N;
  - turn ids match the round and side, and `char_count` matches the text length;
  - lookups stay within the limits;
  - **every cited evidence id was returned to that side**;
  - exactly one score per turn, and each total is the sum of its sub-scores;
  - the bias action is consistent with the flag;
  - **the verdict totals match the scores** (or the rescored totals), the margin matches, and **the outcome follows the rule**;
  - the loser isn't the winner, and the cited turns exist;
  - **the hash matches.**
- `validate_record(rec)` → `{valid, schema_errors, cross_check_errors}`. This is what `/validate`, the tests and `scripts/validate_record.py` use.

### `store.py` (180 lines): DynamoDB
- `now_iso()`: a UTC timestamp.
- `BaseStore`: the interface, plus helpers:
  - `meta`;
  - **`audit()`** (gets the next sequence number, writes `AUDIT#000123`, and also prints to CloudWatch inside Lambda);
  - `audit_log`;
  - `turns()` (sorted R1-PRO, R1-CON, R2-PRO, …).
- `MemoryStore`: the same interface over a Python dict with a lock (thread-safe), for tests.
- `DynamoStore`: the real thing.
  - Objects are stored as a JSON string in `data`, so nested data and floats round-trip exactly.
  - Each item gets `ttl` = now + 30 days.
  - `put_if_absent` uses a **conditional put** (`attribute_not_exists`), which makes turns idempotent.
  - `get` / `query` use **consistent reads** (and `query` paginates).
  - `update_meta` sets top-level attributes.
  - **`next_seq` is an atomic counter** (`ADD audit_seq 1`), so audit events stay ordered even when two Lambdas write at once.
- `_plain`: converts DynamoDB Decimals and JSON strings back into normal values.

### `asl.py` (75 lines): the state machine as data
- `RETRY`: the `TransientError` rule (10 attempts, 10 s doubling, max 90 s, full jitter) and the Lambda service-error rule (3 attempts).
- `CATCH`: `States.ALL` → `MarkFailed`.
- `_invoke(...)`: builds one Lambda task state (payload, result selector, retry, catch, next).
- **`definition()`:** InitDebate → ProTurn → ConTurn → NextRound (`States.MathAdd`) → **RoundCheck (`round ≤ cap` AND `round ≤ 5`)** → … → ListRounds (`States.ArrayRange`) → ScoreRounds (Map, concurrency 1) → BiasCheck → Verdict → EmitRecord → Notify (Catch → Done) → Done. Also MarkFailed → Failed, and `TimeoutSeconds: 3600`.
- **Say it like this:** **"This one definition is deployed by CDK and executed by my tests, so the round cap I test is the round cap in AWS."**

---

## Part 3: Contract, data and page

### `schemas/decision-record.schema.json`: the contract (JSON Schema draft 2020-12)
- Top level, all required: `schema_version`, `debate_id`, `status`, timestamps, `input`, `limits`, `rounds`, `scores`, `bias_check`, `verdict`, `audit_summary`, `integrity`.
- Every object has `additionalProperties: false`: no surprise fields.
- `rounds`: **minItems 3, maxItems 5**. Each round's `turns` uses `prefixItems` to force **exactly [PRO, CON]** in that order.
- `$defs`:
  - `debateInput` (also used by the API);
  - `evidenceResult` (4 statuses);
  - `argument`, `turn`, `argumentScore` (0–10 each, total 0–30);
  - `biasCheck`;
  - `verdict`: `losing_side_reasons` needs at least 1 item, and each cites turn ids. An `if/then/else` makes `synthesis` **required for SYNTHESIS and forbidden otherwise**.
- `schemas/examples/decision-record.example.json`: a hand-made valid record that the tests use as a fixture.

### `data/evidence_corpus.json`
40 mock items across 10 topics (phones in school, remote work, four-day week, AI in education, homework, uniforms, plastic bags, nuclear power, free transport, social media age limits). Each has an id `EV-001…`, keywords, a summary, a source ("Mock corpus: …") and a stance. **These are illustrative, not real citations.**

### `web/index.html`: the user page (no framework, about 200 lines)
- **Form:** question, background, rounds (3/4/5), email. Server errors are translated into friendly sentences (`friendly()`).
- `follow(id)`: puts `?id=` in the address bar so the result can be reopened or shared. `poll()`: every 3 s it shows plain progress ("Round 2 of 3: the Against side is responding", "The judge is weighing both sides").
- `render(rec)`:
  - the verdict card (For and Against scores, decision, why, what was taken from each side, why the loser lost);
  - the debate round by round with sources, or "No evidence found";
  - buttons: show the JSON, download the JSON, ask another question.
- It deliberately shows **no backend details**: no ids, hashes, status codes or fault tools. Everything is escaped (`esc`) against HTML injection.

---

## Part 4: Tests (`tests/`, 97 tests, about 2 seconds, no AWS)

### Test infrastructure
- **`sfn_local.py`: a tiny Step Functions interpreter.** It supports exactly what `asl.py` uses: Pass (Parameters, `States.MathAdd`, `States.ArrayRange`), Task (with Retry by error name and Catch), Choice (`And`, `NumericLessThanEquals[Path]`), Map, Succeed and Fail. It keeps a `history` of visited states and a list of `task_calls`, and stops after 500 transitions.
- **`harness.py`:** `run_debate(body, llm)` uses the real `create_debate` and the real handlers, with an in-memory store and the interpreter running `asl.definition()`. It returns the meta, record, audit log, any failure, and the execution (for its history).
- **`fakes.py`: a scripted fake Bedrock.**
  - Advocates look up evidence, then submit citing it.
  - The judge scores by counting cited evidence (`default_scorer`), or deliberately by length (`length_scorer`).
  - The verdict cites the turn ids it sees.
  - Switches for misbehaving: `never_submit`, `bad_output`, `no_tool`, `invent_evidence`, `text_len`, `lookup_claims`.
- **`conftest.py`:** puts `src/` and `tests/` on the import path, enables faults, and provides the `run()` fixture plus a `body()` builder.

### The test files
| File | What it proves (score-sheet item) |
|------|-----------------------------------|
| `test_round_cap.py` | **G2/R3:** exactly N rounds for 3, 4 and 5 (rounds, turns, state history); agents that never stop still end; 9 bad round values rejected; the handler refuses cap+1; a tampered cap of 9 stops at 5 and FAILS without a record; RoundCheck has both guards; the same input gives the same result |
| `test_schema.py` | **G2/R1/R3:** the schema is itself valid; the example and generated records are valid; the full chain replays (ids in order, every turn critiques the previous one); **15 malformed records rejected**; **6 tampered records rejected** by cross-checks; the hash detects an edit |
| `test_failure_handling.py` | **G1/R2:** a lookup fault gives "no evidence found" and the debate completes as DEGRADED; the corpus crashing never raises; an unmatched claim gives NO_EVIDENCE_FOUND; malformed output is REPAIRED; invalid twice gives FALLBACK (scored 0); invented evidence is rejected; a bad score is repaired; a broken judge falls back but still explains the loser; transient errors are retried; an email failure doesn't fail the debate; an invalid record is never stored; faults are ignored when disabled; **chaos at all 6 fault points and all at once**; your own earlier evidence may be re-cited, the opponent's may not |
| `test_limits.py` | **R4:** per-turn lookup and model-call caps; the debate-wide lookup cap (12); truncation; text-only replies forced back to the tool; limits recorded |
| `test_length_bias.py` | **R1 bias:** the judge never sees PRO/CON; the rubric gives no length credit; **a deliberately length-biased judge is caught and corrected (winner changes)**; long with equal evidence doesn't win; short with evidence beats long without; the flag rule |
| `test_api.py` | **Input guardrail:** 11 kinds of bad input rejected; trimming; the status, validate and audit endpoints; 404s; the page has no fault tools |
| `test_concurrency.py` | **Load bonus:** 8 concurrent debates, each with exactly its cap, valid and deterministic |
| `test_state_machine.py` | **Step Functions bonus:** every task retries throttling (bounded); every failure path is caught; the loop has one entry; **the synthesized CloudFormation definition equals `asl.py`** |

---

## Part 5: Evaluation and presenter tools

| File | What it does |
|------|-------------|
| `eval/length_bias_probe.py` | **Live Bedrock**, 5 topics × 3 versions: a SHORT argument with evidence, a LONG weak one 6–8× longer, and the SHORT one PADDED with filler. Pass = SHORT > LONG and PADDED ≤ SHORT + 1 in every case. Writes `eval/results/length-bias-*.json` |
| `eval/results/` | Saved live evidence: **length-bias 5/5, chaos 7/7, load 5/5** |
| `scripts/remote.py` | A small HTTP client (standard library only): finds the API URL from the stack outputs, retries network errors, and has `start` / `wait` |
| `scripts/demo.py` | **Presenter tool:** starts a deployed debate (optionally with faults) and prints the page, audit and validate links. `--wait` prints the result and validation; `--save` writes `submission/` |
| `scripts/live_tests.py` | `chaos` (7 debates, every fault point) and `load` (N concurrent debates with caps 3/4/5) against the deployed stack |
| `scripts/validate_record.py` | Validates any record file: VALID, or a list of errors |
| `submission/` | The real decision record + audit log (54 events) from the deployed stack |
