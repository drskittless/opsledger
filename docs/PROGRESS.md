# Progress

**Now:** every Gate 1 pass check has been run and passed. Waiting for the author's approval to start Gate 2.

- Live: https://opsledger-8toq.onrender.com
- Repo: https://github.com/drskittless/opsledger

## Done
- Plan approved on 30 Dec 2026. Wave 0 passed.
- 1.1 Interfaces frozen: `app/schema.sql`, `app/models.py`, typed stubs, SPEC section 9.
- 1.2 Skeleton app with visitor sandboxes, Reset, the Chaos switch and 3 sample orders.
- 1.3 and 1.4 Keys created, Render connected.
- 1.5 One OpenAI-style client handles multi-step tool calls on both providers, and a conversation can move between them in either direction.
- Gemini free limits confirmed in AI Studio and recorded in PLAN, "Model quota".

## Gate 1 checks
| Check | Result |
|---|---|
| Public URL opens with no login and shows seeded orders | Pass |
| Two browsers get separate data, Reset gives a fresh copy | Pass, on the public URL |
| One live Gemini and one live Groq tool call | Pass, from the author's machine (`uv run python -m app.llm`) |
| `uv run pytest` passes, no secret in git history | Pass, 35 tests |

## Known problems
- Render ignores pushes although Auto-Deploy is on (3 pushes tested). Manual deploys work. Likely cause, not confirmed: Render was given the public repo address without access through its GitHub app. After each push, compare `commit` in `/healthz` with `git log`.
- For task 2.6: Groq writes order IDs with a non-breaking hyphen (U+2011) and uses other special spaces. Normalise these before checking citations, or correct replies will fail.
- For task 2.6: Gemini took 2 to 6 seconds per call, so a multi-step reply needs a visible "working" state (2.7).

## Next step
After approval: Gate 2, wave A (PLAN tasks 2.1 to 2.4, in parallel).
