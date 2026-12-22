---
title: "A guideline writes corrected code for a blocker or a major only; the verifier's call drafts the rest"
status: accepted
date: 2026-12-22
applies_to:
  - "adk_review/judge/agents.py"
  - "adk_review/judge/verify.py"
rejected:
  - "Code for every finding from the guideline - gpt-4.1 reported a quarter fewer findings, a third fewer at major"
  - "Code for any finding a few lines fix - minors fell from 3 and 4 to 1 and 1, with no benefit shown"
  - "A separate code step after the guidelines - folded into the verifier's call in 2.0.0"
revisit_when: "A live measurement shows a guideline asked for code on every finding reports as many findings as one that is not"
supersedes: []
superseded_by:
---

## Context

The comment, the hand-off and the JSON show corrected code for a finding. A guideline that writes the code itself spends its answer on it.

## Decision

A guideline gives corrected code for a blocker or a major alone. The verifier's call drafts the code of every other finding that has none, a rule's and a minor's too. Since 2.0.0 this is the same call that checks the finding (commit 6d0352c). See `CLAUDE.md`, section "Architecture", the paragraph on evidence.

## Alternatives

Code for every finding from the guideline, tried. Measured on Copilot's gpt-4.1: a quarter fewer findings, a third fewer at major (commit 59667ac, 2026-12-03).

Code for any finding that a few lines fix, tried. Measured live on gpt-4.1, two reviews of the demo branch on each side: no minor got code, and minors fell from 3 and 4 to 1 and 1 (commit 0beeb96, 2026-12-02).

A separate code step after the guidelines, tried from 59667ac. Release 2.0.0 removed it, with `--fixer-model`, and the verifier writes the short fix in its own call (commit 6d0352c). The reason for folding it in is not recorded beyond that commit.

## Consequences

Guidelines keep their recall. A minor's code comes from a second model that never saw the finding's own code. Under `--no-verify` the verifier's call does not run, so a finding with no code keeps none.
