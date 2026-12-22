## What changed, and what was learned

## Checks

- [ ] `uv run ruff check . && uv run ruff format --check .`, `uv run pyrefly check` and `uv run pytest -q` pass locally
- [ ] `GUIDE.md` and `README.md` say what the code does: a new flag, check, JSON field or limit is in the guide
- [ ] Imports point one way, `core` → `collect` → `judge` → `deliver`, and a check is one file of its own
- [ ] Works on both arms, Copilot and Gemini: nothing outside `adk_review/judge/config.py` builds a provider's model
- [ ] No date and no count of the repository's state added to the docs; nothing reads or prints `.env`

## Decisions

<!--
Small choices go here, one pair of lines for each. The squash merge keeps them in the git history.
Decision: retry webhooks five times
Rejected: endless retry - one bad payload blocked the queue

No decision in this change? Write one line:
Docs-Impact: none, patch release of a dependency

Hard to reverse, or crosses modules? Add a file with the record-decision skill and link it here.
-->
