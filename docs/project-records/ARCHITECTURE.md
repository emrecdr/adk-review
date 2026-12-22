# Architecture

<!-- The system as it is now, not how it got here. Change it in the pull request that changes a boundary.
Stop at the container level. Do not describe classes, functions or columns: the code does that better.
Does a design document exist already? Link to it, and delete each section below that it covers. -->

`CLAUDE.md`, section "Architecture", describes the steps of a review and every module. This file does not repeat it.

## Context

```mermaid
flowchart LR
    dev(["Developer"]) -->|"branch or staged changes"| tool["adk-review"]
    git[("Git repository")] --> tool
    graphlib["codegraph library"] --> tool
    tool -->|"guidelines only"| models["Copilot or Gemini"]
    tool -->|"report and hand-off"| dev
    dev --> front["Terminal front end in tui/"]
    azure["Azure DevOps"] -->|"pull requests, work items, comments"| front
    front -->|"files and options"| tool
    front -->|"one comment, after a click"| azure
```
