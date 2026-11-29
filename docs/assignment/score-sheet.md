# Score Sheet — ADV07: Debate-to-Decision Policy Engine

**Pass:** ≥75/100 baseline **AND** Gate 1 = Y **AND** Gate 2 = Y. · Shape: pro/con/judge debate (async short poll) · Model `us.anthropic.claude-sonnet-4-6` / `us-east-1` · **Invariant: terminates on a round cap; output valid JSON replaying the chain; no length bias**

`Student: ______________  Repo: ______________  Grader: ______  Date: ______  Demo: [ ]live [ ]rec  [ ]fresh cdk deploy`

### Gates — do first (any N ⇒ cannot pass, bonus forfeited)
| Gate | Pass? |
|------|-------|
| **G1 Reliability:** ≥3 of 4 Day-4 patterns present AND working | Y / N |
| **G2 Invariant proven:** round cap enforced (deterministic termination) AND the decision record validates against the JSON schema — by a run/test | Y / N |

### Part A — Core (55)
| # | Criterion | Check (full = all ticked) | Score |
|---|-----------|---------------------------|-------|
| 1 | **Debate design** | pro / con / judge each with a distinct system prompt · N rounds → judge scores → structured decision · collaborative + judge for convergence | __/15 |
| 2 | **Tools & data contracts** | `lookup_evidence` `score_argument` `emit_decision_record` · precise schemas · structured JSON record | __/10 |
| 3 | **Day-4 reliability** *(Gate 1)* | round cap (no infinite back-and-forth) · failed lookup → "no evidence found" · output must be valid JSON · every round/score/verdict logged | __/15 |
| 4 | **CDK deploy** | `cdk deploy` whole stack · Bedrock via IAM · **no API key** | __/10 |
| 5 | **README + diagram** | architecture + debate flow + **record schema** · deploy + demo steps | __/5 |

### Part B — Resilience (45) — the auditability score
| # | Criterion | Check (evidence required, not claims) | Score |
|---|-----------|---------------------------------------|-------|
| R1 | **Invariant under stress** *(Gate 2)* | debate **terminates deterministically** (round cap), output is **valid structured JSON** replaying the full chain + judge rationale; verdict not driven by argument length — **shown by schema validation + bias check** | __/15 |
| R2 | **Failure handling** | failed evidence lookup yields "no evidence," not crash · malformed output rejected/repaired · judge rationale incl. why losing side lost · no unlogged crash | __/12 |
| R3 | **Automated cap/schema test** *(Gate 2)* | harness asserts round cap enforced AND JSON-schema validation on the record · runnable | __/10 |
| R4 | **Resource awareness** | round cap binds · per-round turn cap · evidence lookups bounded | __/8 |

`Patterns working (crit 3): __/4     CORE: ___/55   RESILIENCE: ___/45   BASELINE: ___/100  (pass ≥75 AND G1=Y AND G2=Y)`

Bands: full / ~70% core, ~60% resilience / ≤40%. Crit 3: all 4 demoed=15 · 3 of 4=~10 · ≤2=Gate 1 fails.

### Part C — Stretch (cap +10, baseline must pass first)
| Stretch | For ADV07 | Earned |
|---------|-----------|--------|
| Step Functions orchestration of rounds → judge (`Retry`/`Catch`) | **natural** | __/4 |
| Chaos depth — invariant holds under faults injected at every step | applicable | __/3 |
| Load depth — determinism holds under N≥5 concurrent debates | applicable | __/2 |
| CloudWatch dashboards / alarms on emitted metrics | optional | __/1 |

`STRETCH (capped +10): __/10        FINAL: ___/110     Pass: Y / N`

### Notes / follow-ups
`____________________________________________________________________`
`____________________________________________________________________`

### Oral check (tick covered)
Design: [ ] distinct prompts per role [ ] how the judge converges ·
Tools: [ ] `emit_decision_record` schema [ ] evidence lookup ·
Reliability: [ ] force a failed lookup → "no evidence" [ ] round/score/verdict log ·
Invariant: [ ] show round cap stops it [ ] validate record against JSON schema [ ] length-bias guard (long ≠ winner) ·
AWS: [ ] Bedrock auth/no key [ ] fresh deploy [ ] status poll + SES record ·
Understanding: [ ] hardest/faked part [ ] what makes a verdict auditable

*Infinitra Studio · Week 7 · ADV07*
