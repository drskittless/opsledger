# evals/results/: saved runs

**Belongs here:** one file per eval run, written only by `evals/run.py`.

**Rules for this folder**
- Never edit, rename or delete a run, including failed ones. They are the evidence for the README.
- Each run records its mode, model, commit and time.
- No keys, cookies or headers in a result.

**Read:** SPEC 10 (evals).

**Check:** `git log --diff-filter=MDR --oneline -- "evals/results/*.json"` prints nothing.
