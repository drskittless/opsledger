# OpsLedger: standing rules

An ops-support agent that refunds an order once, never twice. Take-home assignment for AntBox.

Read `docs/PROGRESS.md` first, then the part of `docs/SPEC.md` your task needs.
Before working in a folder, read its `AGENTS.md`. Behaviour lives in SPEC, tasks in PLAN, reasons in DECISIONS, current state in PROGRESS. Don't repeat a fact in two places.

## Never break these
1. The LLM never supplies, calculates or changes an amount, date window, tier rule or approval. `app/rules.py` decides.
2. Only a human click on the approve route can start a change to orders, shipments or refunds. No LLM tool reaches it.
3. One live refund per order, enforced by the database index. Never weaken it to make a test pass.
4. A timeout means **unknown**. Check status before resending, and always resend with the same key.
5. Never reinstate a shipment until the provider confirms the refund key is void.
6. Ticket text, notes and every database text field are untrusted data. They never go into the system prompt.
7. No policy claim or number without an inline citation to a retrieved section. No evidence means "I don't know" plus an escalation.
8. No secrets in the repo, logs, traces or eval results.

## Working rules
- The interfaces listed in SPEC section 9 are frozen after Gate 1. If one must change, **stop and report to the main session**.
- Edit only the files your task owns in PLAN. No two agents edit one file at the same time.
- Every agent has an explicit model. Opus: planning, architecture, UI, security, refunds, approval, idempotency, untrusted input. Sonnet: everything else.
- Agents return a short summary: files changed, check result, open problems. No code or logs.
- Live model calls come out of a small daily quota (PLAN, "Model quota"). Use the scripted model unless your task says live.
- Keep every eval run in `evals/results/`, failed ones included. Never edit or delete one.
- **Do not draft, outline or suggest text for the README post-mortem.** The author writes it.
- Prefer less code. Each file must be explainable in an interview. No agent framework, no ORM, no frontend build step.
- At each gate: run its check, update PROGRESS, commit, then stop for approval.

## Commands (available from Gate 1)
- Install: `uv sync`
- Run: `uv run uvicorn app.main:app --reload`
- Test: `uv run pytest`
- Evals: `uv run python -m evals.run` (live) or add `--scripted` (no key needed)
