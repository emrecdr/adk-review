# Vision

<!-- One page. Written once by a human. When the purpose changes, change it here and tell the reason in STORY.md. -->

## Why this project exists

`adk-review` reviews a Git branch of a Python project. Code decides the rules, and a model judges only the guidelines. Each check is one file.

Not recorded yet: the problem behind it, who has it, and what they did before.

## What success looks like

- The guidelines find the known defects in repeated runs.
- A clean change gets almost no findings. Without this goal, a reviewer that reports everything looks good.

No target number is set.

What is measured today: how often a guideline finds a planted defect, and what it invents, by `scripts/labelled_set.py` and `scripts/measure.py`. See `CLAUDE.md`, section "Commands".

## What we will not build

Each limit below has a written source. Other limits are not recorded yet.

- A reviewer that posts to a pull request. It writes a comment file that a person pastes. Source: `README.md`, section "Reports". The terminal front end posts one comment, after the person's edit and click. Source: `tui/README.md`, section "Comment on an Azure DevOps pull request".
- A review that writes into the repository under review, or runs its code. Source: `README.md`, opening paragraph.
- A model that decides whether a build passes. Code decides the verdict and the exit code. Source: `README.md`, opening paragraph.
- A review of other languages. Only the credential rules read files of every kind. Source: `README.md`, second paragraph.

## Where it came from

The first commit, c0c2f8e on 2026-10-09, is titled "adk-review stands on its own". It already held the package, offline tests, the guides, CI on three systems, the demo builder and the Copilot login.

Not recorded yet: the project it came from, and the event that started it.
