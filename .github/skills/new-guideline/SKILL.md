---
name: new-guideline
description: Make the reviewer judge a new concern with a model — one file in adk_review/judge/guidelines/ (an id, a title, a role, a thinking budget) — and bring the tests and the docs along; the catalog, the fan-out, the chat verdict's sections and the report follow from the file. Use when asked to make the reviewer judge something new, such as documentation or performance, that needs judgement rather than a pattern.
---

# Add a guideline to the reviewer

A concern a model judges is a guideline, a file of its own in `adk_review/judge/guidelines/`. Nothing else names it:
the catalog finds the file, and the fan-out, its state key, the chat verdict's sections, the report and its
`guideline.<name>` check id follow from it.

1. Copy the template under "Write a guideline" in `README.md` to a file in `adk_review/judge/guidelines/` named after
   the guideline: a lowercase id, a title of a few words, a role of one or two sentences that starts "You judge", and a
   thinking budget, which Copilot ignores; and `cleanup = True` if its findings change how code reads and never what it
   does, as `complexity`'s do, so the hand-off lists them as tidies, and one it rates major or above as a defect; and
   `models = Models(copilot=..., gemini=...)` if it needs a model of its own; `reads_work_items = True` if it judges the
   change against the work items `--work-items` gives, and `most_severe` to cap its findings, as `requirements` does at
   a major. `checklist = True` makes a checklist, as `intent` is, which labels claims and reports no finding; one
   guideline alone may set it, so a new guideline that finds defects leaves it unset. Its id is never `verifier` or
   `fallback`, roles of the reviewer's own.
2. Profiles in `adk_review/config.toml`: `full` runs it at once, through the group `guidelines`; add
   `guideline.<name>` to `default` to run it in every review, and to `simplify` or `code-review` where it belongs to
   that pass. `rules-only` runs no guideline and stays as it is.
3. Tests: `tests/test_reviewer.py`, `tests/test_engine.py`, `tests/test_rules.py`, `tests/test_command.py` and
   `tests/test_catalog.py` count the guidelines in places; run them, and extend each assertion the new one breaks rather
   than loosening it.
4. Docs: `GUIDE.md`'s check table is held to `--list-checks`, so the docs test names what to add; a case-insensitive
   search for `correctness` finds each other place that names them all, and one for `three calls` the places that
   count each profile's calls: `full`'s grows with every guideline, and `default`'s, `simplify`'s or `code-review`'s
   only with one that joins it.
   Update each, except a measured number, which is history.
5. Run the whole suite, the lint and the type check. Measure the guideline live only when asked —
   `uv run python scripts/measure.py --runs 5` calls a provider, and `scripts/labelled_set.py --check guideline.<name>`
   measures the guideline alone, on the branches `--branch` names and the clean ones, so each defect it is credited with
   is its own; `--profile NAME` measures it among a profile's others, naming which guideline found each defect. A
   second table counts each guideline's false findings on each clean branch at every severity, run by run, those
   flagged possibly already done apart: weigh a change against the spread between runs, never one run. Each script
   counts a run apart where it wrote no report or a guideline could not look, `1 of 2, 1 not read`: such a run is no
   miss, and a share over few runs read says little, so run it again.
