# Hard rules

<!--
Rules that must never break. Only a human changes this file.
Start with three to five. A preference is not a hard rule.
Other texts call them invariants.
"Enforced by" names a file in backticks, and that file must contain the ID. If no check is possible, write: review - who checks it, and when.
Never delete an entry. Add "- Status: retired, REASON" to it.

Example:
  RULE-001: Webhooks are idempotent
  - Rule: A repeated webhook MUST change nothing.
  - Why: The payment provider sends duplicates. See docs/project-records/incidents/2026-03-02-double-refund.md.
  - Enforced by: `tests/test_webhook.py`
Write the ID line as a level-two heading.
-->

## RULE-001: Imports point one way
- Rule: A group MUST import only itself and the groups before it: `core`, `collect`, `judge`, `deliver`. `core` and the checks MUST NOT use a model, a process or a network.
- Why: The core must run without a model, a process or a network, so its rules can be tested alone.
- Enforced by: `tests/test_layering.py`

## RULE-002: A private key is shown to no model and no report
- Rule: A text or a changed file that holds a private key MUST be withheld whole. A report names the file and the line, never the key.
- Why: Hiding only a part of a key sent the other lines to the hand-off and to a model.
- Enforced by: `tests/test_command.py`, `tests/test_reviewer.py`

## RULE-003: Every change works on Windows, macOS and Linux
- Rule: Lint, the type check and the full test suite MUST pass on each of them.
- Why: The owner's rule. Paths, line endings, signals and shells differ between them.
- Enforced by: `.github/workflows/ci.yml`

## RULE-004: The reviewed repository is only read
- Rule: A review MUST NOT write into the reviewed repository, and MUST NOT run its code.
- Why: A branch or a prepared repository can hold hostile code, and a review runs beside provider keys.
- Enforced by: `tests/test_command.py`, `tests/test_git_tools.py`

## RULE-005: A model never decides whether a build passes
- Rule: Code MUST decide the verdict and the exit code. A model gives findings, never the verdict.
- Why: The reviewed branch can hold text that tells a model to approve.
- Enforced by: `tests/test_reviewer.py`

## RULE-006: Copilot and Gemini are supported, on Windows and macOS
- Rule: Every change MUST work with Copilot and with Gemini, on Windows and on macOS. Copilot on Windows comes first.
- Why: The owner's rule. The reason for the order is not recorded.
- Enforced by: `tests/test_engine.py`, `.github/workflows/ci.yml`
