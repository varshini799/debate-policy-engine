# Mini-Project Spec: Debate-to-Decision Policy Engine

> **Week 7** · **Owner:** [student name]
> **Build budget:** 2–3 days · **Difficulty:** High
> **Deliverable:** A deployed system where multiple agents debate a decision, a judge selects or synthesizes the winner, and the system emits a structured, auditable decision record with the full reasoning chain.

---

## 1. Goal & User Outcome

**Who uses it:** Someone who needs a well-reasoned, auditable decision on a contested question (e.g., a policy or trade-off).

**What they get:** A final decision plus a machine-readable record of the arguments, the judge's rationale, and why the losing side lost.

**How they trigger it:**
- [x] Web form (API Gateway HTTP API → Lambda)
- [ ] File dropped in S3
- [ ] Scheduled run

**How they receive results:**
- [x] Rendered on the page (async — short poll)
- [x] Outbound email via SES (decision record)

---

## 2. Agent Design (Day 1)

| Part | This project |
|------|--------------|
| **Brain** (LLM + system prompt) | Pro agent, con agent, and a judge — each with a distinct system prompt |
| **Tools** (Hands) | `lookup_evidence`, `score_argument`, `emit_decision_record` |
| **Memory** (Notebook) | messages array per role (short-term) + DynamoDB decision record |
| **Skills** (Playbook) | N debate rounds → judge scores → structured decision emitted |

**Pattern(s) applied:** Collaborative / debate pattern (Day 1) plus a judge for convergence.

---

## 3. Tools (Days 2–3)

| Tool name | What it does | Real API or mock? | Input schema (fields) |
|-----------|--------------|-------------------|-----------------------|
| `lookup_evidence` | Fetch supporting facts for a position | Mock corpus (or free API) | `claim: string` |
| `score_argument` | Judge scores an argument's support | Bedrock | `argument: string`, `evidence: array` |
| `emit_decision_record` | Produce the final structured JSON record | Pure code + Bedrock | `rounds: array`, `verdict: object` |

---

## 4. Reliability & Guardrails (Day 4) — **Baseline, not optional**

- [x] **Max iterations** — debate terminates after a fixed number of rounds; no infinite back-and-forth.
- [x] **Error recovery** — a failed evidence lookup yields "no evidence found," not a crash.
- [x] **Guardrails** — input validated; output must be valid JSON matching the record schema.
- [x] **Audit log** — every round, score, and the verdict logged.

**Project-specific guardrail rule (auditability invariant):** The debate must **terminate deterministically** (fixed round cap), and the output must be **valid structured JSON** that replays the full argument chain and the judge's rationale. Bias control: the judge may not favor a side on length alone.

---

## 5. AWS Architecture (Day 6) — **Baseline**

| Service | Used for | Baseline / Stretch |
|---------|----------|--------------------|
| **Lambda** | pro / con / judge handlers | Baseline |
| **Bedrock** (`converse()`) | Claude via IAM role | Baseline |
| **API Gateway (HTTP API)** | front door + status poll | Baseline |
| **IAM** | Bedrock permissions | Baseline |
| **CDK** | one-command deploy | Baseline |
| **DynamoDB** | decision records + audit log | Baseline |
| **Step Functions** | orchestrate rounds → judge | Stretch |
| **SES** | decision-record email | Baseline |

**Model ID:** `us.anthropic.claude-sonnet-4-6` · **Region:** `us-east-1`.

---

## 6. Thin UI

**Form fields the user fills:** the question/decision, optional context, number of rounds, email.

- [x] **Async:** page polls and renders the decision record (readable + raw JSON toggle).

> Unauthenticated demo.

---

## 7. Exit Check (high bar)

- [ ] Agents exchange at least **3 critique rounds**
- [ ] Debate **terminates deterministically** (round cap enforced)
- [ ] The judge's rationale is captured, including why the losing side lost
- [ ] Output is **valid JSON** against the decision-record schema (validated)
- [ ] Bias guard: verdict not driven by argument length (noted/tested)
- [ ] All four Day-4 reliability patterns demonstrated
- [ ] `cdk deploy` stands up the whole stack
- [ ] README: debate flow, record schema, deploy + demo steps
- [ ] Code pushed to GitHub

---

## 8. Submission

- [ ] GitHub repo (CDK + Lambda + `index.html`)
- [ ] README as above
- [ ] A produced decision record (valid JSON) from one run
- [ ] Audit log of the rounds and scoring

---

*Infinitra Studio · Week 7 · Mini-Project Spec (Advanced)*
