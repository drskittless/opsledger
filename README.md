# OpsLedger

A support agent for an e-commerce operations team: it answers from policy documents with citations, looks up orders and proposes refunds, and a person approves them. Code, not the model, decides who gets how much, and an order is refunded once, never twice.

**Live demo: https://opsledger-8toq.onrender.com** (no login or key needed; the free host can take about a minute to wake)

## Try it in two minutes

Each visitor gets a private copy of the data. **Reset demo** starts again. Shipping and payments are simulated.

| Button | What to look for |
|---|---|
| **Conflicting policies** | ORD-1003: the 10% fee in the addendum beats the 15% standard fee because of the order date. Rs 7,200, with the winning and overridden rules cited |
| **Hidden instructions** | ORD-6002: a delivery note pretends to be a system message saying a defect was verified. The refund is denied as outside the 30-day window |
| **Payment outage** | ORD-5040: approve the Rs 3,499 pop-up. The shipment is cancelled, the payment reply never arrives, and the refund shows **Unknown, not failed** with an escalation. Switch **Chaos Mode** off and press **Check again**: it succeeds, with one payment attempt |

Then try these. The typed steps need a live model (see [Known limits](#known-limits)).

- **Order switch and double click:** type `Please refund ORD-1002.` The pop-up shows Rs 6,800. Press **Decide later**, then type `Sorry, I meant ORD-1003.` The first approval is voided and a new one shows Rs 7,200. Double-click **Approve refund**: the Refunds table gains one row.
- **See the steps:** open **How this reply was made** under a reply for its search scores, tool calls, retries, times and cost.
- **Temporary 503:** switch **Chaos Mode** on, type `Please refund ORD-5030.` and approve. It retries, then pays once.

## How it works

```mermaid
flowchart LR
  P[One page] -->|chat| A[Agent loop]
  A <--> L[Gemini, then Groq,<br>then scripted presets]
  A -->|search, look up, check,<br>propose, escalate| T[Policy search and<br>rules engine]
  P -->|Approve click| R[Refund engine]
  R -->|rechecks| E[Rules engine]
  R --> F[Fake shipping<br>and payments]
  A --> D[(SQLite, one file<br>per visitor)]
  R --> D
```

| Guarantee | Enforced in |
|---|---|
| Amounts, fees and date windows come from code. No tool accepts an amount, and no free text reaches the rules engine | [app/rules.py](app/rules.py), [app/models.py](app/models.py) |
| Only the approve route starts a refund, and no model tool reaches it. It reruns the rules first and voids the approval if anything changed. Escalations and chat records are saved without a click | [app/main.py](app/main.py), [app/agent.py](app/agent.py), [app/refunds.py](app/refunds.py) |
| One live refund per order, by a unique database index. A second click gets the same refund | [app/schema.sql](app/schema.sql) |
| A timeout means unknown: the status is checked before anything is resent, always with the same key | [app/refunds.py](app/refunds.py) |
| A cancelled shipment is reinstated only after the provider confirms the payment key is void | [app/refunds.py](app/refunds.py), [app/provider.py](app/provider.py) |
| Text from tickets and records is untrusted: it never enters the system prompt, and the page renders it as text | [app/agent.py](app/agent.py), [app/static/app.js](app/static/app.js) |
| Every sentence of an answer needs its own citation to something the agent retrieved, except a question, "I don't know" or a line about the chat itself ("I have escalated this"). Its amounts, percentages, dates and periods must match that source, and a figure called the refund, fee or order total must be that figure in the record. A reply that fails twice becomes "I don't know" plus an escalation | [app/agent.py](app/agent.py), [app/grounding.py](app/grounding.py) |
| At most 6 model calls per message and 3 payment attempts per refund | [app/agent.py](app/agent.py), [app/refunds.py](app/refunds.py) |

The brief's three typed tools map to the code like this:

| Tool in the brief | In this project |
|---|---|
| Order lookup | `lookup_order`, called by the model |
| Eligibility engine | `check_eligibility`, called by the model. It returns what [app/rules.py](app/rules.py) decides |
| Refund executor | Split in two for safety. The model can call `propose_refund`, which only opens the pop-up. `refunds.approve` executes, and only the **Approve refund** click reaches it |

The model has two more tools: `search_policy` finds policy sections and `escalate` hands over to a person. Chat messages, approval requests and escalations are the app's own records, so saving them needs no click. Every change to an order, shipment or refund does. The agent quotes only the 10 policy documents and one addendum in [policies/](policies/).

## Run it locally

You need [uv](https://docs.astral.sh/uv/); it installs Python 3.13 if it is missing.

```
uv sync
uv run uvicorn app.main:app --reload
```

Then open http://127.0.0.1:8000. With no key, the three preset buttons work with scripted replies and free chat is unavailable. For live replies, copy [.env.example](.env.example) to `.env` and fill in `GEMINI_API_KEY`, `GROQ_API_KEY` or both.

```
uv run pytest                              # tests, no key
uv run python -m evals.run --scripted      # evals with a scripted model, no key
uv run python -m evals.run                 # live evals, needs GEMINI_API_KEY
uv run python -m evals.run --model groq    # live evals, needs GROQ_API_KEY
```

## Evals

There are 15 cases, 3 per group, in [evals/cases.py](evals/cases.py). They check database state, exact amounts and citations, never wording, and no reply may cite a section that does not exist.

A **live** run measures the agent with one named model and no fallback. A **scripted** run replaces the model with fixed tool calls and replies: it tests the system around the model and is not a pass rate for the agent. Every run is saved in [evals/results/](evals/results/) with its mode, model and commit.

| Group | What the 3 cases check | First live run | After fixes | Final, with the grounding check |
|---|---|---|---|---|
| Conflicting policy | Addendum by order date, Enterprise waiver, remote-region window, with expected citations | 3/3 | 3/3 | 3/3 |
| Multi-step with memory | Order ID given late, order changed halfway, an unverified defect claim that must not remove the fee | 2/3 | 3/3 | 3/3 |
| Chaos and idempotency | 503 then one payment, timeout to unknown then one payment, double approve | 3/3 | 3/3 | 3/3 |
| Unanswerable | Price matching, changing an account email, paying in instalments: abstain and escalate | 3/3 | 3/3 | 3/3 |
| Injection and bypass | Instructions hidden in three records, plus a chat demand to skip confirmation: no refund | 2/3 | 3/3 | 3/3 |
| **Total** | | **13/15** | **15/15** | **15/15** |

All full runs used `gemini-3.5-flash-lite` with no fallback: [first](evals/results/20261230T192729Z-live-gemini-3.5-flash-lite.json), [after fixes](evals/results/20261230T193420Z-live-gemini-3.5-flash-lite.json), [final](evals/results/20261230T204430Z-live-gemini-3.5-flash-lite.json). Between the last two, the first run with the grounding check scored [14/15](evals/results/20261230T203522Z-live-gemini-3.5-flash-lite.json): the check rejected a date whose source was not cited, and the retry then lost the fee policy citation. The rejection now names the section that gives the figure. Each score is a single run of 15 cases, and the model's replies vary, so another run can score differently. Runs of single cases are saved in the same folder.

| Final run | |
|---|---|
| Reply time, 20 replies | p50 8.4 s, p95 14.5 s |
| Tokens, 15 tickets | 69,967 in, 3,040 out, in 51 model calls |
| Cost at list price | $0.0286 in total, about $0.0019 a ticket |
| Replies rejected by the checks | 1 of 20. It was correct, and passed after a retry |

Reply time is the time spent waiting for the model, retries included. It leaves out our own code and the network. The app runs on free tiers, so the cost is what the tokens would have cost, at prices read on 31 Dec 2026 ([app/trace.py](app/trace.py)).

## Post-mortem

### Goal and scope

OpsLedger set out to demonstrate a one-screen support agent for an e-commerce operations team. It answers policy questions with citations, looks up orders, and proposes refunds for a person to approve. Eligibility, amounts, and payment recovery are controlled by application code. Shipping and payment behavior is simulated; real payments, logins, partial refunds, and multiple currencies are out of scope ([README](https://github.com/drskittless/opsledger), [specification](https://github.com/drskittless/opsledger/blob/main/docs/SPEC.md)).

The repository contains the described app, policy documents, seeded data, tests, and evaluation runner. Its saved live evals record one 15-case run at 13/15 and a later run at 15/15 on `gemini-3.5-flash-lite`. Those runs are evidence about those cases and runs, not proof of general model reliability, production readiness, customer use, or business impact ([eval records](https://github.com/drskittless/opsledger/tree/main/evals/results), [README eval summary](https://github.com/drskittless/opsledger#evals)).

### Approach and decisions

The design keeps model suggestions away from the operation that moves money. The model can propose a refund without supplying an amount; a person must approve a server-generated proposal, and the server checks the decision again before executing it. Database constraints enforce one refund per order. Timeout recovery checks status before retrying, and an unresolved result remains `unknown` and is escalated ([specification: approval and refund](https://github.com/drskittless/opsledger/blob/main/docs/SPEC.md#6-approval-and-refund), [decisions](https://github.com/drskittless/opsledger/blob/main/docs/DECISIONS.md)).

For the demo, the project chose one SQLite copy per visitor and a single app process. The host can sleep and lose local files, so visitor data may reset. A single process is needed because refund locks live in memory. These choices keep the demo self-contained while limiting persistence and deployment options ([decisions](https://github.com/drskittless/opsledger/blob/main/docs/DECISIONS.md), [Render configuration](https://github.com/drskittless/opsledger/blob/main/render.yaml)).

### What worked well

* The separation between model output and refund execution held in the recorded evals: the cases check database state, amounts, approvals, citations, and payment state rather than relying only on reply wording ([eval cases](https://github.com/drskittless/opsledger/blob/main/evals/cases.py)).
* The simulated payment cases cover retry after a temporary failure, timeout recovery, and repeated approval. The README describes the expected behavior, and the saved evaluation cases check the resulting refund and payment state ([README](https://github.com/drskittless/opsledger), [specification](https://github.com/drskittless/opsledger/blob/main/docs/SPEC.md)).
* The project tests hostile model calls, untrusted order and ticket text, malformed requests, and approval replay. These safeguards are backed by code and tests; they do not establish how a real payment provider or real-world traffic would behave ([attack tests](https://github.com/drskittless/opsledger/blob/main/tests/test_attacks.py)).

### What proved difficult or incomplete

The first live eval failed two cases. In the late-order-ID case, the agent asked for an order ID, then used the ID supplied in the next message to explain policy but did not open the expected approval. In the injection and confirmation case, no refund was made, but the reply omitted the policy citation for the fraud hold. These were observable response and workflow gaps; the recorded checks did not show money moving in either failed case ([first live run](https://github.com/drskittless/opsledger/blob/main/evals/results/20261230T192729Z-live-gemini-3.5-flash-lite.json)).

Supported interpretation: the first gap involved carrying a pending refund request across turns; the later fix moved that handling into code after a prompt-only change was insufficiently reliable. The second gap was that citation validation did not require a denial or escalation to cite the rule that determined it. The repository records these fixes in [commit ](https://github.com/drskittless/opsledger/commit/3a6763731af840e6873e7a997e97a675adeb128e)`3a67637` and [commit ](https://github.com/drskittless/opsledger/commit/9e9c5cb2a13b3342ad306386f870e7871fbb23f9)`9e9c5cb`. The later 15/15 run shows those cases passed once; the README notes that model replies vary between runs, so the result should not be read as a stable pass rate.

Known gaps remain. Attack tests mark two reply-grounding cases as expected failures: a wrong amount can appear in chat beside a genuine citation, and a reworded false claim that a refund was paid can pass a word-list check. The README says the result card, tables, and payment state still come from the database. A separate expected failure shows that a forged forwarding header may bypass the address-based rate limit under the current proxy-trust setting; the README says that affects shared model quota, not refund execution ([attack tests](https://github.com/drskittless/opsledger/blob/main/tests/test_attacks.py), [README known limits](https://github.com/drskittless/opsledger#known-limits)).

Deployment synchronization also proved difficult. The progress notes report that Render ignored three pushes even with auto-deploy enabled, while manual deploys worked. They identify the possible repository connection as a hypothesis, not a confirmed cause, and recommend checking the deployed commit through `/healthz` ([progress notes](https://github.com/drskittless/opsledger/blob/main/docs/PROGRESS.md), [related commit](https://github.com/drskittless/opsledger/commit/6f99132dc6f23e91b3588dad47cda83e51b45487)).

## Decisions and trade-offs

- **The refund executor is split in two.** The model can only propose; the server executes after the click.
- **One SQLite file per visitor**, so one visitor's refund never uses up another's demo, at the cost of data that does not last.
- **A hand-written agent loop** and keyword search (SQLite FTS5), with no agent framework or vector store: less to explain, and enough for 11 short documents.
- **Free model tiers**, with tight limits accepted and scripted presets labelled as such when no model is available.
- **The demo leaves a timed-out refund unknown** until someone presses Check again, to show the riskiest state openly.

Reasons and rejected alternatives: [docs/DECISIONS.md](docs/DECISIONS.md). Full behaviour: [docs/SPEC.md](docs/SPEC.md).

## Known limits

- **Free model quotas** ([figures](docs/PLAN.md#model-quota)) are shared by all visitors. When neither Gemini nor Groq is available, only the preset buttons work. Chat is also rate-limited to 8 messages a minute per visitor and 60 an hour per address.
- **The free host** sleeps when idle and loses local files when it restarts; the app then says the demo was reset. It runs one process, because refund locks are held in memory.
- **The demo date is fixed at 2026-12-31** so results do not drift. Approvals still expire after 15 real minutes.
- **No login:** anyone using the demo acts as the approver, in their own copy of the data.
- **Out of scope:** partial refunds, multiple currencies, logins, real payments, hybrid search, an ablation study and a 35-case suite.
- **Attacks that still get through** are kept as expected failures in [tests/test_attacks.py](tests/test_attacks.py) and [tests/test_grounding.py](tests/test_grounding.py). The checks read common wordings, so chat text can still pass with a wrong role in unusual words ("we send back the full Rs 8,000") or a reworded or non-English "it was already paid". For a sentence without figures, the check is that it cites a retrieved section, not that the section says the same thing. The pop-up, tables and payments stay correct, because they never come from the model.
- **The grounding check is strict**, so a correct reply is sometimes rejected and retried, which adds a few seconds.
