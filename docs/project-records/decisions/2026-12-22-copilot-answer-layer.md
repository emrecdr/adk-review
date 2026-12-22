---
title: "Every Copilot reply passes one answer layer that reads any form and asks again once"
status: accepted
date: 2026-12-22
applies_to:
  - "adk_review/judge/config.py"
rejected:
  - "response_format for every model - Copilot passed it on unenforced, and Claude does not take it"
  - "A forced tool call for Claude - Copilot's thinking Claude models answered 400"
  - "One schema form for every model - ADK already makes GPT's schema strict, and google-genai inlines Gemini's"
  - "Copilot's model list as the structured-output check - it says Claude takes structured output, which failed"
revisit_when: "Copilot enforces a JSON schema for every model it serves, so each reply fits as it comes"
supersedes: []
superseded_by:
---

## Context

In December 2026 three releases in a row each failed on one Claude model's habit on Copilot. The owner reported each one from their own seat:
- `response_format` gave "Field required" and "Invalid JSON" (commit 70d449d).
- A forced tool call gave a 400: "tool_choice type 'tool' and 'any' are not supported for this model" (commit 0d0a33a).
- With the tool offered, five guidelines on Sonnet still failed with "Field required at findings.0.file" (commit 7e60dac).

## Decision

The owner asked for one layer, "as Instructor and PydanticAI do it" (commit ac5eca0, 2026-12-08). Every Copilot reply passes it, in Copilot's model wrapper. It reads the answer whatever its form, and never renames a field. A reply that still misfits is asked for once more, with the schema's own refusal. Gemini holds its answer to the schema as it writes, so it needs none. See `CLAUDE.md`, section "Architecture", item "Providers".

## Alternatives

`response_format` for every model, tried: Claude wrote a shape of its own (70d449d).

A forced tool call for Claude, tried: a 400 on each call (0d0a33a). Claude is now offered the tool, never forced.

One schema form for every model, considered only, and dropped (ac5eca0).

Copilot's model list as the check, considered only: it says Claude takes structured output, and that failed (70d449d).

## Consequences

A misfit costs one more billed call. The second call can pass `--max-tokens` by that one call, and `GUIDE.md` names this limit. When it was built, no Claude model was available on the seat, so it was not measured live then (ac5eca0).
