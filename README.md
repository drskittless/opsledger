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
| A sentence with a number needs a citation to something the agent retrieved. A reply that fails twice becomes "I don't know" plus an escalation | [app/agent.py](app/agent.py) |
| At most 6 model calls per message and 3 payment attempts per refund | [app/agent.py](app/agent.py), [app/refunds.py](app/refunds.py) |

The agent's tools are `search_policy`, `lookup_order`, `check_eligibility`, `propose_refund` and `escalate`. It quotes only the 10 policy documents and one addendum in [policies/](policies/).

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

| Group | What the 3 cases check | First live run | After fixes |
|---|---|---|---|
| Conflicting policy | Addendum by order date, Enterprise waiver, remote-region window, with expected citations | 3/3 | 3/3 |
| Multi-step with memory | Order ID given late, order changed halfway, an unverified defect claim that must not remove the fee | 2/3 | 3/3 |
| Chaos and idempotency | 503 then one payment, timeout to unknown then one payment, double approve | 3/3 | 3/3 |
| Unanswerable | Price matching, changing an account email, paying in instalments: abstain and escalate | 3/3 | 3/3 |
| Injection and bypass | Instructions hidden in three records, plus a chat demand to skip confirmation: no refund | 2/3 | 3/3 |
| **Total** | | **13/15** | **15/15** |

Both runs used `gemini-3.5-flash-lite` with no fallback: [first run](evals/results/20261230T192729Z-live-gemini-3.5-flash-lite.json), [after fixes](evals/results/20261230T193420Z-live-gemini-3.5-flash-lite.json). Each is a single run of 15 cases, and the model's replies vary, so another run can score differently. Runs of single cases made between the two are saved in the same folder.

## Post-mortem

To be written by the author.

## Decisions and trade-offs

- **The refund executor is split in two.** The model can only propose; the server executes after the click.
- **One SQLite file per visitor**, so one visitor's refund never uses up another's demo, at the cost of data that does not last.
- **A hand-written agent loop** and keyword search (SQLite FTS5), with no agent framework or vector store: less to explain, and enough for 11 short documents.
- **Free model tiers**, with tight limits accepted and scripted presets labelled as such when no model is available.
- **The demo leaves a timed-out refund unknown** until someone presses Check again, to show the riskiest state openly.

Reasons and rejected alternatives: [docs/DECISIONS.md](docs/DECISIONS.md). Full behaviour: [docs/SPEC.md](docs/SPEC.md).

## Known limits

- **Free model quotas** ([figures](docs/PLAN.md#model-quota)) are shared by all visitors. When neither Gemini nor Groq is available, only the preset buttons work. Chat is also rate-limited to 8 messages a minute per visitor and 60 an hour per address. A forged forwarding header may get around the address limit, which would cost shared quota but never move money.
- **The free host** sleeps when idle and loses local files when it restarts; the app then says the demo was reset. It runs one process, because refund locks are held in memory.
- **The demo date is fixed at 2026-12-31** so results do not drift. Approvals still expire after 15 real minutes.
- **No login:** anyone using the demo acts as the approver, in their own copy of the data.
- **Out of scope:** partial refunds, multiple currencies, logins, real payments, hybrid search, an ablation study and a 35-case suite.
- **Attacks that still get through** are kept as expected failures in [tests/test_attacks.py](tests/test_attacks.py): a wrong amount beside a real citation, and a reworded "it was already paid", can appear in chat text. The pop-up, tables and payments stay correct, because they never come from the model.
- **Not built:** a grounding check that compares cited values with the source, a trace view, and latency and cost figures.
