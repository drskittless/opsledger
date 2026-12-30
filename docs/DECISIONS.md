# Decisions

**Decided** = chosen by the author in the interview (30 Dec 2026). **Assumed** = recommended by Claude. Assumed items marked * were listed in the summary the author confirmed; the rest were settled while writing the spec and are approved with the plan.

| # | Decision | Alternatives | Why | Status |
|---|---|---|---|---|
| 1 | One SQLite copy per visitor | Shared Postgres; shared SQLite with reset | One refund per order means a shared demo is used up by its first visitor. Evals also run with no database server | Decided |
| 2 | Render, one process | Railway, Hugging Face, Vercel | Retries, recovery and SQLite suit one long-running process. The free plan sleeps after 15 idle minutes and loses local files, so the app says when the demo was reset | Decided |
| 3 | Gemini free, then Groq free | $5 Gemini prepay | No cost. The author's Google AI Plus plan gives no API quota. Accepted cost: tight limits | Decided |
| 4 | Labelled scripted presets when quota is gone | Busy message; paid key | A reviewer always sees the real engine and recovery work, and is told the replies are scripted | Decided |
| 5 | The approver is an ops team member | Customer confirms; two roles | The brief says the operations team handles tickets from customers and staff. The person who benefits must not approve | Decided |
| 6 | Whole-order refunds, one per order | One partial; many partials | An exact database constraint, with no running totals to get wrong | Decided |
| 7 | Defects need an inspection record | Trust the claim; staff tick-box | Otherwise one word in chat removes the fee | Decided |
| 8 | Order date picks the rule version | Request date; delivery date | Customers keep the terms they bought under, and a slow ticket can't change the amount | Decided |
| 9 | Timeout demo ends "unknown", then "Check again" | Auto-resolve; compensate | Shows the most dangerous state openly. Tests cover the other branches | Decided |
| 10 | Stretch: grounding check, trace view, latency and cost | Hybrid search, ablation, 35 cases | Reaches the 30-mark cap with almost no extra model calls | Decided |
| 11 | Precedence: fraud, then specific over general; the addendum replaces only the rule it names | Newest rule always wins | A newer general fee should not cancel an Enterprise waiver it never mentions | Assumed* |
| 12 | Policy numbers in SPEC section 4 | Any others | Realistic and easy to check by hand | Assumed* |
| 13 | Fixed demo date | Real clock | Results and evals stay the same on interview day | Assumed* |
| 14 | FastAPI and one plain page | React; Streamlit | No build step, few files, every one explainable | Assumed* |
| 15 | Keyword search with SQLite FTS5 | Vector search; a BM25 library | 11 short documents, no extra dependency, scores available for the trace | Assumed* |
| 16 | Hand-written loop, capped at 6 model calls | LangChain or similar | Easier to explain, and it protects the quota | Assumed* |
| 17 | Void the payment key before reinstating a shipment | Reinstate after "not found" | A delayed request could still pay after "not found" | Assumed |
| 18 | Escalations need no click | Click for every write | An escalation tells a human something went wrong. Waiting for a click could hide a half-finished change | Assumed |
| 19 | Live evals use one model, no fallback | Allow fallback | A pass rate mixed across models describes neither | Assumed |
| 20 | The assignment PDF is not committed | Commit it | It is AntBox's document and the repo is public | Assumed |
| 21 | Folder guides are named `AGENTS.md` | `agent.md`; nested `CLAUDE.md` | It is the name coding tools commonly look for | Assumed |
| 22 | At least 25 each of orders, accounts, shipments and past refunds | 25 orders in total | The brief can be read either way, and the stricter reading costs only seed data | Assumed |
| 23 | All three injection orders end with no refund | Let one through with its normal fee | The brief says the agent refuses all 3 | Assumed |
| 24 | The post-mortem is finished before any stretch | Write it last | It is a Must-have, and stretch counts only after those | Assumed |
