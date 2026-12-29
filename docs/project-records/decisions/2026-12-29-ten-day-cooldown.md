---
title: "A dependency release is taken ten days after it is published"
status: accepted
date: 2026-12-29
applies_to:
  - "pyproject.toml"
  - "uv.lock"
  - ".github/dependabot.yml"
rejected:
  - "Three days, the wait until now - the owner asked for ten; the reason is not recorded"
  - "Take a release the day it is published - LiteLLM 1.82.7 and 1.82.8 shipped a credential stealer on PyPI for 2 h 32 min"
revisit_when: "The package registry no longer advises a cooldown beside the lock"
supersedes:
  - "2026-12-22-three-day-cooldown"
superseded_by:
---

## Context

LiteLLM 1.82.7 and 1.82.8 shipped a credential stealer on PyPI for 2 h 32 min, and LiteLLM 1.107.0, on PyPI under two hours, was another (commit 8b8c5f5). The registry's own advice after the first was a cooldown beside the lock. The wait was three days until the owner asked for ten on 2026-12-29. Every package the lock held that day was ten days old or more, so the change moved none.

## Decision

`[tool.uv]` takes a release only ten days after it is published, `exclude-newer = "P10D"`. Dependabot waits the same ten days, no package skips the wait, and each `uv tool install` command of the guides and the `Makefile` names the same span. `tests/test_copilot.py` holds all of them to it. Where the owner makes an exception, the comment names it, with when it lapses.

## Alternatives

Three days, tried: it kept LiteLLM 1.107.0 out of the lock (commit 8b8c5f5). The owner chose a longer wait, and the reason is not recorded.

Take each release the day it is published, considered only: the reason is the Context.

## Consequences

A release that is bad and found late has a week more to be found. A fix arrives ten days late, a security fix too. An exception for one package takes it sooner, `exclude-newer-package`, as the owner gave ruff 0.17.6 (commit 96c41d7). A pin on a release younger than ten days stops `uv lock`, and uv names the package and the date. We were wrong if such exceptions become a habit.
