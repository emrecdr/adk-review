---
title: "Stay on Google ADK; do not move to Microsoft Agent Framework"
status: accepted
date: 2026-12-22
applies_to:
  - "adk_review/judge/**"
  - "pyproject.toml"
rejected:
  - "Microsoft Agent Framework (MAF) - its only Copilot path has no temperature setting, and its Gemini package is beta"
revisit_when: "MAF's Copilot path takes a temperature on a supported SDK, and agent-framework-gemini leaves beta"
supersedes: []
superseded_by:
---

## Context

On 2026-12-18 the owner asked whether Microsoft Agent Framework fits this project better than Google ADK. Two outside reports and two research passes compared them. Each key claim was checked on PyPI or in the published wheels that day.

The judging agents must run at temperature zero, and Copilot is the default arm. See `CLAUDE.md`, section "Architecture", item "Providers".

## Decision

Stay on Google ADK. The owner's words, in a Claude Code session on 2026-12-18: "yess stay on adk". No code changed.

## Alternatives

Microsoft Agent Framework, considered only. Facts checked on 2026-12-18:
- Its only Copilot path, `agent-framework-github-copilot` 2.2.2, drives the Copilot CLI runtime. Neither it nor `github-copilot-sdk` 1.0.35 has a temperature setting: the wheels were searched.
- PyPI marks `github-copilot-sdk` as deprecated and alpha.
- `agent-framework-gemini` is beta (1.0.0b261112).
- No MAF file on PyPI had a provenance attestation. `google-adk` has one from 2.15.0.
- `agent-framework` 1.26.1 and 1.26.2 were credential stealers (17 Nov 2026).
- A move would rewrite the ADK modules in `adk_review/judge/` and the fake model behind the engine's offline tests.

## Consequences

The reviewer keeps ADK's run-wide plugins, its model registry for the offline fake model, and LiteLLM for Copilot. It also keeps ADK's limits: ADK caps LiteLLM below 1.106.3, and ADK's own CI runs on Linux alone. No file the reviewer uses changed between ADK 2.16.1 and 2.17.1.
