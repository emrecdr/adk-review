---
name: simplify
description: One cleanup pass over a branch's diff before it merges - reuse, simplification, efficiency and altitude - leaving what the code does as it was; step 1 of the owner's finishing rule. Use once per branch, before the code-review skill.
---

# Simplify a branch, once

<!-- shared word for word by codegraph, adk-spec and adk-review, front matter and title too; changed only together -->
Run it once per branch, over all of the branch's tasks, on `git diff main...HEAD` and any changes not yet committed.
Never while any feature or request the owner asked for is still in progress: only once every one is implemented, in
`develop` and ready to deploy, or when the owner clearly approves or asks to deploy what `develop` holds now. Once
running, it stops for a change request only if it has just started, and the owner is told; one that has run a while or
is near its end keeps running while the agent asks the owner whether to stop it, saying how long it has run, how far it
has got, what stopping would lose, and what it recommends. It is no bug hunt, which is `.github/skills/code-review`:
every change it makes leaves what the code does as it was.

Step 1 of the owner's rule, which `.github/skills/code-review` holds word for word, for an agent without Claude
Code's `/simplify`.

## How the pass runs

- **Four angles:**
  - **Reuse:** new code that does what a helper already does; name the helper to call instead.
  - **Simplification:** state that can be derived, copy and paste with a slight change, deep nesting, dead code (grep
    every caller), a convoluted condition, a docstring that restates the code; name the simpler form.
  - **Efficiency:** work repeated for every item that a cache or one pass would do once, anything that grows with the
    square of its input; measure before calling it costly.
  - **Altitude:** a special case laid over shared machinery where one rule at the right depth would serve; two places
    that decide one question, which drift apart.
- **Apply** each finding that holds up. Skip one that would change behaviour (it is the code review's) or reach well
  outside the diff, and say so.
- **Prove nothing moved** with this repository's proof below. One pass only. Report what was applied, what was
  skipped, and why.
- **Never** run a command that calls a model or spends the owner's quota without the owner's word, nor one this
  repository's limits forbid; each repository lists those commands in its own section.
<!-- end shared -->

## This repository

### Helpers to reuse

In `core/text.py`: `cut_at` (a cap that names its cut), `squash`, `lines_of`; in `core/findings.py` `at_or_above` and
`RANK`; in `core/secrets.py` `scrub`; in `core/paths.py` `matches`; in `core/blast.py` `parse`; for a rule,
`judge/rule_helpers/` alone: `listed`, `fix_of`, `try_rule`, `lines_hit`; in `deliver/report.py` `one_line`, `inert`,
`code_span`, `safe_line`, `safe_code`.

### What a cleanup keeps

- The layering `core` -> `collect` -> `judge` -> `deliver`, imports pointing one way; a rule imports
  `judge/rule_helpers/` alone; `core/`, the checks and the helpers import no `os`, `subprocess`, `urllib`, `google`
  or `litellm`.
- Every sentence the package prints in ASD-STE100: at most 20 words, one command, no `;` joining two.
- Every string a model reads capped, its cut named, never inside a credential; nothing ever written into the
  repository under review; git read-only, by its full path, in `_environment`.
- McCabe complexity at most 10, lines of 120, Python 3.14 syntax such as `except A, B:`.
- Windows, macOS and Linux alike: `encoding=` on every `subprocess.run` that decodes, `newline="\n"` for a file a
  shell or git reads.

### Proof that nothing moved

```bash
uv run ruff check . && uv run ruff format --check . && uv run pyrefly check && uv run pytest -q
```

After a change to `collect/change.py` or `core/blast.py`, also run `scripts/codegraph_crosscheck.py` over real code.
A cost is measured on the demo (`scripts/make_demo_repo.py`) and on a large real repository before it is called one.

### Limits

- No command that calls a model without the owner's word: `adk web`, `adk run`, a profile that names a guideline,
  `--check guideline.<name>` and the `live:` scripts. The proof above calls none.
- Never read, print or quote `.env`, a key, or the Copilot token or its folder; never run `adk-review-login`.
