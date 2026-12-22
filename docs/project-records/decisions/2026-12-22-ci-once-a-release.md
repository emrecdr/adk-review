---
title: "CI runs once a release, never on a feature's push"
status: accepted
date: 2026-12-22
applies_to:
  - ".github/workflows/ci.yml"
  - "azure-pipelines.yml"
rejected:
  - "CI on every push to develop - in 2.0.0, three runs of about 25 minutes each were waited on, then main ran the same commit"
revisit_when: "A CI run on the three systems takes a few minutes, not about 25"
supersedes: []
superseded_by:
---

## Context

CI runs lint, the type check and the suite on Windows, Linux and macOS. In release 2.0.0, `develop` was pushed three times, and each run of about 25 minutes was waited on. Then `main` ran the same commit again (commit 628fd93).

## Decision

The owner asked on 2026-12-04 to run CI only for a release (commit 628fd93). `ci.yml` runs on `main`, on a pull request to it, and when asked on `develop`. `azure-pipelines.yml` runs on `main`. A push to `develop` or a feature branch starts nothing. A merge to `main` still needs a green run, from the one run asked on `develop`. See `CLAUDE.md`, section "Finishing a branch", and the conventions on `.github/workflows/ci.yml`.

## Alternatives

CI on every push to `develop`, tried until 2.0.0. The cost is in the Context.

## Consequences

A release waits for one run, not several. A failure that only one system shows is found at release time, not when the feature joins `develop`. Dependabot's pull requests to `main` still run CI.

## Updates

- 2026-12-22: A push to `develop` now starts the short check of the project records, `project-records.yml`. `ci.yml` and `azure-pipelines.yml` still do not run there.
