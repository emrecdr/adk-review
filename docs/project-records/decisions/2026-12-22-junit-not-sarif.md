---
title: "Pipelines read a review as JUnit XML, not SARIF"
status: accepted
date: 2026-12-22
applies_to:
  - "adk_review/deliver/junit.py"
rejected:
  - "SARIF - the tools that show it are paid for on private repositories"
revisit_when: "A pipeline host the owner uses shows SARIF results on a private repository at no extra cost"
supersedes: []
superseded_by:
---

## Context

On 2026-11-24 a code review of `main` found that, in a pipeline and in the hooks, a finding below the `--fail-on` bar showed only in a log (commit 98017c1). The product discovery of that day listed both JUnit and SARIF as options.

## Decision

`--junit FILE` writes the review as JUnit XML, which a pipeline's test tab reads with no add-on: Azure Pipelines and GitLab. Each kept finding is a failed test, and a check that could not look is an error. The exit code still decides the build. Commit 98017c1 says it was chosen over SARIF. See `GUIDE.md` for the flag.

## Alternatives

SARIF, considered only. Commit 98017c1: chosen over SARIF, "whose readers are paid for on private repositories".

An outside audit proposed `--sarif` again on 2026-12-18. It was declined for the same reason, in a Claude Code session.

## Consequences

A finding has a history in the test tab, keyed by its fingerprint. A review does not show in a code-scanning or security tab.
