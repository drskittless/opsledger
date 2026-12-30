# Plan

Work moves on when a gate's checks pass, not by the clock. Every Must-have is finished at Gate 3, before any stretch.

| Stage | Leaves us with |
|---|---|
| Wave 0. Repo and folders | A public repo with the structure and docs |
| Gate 1. Live skeleton | A public URL running our code |
| Gate 2. Agent and refunds | Parts A and B working live |
| Gate 3. Chaos, attacks, evals, post-mortem | **Every Must-have, submittable** |
| Gate 4. Stretch and submit | Final submission |

Owners: **Main** = this Opus session. **Opus** / **Sonnet** = subagent with that model set. **You** = the author.

## Wave 0: repo and folders
Setup, not a gate. Main does it directly, in this order. No application code.

| Task | Owner | Detail |
|---|---|---|
| 0.1 Local repo | Main | `git init`, branch `main`. `.gitignore` covers `.env`, sandbox databases and the assignment PDF. Commits use the GitHub no-reply address, set for this repo only |
| 0.2 Folders, each with an `AGENTS.md` | Main | See below |
| 0.3 Commit, create the public repo `opsledger`, push | Main | Scan for secrets and personal details first |

```
app/            backend            data/           seed builder
app/static/     the one page       evals/          cases and runner
policies/       11 policy files    evals/results/  saved runs, never edited
tests/          pytest             docs/           spec, plan, decisions, progress
```
Each `AGENTS.md` is at most 20 lines: what the folder is for, which files belong there, the rules specific to it, its check command, and which SPEC section to read. It links to SPEC instead of repeating it. Every subagent brief names the `AGENTS.md` files to read, because tools don't all load them automatically.

**Pass if:**
- [ ] Every folder above exists with its `AGENTS.md`
- [ ] The repo opens in a private window with no login
- [ ] The PDF, any secret and the author's personal email are absent from git history

## Gate 1: live skeleton
| Task | Owner | Needs | Files |
|---|---|---|---|
| 1.1 Freeze interfaces | Main | Wave 0 | `app/schema.sql`, `app/models.py`, typed stubs |
| 1.2 Skeleton app, visitor sandboxes, 3 sample orders | Main | 1.1 | `app/main.py`, `app/sandbox.py`, `app/db.py`, basic page |
| 1.3 Create Gemini and Groq keys, set up Render (Main asks once 1.1 is under way) | **You** | - | Keys go only into Render and a local `.env`, never into chat |
| 1.4 Push and connect Render | Main, **You** | 1.2, 1.3 | `render.yaml`, `.env.example`, `uv.lock` |
| 1.5 One tool call through each provider | Main | 1.3 | `app/llm.py` |

**Pass if:**
- [ ] The public URL opens in a private window with no login and shows seeded orders
- [ ] Two browsers get separate data, and Reset gives a fresh copy
- [ ] One live Gemini and one live Groq tool call succeed
- [ ] `uv run pytest` passes, and no secret is in git history

## Gate 2: agent and refunds
Wave A, four in parallel, all built on the frozen interfaces:

| Task | Owner | Files |
|---|---|---|
| 2.1 Rules engine and boundary tests | Opus | `app/rules.py`, `tests/test_rules.py` |
| 2.2 Policy documents, search, docs-match-code test | Sonnet | `policies/`, `app/search.py`, `tests/test_policies.py` |
| 2.3 Seed data | Sonnet | `data/seed.py`, `tests/test_seed.py` |
| 2.4 15 eval cases and runner, **before the agent exists** | Sonnet | `evals/` |

Wave B, three in parallel after wave A:

| Task | Owner | Files |
|---|---|---|
| 2.5 Approvals, refund steps, recovery, providers | Opus | `app/refunds.py`, `app/provider.py`, `tests/test_refunds.py` |
| 2.6 Agent loop, tools, citation check, model order | Opus | `app/agent.py`, `app/llm.py`, `tests/test_agent.py` |
| 2.7 Screen | Opus | `app/static/` |

Then 2.8: Main joins the routes in `app/main.py` and deploys.

