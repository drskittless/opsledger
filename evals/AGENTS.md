# evals/: measuring the agent

**Belongs here:** the 15 cases, the runner, and `results/`.

**Rules for this folder**
- Check database state, citations and exact amounts. Never check wording.
- Each case gets a fresh sandbox through `app/sandbox.py`.
- Live mode names one model and never falls back.
- `--scripted` tests the system, not the model. Never report it as the agent's pass rate.
- Don't loosen a case to make it pass. If a case is wrong, say so in the commit that corrects it.
- Stay under the per-minute limits in PLAN, "Model quota".

**Read:** SPEC 10 (evals) and SPEC 5 (expected results per order).

**Check:** `uv run python -m evals.run --scripted`
