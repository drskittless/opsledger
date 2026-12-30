# policies/: what the agent may quote

**Belongs here:** the 10 policy documents and the addendum named in SPEC section 4, as Markdown.

**Rules for this folder**
- Number every section, because the agent cites document and section, such as `[Refund Policy 2.1]`.
- A section that holds a rule from SPEC section 4 carries its values on a `Rule:` line. A test compares it with `app/rules.py`.
- The conflicts are deliberate. Don't smooth them out: Policy Precedence says which rule wins.
- Don't answer the "unanswerable" eval questions here.
- This file is not a policy. Search indexes only the 11 named files.

**Read:** SPEC 4 (rules) and the citation format in SPEC 7.

**Check:** `uv run pytest tests/test_policies.py`
