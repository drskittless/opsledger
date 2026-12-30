# Progress

**Now:** Gate 1 is built and tested locally. It needs the author's keys and Render account to finish.

## Done
- Plan approved on 30 Dec 2026.
- Wave 0: all pass checks run and passed. Public repo: https://github.com/drskittless/opsledger
- 1.1 Interfaces frozen: `app/schema.sql`, `app/models.py`, typed stubs, SPEC section 9.
- 1.2 Skeleton app with visitor sandboxes, Reset, the Chaos switch and 3 sample orders.
- `render.yaml` written. Its build and start commands work from a clean clone of the public repo.
- `app/llm.py` written with a two-step tool check. **Not yet run against either provider.**

## Gate 1 checks
| Check | State |
|---|---|
| Public URL opens with no login and shows seeded orders | Waiting for Render |
| Two browsers get separate data, Reset gives a fresh copy | Passes locally, not yet on the public URL |
| One live Gemini and one live Groq tool call | Waiting for keys |
| `uv run pytest` passes, no secret in git history | Passes (29 tests) |

## Known problems
- Gemini's free limits come from developer reports. The author is asked to read the real ones in AI Studio.
- Gemini is reported to reject a second tool call unless the first reply is sent back with its `extra_content` field. `app/llm.py` does this, untested until the keys exist.

## Next step
Author: PLAN task 1.3. Then Main: 1.4 and 1.5, the live checks, and stop for Gate 1 approval.
