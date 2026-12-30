# data/: the seed builder

**Belongs here:** `seed.py`, which builds `seed.db`. The database file is generated and never committed.

**Rules for this folder**
- Same output every time: no real clock and no unseeded randomness.
- The fixed orders in SPEC section 5 must match that table exactly. Tests, evals and presets depend on them.
- Every person, address and email is invented. Emails use `example.com`.
- Injection text goes in the note fields only, exactly where SPEC section 5 says.
- Use the tables in `app/schema.sql` as they are.

**Read:** SPEC 5 (data) and SPEC 4 (rules, for choosing realistic dates).

**Check:** `uv run pytest tests/test_seed.py`
