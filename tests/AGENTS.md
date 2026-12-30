# tests/: pytest

**Belongs here:** one `test_*.py` per module or concern, as named in PLAN, plus `conftest.py`.

**Rules for this folder**
- No network and no live model calls. Use the scripted model.
- Each test gets its own temporary database. Never touch `var/`.
- Never weaken a constraint or a rule to make a test pass. Fix the code, or report that the spec is wrong.
- Test results a user would notice: amounts, states, payment counts, citations.
- Edit only the test file your task owns.

**Read:** the SPEC section for the module you are testing.

**Check:** `uv run pytest`
