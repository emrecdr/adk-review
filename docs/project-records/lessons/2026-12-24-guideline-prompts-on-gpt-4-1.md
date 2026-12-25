---
title: "gpt-4.1 misses the subtle defects of a change, and a better prompt is not enough"
status: active
date: 2026-12-24
applies_to:
  - "adk_review/judge/guidelines/*.py"
  - "adk_review/judge/agents.py"
rule: "Do not reword a guideline to make gpt-4.1 find subtle defects; write a rule by code, or first repeat the test below on another model"
revisit_by: 2027-06-22
---

## What happened

Two live tests on Copilot, `gpt-4.1`, over nine real major defects that our own reviews had found in this project.

1. The review as shipped, `--check guideline.correctness` with the verifier, one run of each change: it named 0 of 9.
   It kept 16 findings over 14 changes, and none was a real problem. Eight of the changes held the nine defects, and
   five were healthy. The last was chosen by mistake: its line got its defect only with a later commit.
2. A test of the ceiling, 18 calls. Each call held one function or a few, the one rule the defect breaks and the facts
   it needs. It was asked of the faulty code and of the fixed code. The model saw 6 of 9 defects. It called 3 of the 9
   fixed versions broken.

The bar was set before the second test: at least 6 seen, and at most 2 wrong. It was missed by one. Each version was
then run on the input that decides its rule: all nine faulty ones break it, and all nine fixed ones keep it.

The defects stand in these commits: 120fd08, c4b492c (two), cc9031b, 78db1d7, 7939239, fb4b3f2, 7575b92 and ac5eca0.

## Why

The second test gave the model both the rule and the few functions that matter. Which of the two helped is unknown. A
review has neither: each rule was written with its defect known. Even so, the model misread a third of the healthy code.
A review asks many such questions of healthy code, so its false findings would likely outnumber the real ones. The
deeper cause is unknown.

Limits: one run of each, nine defects, one project, whose code is dense.

## Can a machine catch it?

No. Where code can decide a rule, write that rule in `adk_review/judge/rules/`: it needs no model.
