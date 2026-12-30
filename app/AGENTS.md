# app/: the backend

One FastAPI process. File-by-file jobs: SPEC section 2. Signatures and routes: SPEC section 9.

**Belongs here:** the files listed in SPEC section 2, nothing else. One job per file.

**Rules for this folder**
- `schema.sql`, `models.py` and the SPEC section 9 signatures are frozen after Gate 1. If one must change, stop and report.
- `rules.py` is pure: no database, no LLM, no clock. It is the only place amounts and dates are worked out.
- Only `refunds.py` changes orders, shipments or refunds, and only from the approve or "Check again" routes, or recovery.
- Only `provider.py` touches `provider_payments`, on its own connection.
- Money is integer paise. Never use a float for money.
- Database text reaches the model only inside an `untrusted` field.
- Never log keys, cookies or request headers.

**Read:** SPEC 3 (sandboxes), 4 (rules), 5 (data), 6 (refunds), 7 (agent), as your task needs.

**Check:** `uv run pytest`
