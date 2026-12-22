---
title: "The terminal front end is a uv workspace member of its own, never part of the reviewer's package"
status: accepted
date: 2026-12-22
applies_to:
  - "tui/**"
  - "pyproject.toml"
rejected:
  - "Front end inside the reviewer's package as an extra - every install, a pipeline's too, held its code and Textual"
revisit_when: "Pipelines that run the reviewer need the front end's code too"
supersedes: []
superseded_by:
---

## Context

The terminal front end began inside the reviewer's package as `adk_review/tui/`, with Textual as an extra (commit 3a2eb3b, 2026-11-18). The reviewer also runs in pipelines.

## Decision

On 2026-11-18 the owner asked to move it: "it is no part of the reviewer, but a front end that runs on it" (commit cf1d8d3). It is the workspace member `tui/`, with its own project file. It imports `adk_review` as any user would, and Textual is its own dependency. One lock holds both. See `CLAUDE.md`, section "Architecture", item "Front end".

## Alternatives

Inside the reviewer's package, tried from 3a2eb3b. Every install of the reviewer, a pipeline's among them, held its code and put `adk-review-tui` on `PATH` (cf1d8d3).

## Consequences

Measured in cf1d8d3: `uv sync --locked` installs no Textual and no front end, and `--all-packages` installs both. CI and `make sync` sync `--all-packages`, so the suite and the type check read the screen. Both packages move to one version at each release.
