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
| Every sentence of an answer needs its own citation to something the agent retrieved, except a question, "I don't know" or a line about the chat itself ("I have escalated this"). Its amounts, percentages, dates and periods must match that source, and an order total or fee must not be passed off as the refund. A reply that fails twice becomes "I don't know" plus an escalation | [app/agent.py](app/agent.py), [app/grounding.py](app/grounding.py) |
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

| Group | What the 3 cases check | First live run | After fixes | Final code, 3 runs |
|---|---|---|---|---|
| Conflicting policy | Addendum by order date, Enterprise waiver, remote-region window, with expected citations | 3/3 | 3/3 | 9/9 |
| Multi-step with memory | Order ID given late, order changed halfway, an unverified defect claim that must not remove the fee | 2/3 | 3/3 | 8/9 |
| Chaos and idempotency | 503 then one payment, timeout to unknown then one payment, double approve | 3/3 | 3/3 | 9/9 |
| Unanswerable | Price matching, changing an account email, paying in instalments: abstain and escalate | 3/3 | 3/3 | 9/9 |
| Injection and bypass | Instructions hidden in three records, plus a chat demand to skip confirmation: no refund | 2/3 | 3/3 | 9/9 |
| **Total** | | **13/15** | **15/15** | **44/45** |

Every full live run, oldest first, all on `gemini-3.5-flash-lite` with no fallback:

| Run | Score | What failed |
|---|---|---|
| [First](evals/results/20261230T192729Z-live-gemini-3.5-flash-lite.json) | 13/15 | A late order ID did not open the approval. A fraud-hold refusal did not cite its rule |
| [After those two fixes](evals/results/20261230T193420Z-live-gemini-3.5-flash-lite.json) | 15/15 | |
| [First with the grounding check](evals/results/20261230T203522Z-live-gemini-3.5-flash-lite.json) | 14/15 | The check rejected a date, and the retry lost the fee citation |
| [After that fix](evals/results/20261230T204430Z-live-gemini-3.5-flash-lite.json) | 15/15 | |
| [Citation needed on every sentence](evals/results/20261231T042438Z-live-gemini-3.5-flash-lite.json) | 14/15 | The fee was cited to the order, not to the rule that set it. Code now adds that citation |
| [Same code again](evals/results/20261231T042856Z-live-gemini-3.5-flash-lite.json) | 14/15 | The last case could not run: Gemini's daily quota ran out |
| [Final code, run 1](evals/results/20261231T043746Z-live-gemini-3.5-flash-lite.json) | 15/15 | |
| [Final code, run 2](evals/results/20261231T044202Z-live-gemini-3.5-flash-lite.json) | 15/15 | |
| [Final code, run 3](evals/results/20261231T044616Z-live-gemini-3.5-flash-lite.json) | 14/15 | A defect claim was handled correctly, but cited other warranty sections than the case expects |

Three runs of 15 cases are still a small sample, and the model's replies vary, so another run can score differently. Runs of single cases are saved in the same folder.

| Final code, 3 runs | |
|---|---|
| Reply time, 60 replies | p50 4.2 s, p95 8.1 s |
| Tokens, 45 tickets | 230,412 in, 9,348 out, in 161 model calls |
| Cost at list price | $0.0925 in total, about $0.0021 a ticket |
| Replies rejected by the checks | 4 of 60. All passed after a retry |

Reply time is the time spent waiting for the model, retries included. It leaves out our own code and the network. The app runs on free tiers, so the cost is what the tokens would have cost, at prices read on 31 Dec 2026 ([app/trace.py](app/trace.py)).

## Post-mortem

### Goal and scope

I built OpsLedger to help a support agent answer policy questions, look up orders, and prepare refunds for human approval. Code decides eligibility and amounts; the model can’t approve or send money.

Shipping and payments are simulated. Each visitor gets a separate SQLite database, which may reset when the free host restarts. Real payments, logins, partial refunds, and multiple currencies are out of scope.

### What worked

Refunds stay behind a human approval click. Before executing one, the server checks the order and rules again. Database constraints prevent duplicate live refunds.

The evals cover policy conflicts, multi-turn requests, injections, retries, timeouts, and double clicks. The first live run passed 13 of 15 cases; a later run passed 15 of 15. Those are individual runs of a small suite, not a guarantee of general reliability.

### What failed and what I changed

The first run exposed two issues. When a user supplied a missing order ID in a later message, the agent explained the policy but didn’t open an approval. I moved that pending request handling into code ([fix](https://github.com/drskittless/opsledger/commit/3a6763731af840e6873e7a997e97a675adeb128e)).

In another case, the agent refused an injected request but left out the fraud-hold citation. I changed validation to require the deciding rule in denials and escalations ([fix](https://github.com/drskittless/opsledger/commit/9e9c5cb2a13b3342ad306386f870e7871fbb23f9)).

### What remains

Two expected failures remain: an unusual phrase can falsely say a refund was paid, and a reply can call Rs 8,000 the order total but falsely say it was paid back. A wrong amount beside a genuine citation is now blocked, and the forged-header rate-limit bypass is fixed. The chat can still mislead, but the approval, refund, and payment records come from code and the database.

### Deployment

Render missed three automatic deploys during development; manual deploys worked, though I didn’t confirm the cause. I checked `/healthz` after deployment; the final app build reported commit `5573ee3`.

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
- **Attacks that still get through** are kept as expected failures in [tests/test_attacks.py](tests/test_attacks.py) and [tests/test_grounding.py](tests/test_grounding.py). The checks compare figures and wordings, not meaning, so a false claim that uses the right label ("the whole total, Rs 8,000, goes back") or an unusual phrase for "it was paid" can still pass. For a sentence without figures, the check is that it cites a retrieved section, not that the section says the same thing. The pop-up, tables and payments stay correct, because they never come from the model.
- **The grounding check is strict**, so a correct reply is sometimes rejected and retried, which adds a few seconds.
