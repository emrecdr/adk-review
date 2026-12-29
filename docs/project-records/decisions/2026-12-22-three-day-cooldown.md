---
title: "A dependency release is taken three days after it is published"
status: superseded
date: 2026-12-22
applies_to:
  - "pyproject.toml"
  - "uv.lock"
  - ".github/dependabot.yml"
rejected:
  - "Take a release the day it is published - LiteLLM 1.82.7 and 1.82.8 shipped a credential stealer on PyPI for 2 h 32 min"
revisit_when: "The package registry no longer advises a cooldown beside the lock"
supersedes: []
superseded_by: 2026-12-29-ten-day-cooldown
---

## Context

LiteLLM 1.82.7 and 1.82.8 shipped a credential stealer on PyPI for 2 h 32 min. The registry's own advice after it was a cooldown beside the lock. Source: the comment above `exclude-newer` in `pyproject.toml`. LiteLLM 1.107.0, on PyPI under two hours, was another stealer (commit 8b8c5f5, 2026-10-25).

## Decision

`[tool.uv]` takes a release only three days after it is published, `exclude-newer = "P3D"`. Dependabot waits the same three days, and no package skips the wait. Where the owner makes an exception, the comment names it, with when it lapses. See `CLAUDE.md`, section "Commands", on `exclude-newer`.

## Alternatives

Take each release the day it is published, considered only: the reason is the Context. The exact pin and the three-day wait kept LiteLLM 1.107.0 out of the lock (commit 8b8c5f5).

## Consequences

A fix arrives three days late. One exception shows how to take one sooner: ruff 0.17.6, on the owner's word (commit 96c41d7), and its line removed once it lapsed (commit 1ce010c). LiteLLM is also held below 1.106.3, and `.github/dependabot.yml` says when to lift that hold.