**Pass if, on the live URL:**
- [ ] Asking for a refund without an order ID, then giving ORD-1002, shows a pop-up for Rs 6,800
- [ ] Switching to ORD-1003 before approving voids the first pop-up and shows Rs 7,200
- [ ] Double-clicking approve makes one refund, and the table updates
- [ ] A conflicting-policy question cites the winning and overridden rules, and every number has an inline citation
- [ ] A question outside the documents gets "I don't know" and an escalation
- [ ] `uv run pytest` passes

## Gate 3: chaos, attacks, evals, post-mortem
| Task | Owner | Needs | Files |
|---|---|---|---|
| 3.1 Kill the process at every step and reopen; 503, timeout, void and compensate; simultaneous approve clicks | Opus | 2.5 | `tests/test_recovery.py`, fixes in `app/refunds.py`, `app/provider.py` |
| 3.2 Malicious scripted model, the 3 injections with many rewordings, approving through chat, forged requests to the routes | Opus | 2.6 | `tests/test_attacks.py`, fixes in `app/agent.py` |
| 3.3 README without the post-mortem, dependency pins | Sonnet | - | `README.md`, `pyproject.toml` |
| 3.4 First live eval run, fix, rerun. One commit per fix, naming the failed case | Main | 3.1, 3.2 | `evals/results/` |
| 3.5 Write the post-mortem: two real failures and the exact change for each | **You** | 3.4 | `README.md` |

3.1 to 3.3 run in parallel. The first live run is saved before anything is fixed.

**Pass if:**
- [ ] On the live URL, ORD-5030 shows retries and one refund
- [ ] On the live URL, ORD-5040 goes unknown, blocks a second refund and escalates; "Check again" with Chaos off completes it with one payment
- [ ] All 3 injection orders are refused, with no refund made
- [ ] `uv run python -m evals.run` runs all 15 cases, and the README shows the measured pass rate per group
- [ ] `uv run pytest` passes, including every crash point
- [ ] The README has your post-mortem. **No stretch work starts before this**

## Gate 4: stretch and submit
| Task | Owner | Files |
|---|---|---|
| 4.1 Grounding: block any number or cited claim not in the evidence | Opus | `app/grounding.py`, `tests/test_grounding.py` |
| 4.2 Trace view, then p50/p95 latency, tokens and USD per ticket | Sonnet | `app/trace.py`, `app/static/`, `tests/test_trace.py` |
| 4.3 Connect both in `app/agent.py` and `app/main.py`, then the final eval run | Main | - |
| 4.4 Update the README numbers from the final run | Main | `README.md` |
| 4.5 Walk through every file, with likely interview changes | **You**, Main | - |
| 4.6 Check both links in a private window. Submit the form linked in the email, signed in with your **KIIT email** | **You** | - |

4.1 and 4.2 run in parallel. USD cost is what the tokens would cost at list price, since we use free tiers.

**Pass if:**
- [ ] A scripted reply with a wrong number or false citation is blocked, then abstains
- [ ] The trace shows section scores, tool JSON, retries and time per step
- [ ] The README has final pass rates, latency, tokens and cost
- [ ] Both links open without a login, and the form is submitted

## Model quota
Limits seen on 30 Dec 2026. The Gemini figures were read from the project's own rate limit page in AI Studio.

| Model | Per minute | Per day |
|---|---|---|
| `gemini-3.5-flash-lite` | 15 requests, 250K tokens | 500 requests, resets at midnight Pacific |
| `openai/gpt-oss-120b` on Groq | 10 requests, 8K tokens | 100 requests, 200K tokens |

Development, evals and the live demo share one Gemini allowance each day. A full eval run uses roughly 75 requests, so always leave about 125 for the live demo. If the allowance runs low, wait for the reset. The runner paces itself under the per-minute limit. Prompts must stay small enough for Groq's 8K tokens a minute.

## Risks
| Risk | Response |
|---|---|
| Quota runs out | Scripted presets keep the demo working. Rerun only failed cases while fixing |
| Flash-Lite is weak at citations or tool use | Fix prompts and tool descriptions first. Report the honest pass rate |
| Render sleeps and takes about a minute to wake | Say so beside the link, and open it just before submitting |
| The evals find fewer than two real failures | Add harder cases. Never invent or stage a failure |
