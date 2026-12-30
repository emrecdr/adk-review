---
name: code-review
description: Review a branch before it merges, in rounds by validated majors as the owner's finishing rule asks - each finding reproduced before it is fixed, given a severity, and fixed or declined with its reason. Use on a branch, a pull request or a diff of this repository.
---

# Review a branch

<!-- shared word for word by codegraph, adk-spec and adk-review, front matter and title too; changed only together -->
Report each defect that you cannot rule out, with the input or the state that would show it; its severity says how much
it matters. Say whether you reproduced it, and how.

## The owner's rule

The owner's rule. `main` is production; `develop` gathers the work. Each approved task is built on its own feature
branch cut from `develop`, in its own worktree where several run at once, and joins `develop` with no gate, CI run,
simplify pass or review of its own: they run once, over `develop`. Every approved task, done or in progress, releases
together. A task approved while `develop` is open joins it, and a release in flight waits for it. The release waits for
each approved task still in progress or unable to join yet (it conflicts, or waits on another repository), unless the
owner explicitly approves releasing the rest apart: the agent asks, and says why. A task not approved yet stays on its
branch. Steps 1–5 never start while any feature or request the owner asked for is still in progress: the owner sees no
simplify pass and no code review until every one is implemented, in `develop` and ready to deploy, unless the owner
clearly approves or asks to deploy what `develop` holds now. A simplify pass or a code review already running is
valuable and costly: where a change request means stopping it under this rule, the agent first checks how far it has
got. One just started stops, and the owner is told; one that has run a while or is near its end keeps running while the
agent asks the owner whether to stop it, saying how long it has run, how far it has got, what stopping would lose, and
what it recommends. Then, before `develop` merges into `main` and before calling the work finished:

1. **Simplify, once.** Run `/simplify --fix` on the branch's diff. Apply what holds up. One pass only.
2. **Review round 1.** Run `/code-review xhigh --include-nits --include-pre-existing` on the branch, from the commit
   the last review round ran on, so that what an earlier release changed after its last round is read too. Only round 1
   runs at `xhigh`.
3. **Validate every finding before fixing it.** Reproduce it with a probe or a test that fails first. A finding that
   does not reproduce is reported, never fixed.
4. **Fix every valid finding.** Use the smallest sound fix. Where a fix would be large and the case is rare, a
   sentence in the guide that names the limit may be the fix. Name each declined finding with its reason. Before fixing
   a finding, look for the same defect elsewhere in the branch's change, and fix every case that reproduces at once.
   Where a fix changes what the code accepts or finds, run the code before the fix and the code after it over the same
   inputs, made-up ones among them, and explain each difference. Where two rounds in a row find a major in the same
   place, stop before patching it again: use a simpler design, take the code out or name the limit, and patch only
   where none of these fits, saying why.
5. **More rounds only for majors** (a major is a real defect at major severity or above):
   - **Round 2** runs only if round 1 found at least one major, with `/code-review high`.
   - **Round 3** runs only if round 2 found **two or more** majors, with `/code-review high`.
   - Otherwise, fix every valid finding of the last round and finish there.
   - **Round 4, then round 5,** run only where the round before found a major that the previous round's own fixes
     caused: code review alone, with `/code-review high`, over those fixes alone.
   - **Never run a sixth round.**
   - **Every round** runs with `--include-nits --include-pre-existing`, as the command leaves those findings out without
     them. The severity that counts is this repository's own definition, not the command's label.
6. **Gate and merge.** Run lint, the type check and the full test suite, then commit, push and wait for CI on all
   platforms. Merge `develop` into `main` only when CI is green.
7. **Clean up** once `main` holds the work: delete each merged feature branch, here and on `origin`, with its worktree,
   and remove the temporary files the work made; `git fetch --prune` drops what `origin` no longer holds. Then check the
   clean state: `main` and `develop` match `origin`, and nothing the work made is left: no branch, worktree, stash or
   uncommitted file of its own. Report any other branch, worktree or stash, and delete none the work did not make.
   `develop` stays.

**Skip steps 1–5** for a version-number bump, a very small change or a docs-only change. Steps 6 and 7 still apply. The
agent decides which case applies and says why.

**Simplest design first.** Build the simplest design that does what was asked. Name a harder one as an option for the
owner; never build it unasked.

A fix that cannot wait branches from `main`, with the owner's word, and merges under the same steps; `develop` then
takes it in.

## How a round runs

Steps 2 to 5 of the rule, for an agent without Claude Code's `/code-review`.

- **Scope:** after the simplify pass, the branch's diff from the commit the last review round ran on. The release's
  commit or tag names it in its message (`Last review round: <sha>`); a release with no round repeats the line of the
  one before. Where none names it, start at an earlier commit that is surely read. Rounds 2 and 3 start at the same
  commit as round 1.
- **Each finding** carries: the file and line; what is wrong; its **severity**, one of blocker, major, minor,
  pre-existing or nit, where a blocker or a major is a real defect at major severity or above, as this repository
  defines it below; **how it was validated**, the probe or the test that fails first; and its **verdict**: valid, not
  reproduced (reported, never fixed), or declined with its reason.
- **Fix** every valid finding with the smallest sound fix; for a large fix of a rare case, a sentence in the guide
  that names the limit may be the fix.
- **Count the majors**, blockers among them, in a round's valid findings: round 2 only if round 1 found at least one,
  round 3 only if round 2 found two or more, round 4 and then round 5 only if the round before found a major the
  previous round's own fixes caused, code review alone over those fixes at `high`; never a sixth.
- **Report** each round's findings in that form, the majors counted, and whether another round runs.
- **Never** run a command that calls a model or spends the owner's quota without the owner's word, nor one this
  repository's limits forbid; each repository lists those commands in its own section.
<!-- end shared -->

## This repository

### A major here

A real defect at major severity or above, a blocker among them: a crash or a hole (exit 3) on some input; a secret
printed, logged or shown to a model; "did not look" read as "found nothing"; a write into the repository under
review; a security rule got round; a wrong verdict or exit code; a model called without the owner's word. A
documented limit, a missing nicety or a nit is no major.

### What to check

- "Did not look" never reads as "found nothing": a rule or a guideline that could not look is a hole, exit 3.
- No secret is printed, logged or shown to a model: every quote and code is scrubbed, a text before a number or another
  line stands before it, and a file that holds a private key is shown to no model.
- Nothing is written into the repository under review; git runs read-only verbs, by its full path, in
  `_environment`, with a timeout.
- The verdict and the exit code are decided by code, never by a model: 0 approved, 1 a finding at the bar, 2 a usage
  error before any model call, 3 a hole.
- Both arms work on each system, Copilot on Windows first; `judge/config.py` alone builds a provider's model;
  temperature zero.
- `root_agent.name` is the folder's; no sub-package module is named `agent.py`; `__init__.py` imports nothing.
- Each new test fails on the commit before, and is named as the sentence it proves.
- The docs are tested: `GUIDE.md` holds every flag, check, JSON field and limit; a change says itself in every guide
  `.github/skills/update-docs` names.
- What a cleanup keeps, in `.github/skills/simplify`.

### Limits

- No command that calls a model without the owner's word: `adk web`, `adk run`, a profile that names a guideline,
  `--check guideline.<name>` and the `live:` scripts. The suite is offline. The reviewer may review a branch
  model-free, `uv run adk-review . --head <branch> --base main --profile rules-only`, as an optional step.
- Never read, print or quote `.env`, a key, or the Copilot token or its folder; never run `adk-review-login`.
- Push only when the owner asks, and only after the push check exits 0 on what the push sends.
