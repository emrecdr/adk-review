# Project story

<!--
How the project got here. Add one entry when a milestone closes, the direction changes or a phase is abandoned.
Not for each pull request. At most ten lines for each entry. Newest entry last. Link to records, do not repeat them.

Format:
  YYYY-MM-DD: milestone name (commit)       <- write this line as a level-two heading
  - Where we stood:
  - What we set out to do:
  - What happened:
  - What changed our mind:                  <- link the decisions, incidents and lessons
  - Where we stand now:
-->

## 2026-10-09: the reviewer stands on its own (c0c2f8e)
- Where we stood: not recorded yet.
- What we set out to do: a reviewer in a repository of its own, with offline tests, guides, CI on three systems, a demo builder and the Copilot login (c0c2f8e).
- What happened: audits and live runs on both model arms hardened it in the next days (4ac418f, 82c2728).
- Where we stand now: a command line, and the same review as a chat under `adk web`.

## 2026-11-18: a terminal front end of its own (cf1d8d3)
- Where we stood: the command line and the chat were the only ways in.
- What we set out to do: a terminal front end on Textual (3a2eb3b).
- What happened: it started inside the reviewer's package, then moved to its own folder, `tui/` (cf1d8d3). On 2026-11-19 it gained comments on Azure DevOps pull requests (f1fba19).
- What changed our mind: decision `2026-12-22-front-end-own-workspace-member`.
- Where we stand now: `tui/` is an application on top of the reviewer.

## 2026-11-24: start from the pull request (f1c815f)
- Where we stood: a person chose the repository and both branches by hand (f1c815f).
- What we set out to do: the options of a product discovery. The commits name it; its notes are not in the repository.
- What happened: JUnit output for a pipeline's test tab (98017c1). The front end opens a pull request from its address (f1c815f), or from a list (f87066f).
- What changed our mind: decision `2026-12-22-junit-not-sarif`.
- Where we stand now: a review can start from an Azure DevOps pull request.

## 2026-12-03: the first releases, 1.0.0 and 2.0.0 (86ab7db, 6d0352c)
- Where we stood: work went to `main` with no release tag. The first tag is v1.0.0.
- What we set out to do: make each merge to `main` a release with a tag. See `README.md`, section "Releases".
- What happened: 1.0.0, then 2.0.0 the same day. In 2.0.0 the arm and the models moved into `config.toml`, and the verifier's call drafts a minor's code (6d0352c, 59667ac).
- What changed our mind: decisions `2026-12-22-code-for-blockers-and-majors-only` and `2026-12-22-ci-once-a-release`.
- Where we stand now: semantic versions, one tag for each release.

## 2026-12-08: one answer layer for Copilot (ac5eca0)
- Where we stood: three releases each failed on one Claude model's habit on Copilot (0d0a33a, 70d449d, 7e60dac).
- What we set out to do: read every Copilot reply in one place (ac5eca0).
- What changed our mind: decision `2026-12-22-copilot-answer-layer`.
- Where we stand now: released in 2.1.5.

## 2026-12-15: codegraph becomes the code map (08c4d6d)
- Where we stood: the reviewer read calls and uses with its own resolver.
- What we set out to do: read them with codegraph, a library shared with the adk-spec project. Why a shared library: not recorded in this repository.
- What happened: 2.2.0 pinned codegraph 0.4.1 (08c4d6d). Releases 2.3.0 to 2.3.2 took codegraph 0.5.1 to 0.5.3 (03988b9, c51fb37).
- Where we stand now: the own resolver stays as the fallback until a measured check retires it. See `CLAUDE.md`, section "Tests".

## 2026-12-18: stay on Google ADK (no commit)
- Where we stood: two outside reports compared Microsoft Agent Framework with Google ADK.
- What happened: the owner chose to stay. No code changed.
- What changed our mind: decision `2026-12-22-stay-on-google-adk`.

## 2026-12-22: project records added
- Where we stood: the project works, and its history is in Git and in `CLAUDE.md`.
- What we set out to do: keep decisions, rejected options and lessons where every coding agent finds them.
- What happened: the records system was added. See decision `2026-12-22-project-records`.
- Where we stand now: the entries above give the path from the first commit, from commit messages. Each gap says "not recorded".

## 2026-12-30: ten releases in nine days, 2.4.0 to 2.7.1 (9817015, 2b8c90d)
- Where we stood: 2.3.3 was out, and the project records had just been added.
- What we set out to do: name more real defects and fewer false ones, and keep every secret out of prompts and reports. The research behind it is not in the repository.
- What happened: Google ADK 2.17.1 (2.4.0). New checks decided by code: a coroutine that nothing awaits (2.5.2), CORS open to every origin with credentials, and a 4xx that comes out as a 5xx (2.7.0). More forms of a secret are found and hidden (2.4.1, 2.6.1, 2.6.2, 2.7.0). codegraph moved from 0.5.3 to 0.5.9.
- What changed our mind: lessons `2026-12-24-guideline-prompts-on-gpt-4-1` and `2026-12-29-secret-filter-against-the-release`, and decision `2026-12-29-ten-day-cooldown`.
- Where we stand now: 2.7.1, green on Windows, macOS and Linux. Copilot on Windows comes first, by the owner's rule RULE-006.
