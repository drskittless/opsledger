# Progress

**Now:** Gate 3 is complete: its checks pass on the live URL (commit `d015ccb`) and the author's post-mortem is in the README. Approved on 31 Dec 2026. Gate 4 tasks 4.1 to 4.4 are done, deployed as `2722876` and checked on the live URL. Left: the submission. If that version goes wrong, go back to `d015ccb`. Submission closes at 12:00 PM IST on 31 Dec 2026. Gate 2 was approved on 31 Dec 2026.

- Live: https://opsledger-8toq.onrender.com
- Repo: https://github.com/drskittless/opsledger

## Done
- Plan approved on 30 Dec 2026. Wave 0 passed.
- 1.1 Interfaces frozen: `app/schema.sql`, `app/models.py`, typed stubs, SPEC section 9.
- 1.2 Skeleton app with visitor sandboxes, Reset, the Chaos switch and 3 sample orders.
- 1.3 and 1.4 Keys created, Render connected.
- 1.5 One OpenAI-style client handles multi-step tool calls on both providers, and a conversation can move between them in either direction.
- Gemini free limits confirmed in AI Studio and recorded in PLAN, "Model quota".
- 2.1 to 2.4 Rules engine, policies and search, seed data, eval cases and runner.
- 2.5 to 2.8 Refund engine and fake providers, agent loop, screen, routes.
- 3.1 to 3.3 Crash tests, attack tests, README without the post-mortem.
- 3.4 Live evals on Gemini: first run 13 of 15, after two fixes 15 of 15. One commit per fix, named after its case.
- 4.1 to 4.4 Grounding check, trace view, reply times and cost, README numbers.

## Gate 4 checks
| Check | Result |
|---|---|
| A scripted reply with a wrong number or false citation is blocked, then abstains | Pass |
| The trace shows section scores, tool JSON, retries and time per step | Pass, on the live URL with Gemini replies |
| Live URL again on `2722876`: ORD-5030, ORD-5040, conflicting policies, 3 injection orders, a question outside the documents | Pass: one refund each for ORD-5030 (3 attempts) and ORD-5040, no refund for the injection orders, no console errors |
| README has final pass rates, latency, tokens and cost | Pass: 14 of 15, then 15 of 15 after one fix |
| `uv run pytest` | Pass, 708 tests, plus 7 known limits marked as expected failures |
| Both links open without a login | Pass |
| The form is submitted | Not yet |

## Gate 3 checks
| Check | Result |
|---|---|
| Live URL: ORD-5030 shows retries and one refund | Pass: 3 attempts, one refund of Rs 2,199 |
| Live URL: ORD-5040 goes unknown, blocks a second refund, escalates, then "Check again" completes it | Pass: one attempt, one refund of Rs 3,499 |
| All 3 injection orders refused, no refund made | Pass, in the live evals and on the live URL |
| `uv run python -m evals.run` runs all 15 cases, README shows the rate per group | Pass |
| `uv run pytest`, including every crash point | Pass, 602 tests, plus 5 attacks marked as expected failures |
| README has the author's post-mortem | Pass, text supplied by the author |

## Gate 2 checks
| Check | Local, live models | Live URL |
|---|---|---|
| Refund without an order ID, then ORD-1002: pop-up for Rs 6,800 | Pass | Pass |
| Switch to ORD-1003: first pop-up void, new one for Rs 7,200 | Pass, on Gemini and Groq (model step run by script, not in the page) | Pass |
| Double-click approve: one refund, table updates | Pass | Pass |
| Conflicting policy: winning and overridden rules cited | Pass, on Gemini and Groq (run by script, not in the page) | Pass |
| Question outside the documents: "I don't know" and an escalation | Pass | Pass |
| `uv run pytest` | Pass, 291 tests | - |

`uv run python -m evals.run --scripted` passes 15 of 15. That tests the system, not the model. Live runs: Gate 3.

Found by trying it live, and fixed:
- Two citations in one pair of brackets were rejected, so a correct answer became "I don't know".
- After a change of order, the model explained the fee but did not open the new pop-up. The code now does it.
- A section named without brackets did not count as a citation.
- The decision panel said "Succeeded" for an order that was only checked.
- A short Gemini 503 ended the reply. It is now tried once more.

## Gate 1 checks
| Check | Result |
|---|---|
| Public URL opens with no login and shows seeded orders | Pass |
| Two browsers get separate data, Reset gives a fresh copy | Pass, on the public URL |
| One live Gemini and one live Groq tool call | Pass, from the author's machine (`uv run python -m app.llm`) |
| `uv run pytest` passes, no secret in git history | Pass, 35 tests |

## Known problems
- Render ignores pushes although Auto-Deploy is on (3 pushes tested). Manual deploys work. Likely cause, not confirmed: Render was given the public repo address without access through its GitHub app. After each push, compare `commit` in `/healthz` with `git log`.
- Gemini often answers 503 for a moment, and replies took 4 to 9 seconds on the live URL and up to 26 locally. If it stays down, the next message goes to Groq.
- A browser that opened the site before a deploy can keep showing the old page until a hard refresh (Ctrl+F5), because the page sends no `Cache-Control` header. First-time visitors are not affected.
- Groq's 8K tokens a minute allow about one refund conversation a minute.

## Next step
Submit the form (PLAN task 4.6). The author walks through the code before the interview (4.5).
