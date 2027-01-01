# adk-review

A code reviewer for a Python project's git branch, built on Google ADK. It reads what a branch changes and judges it two
ways. Rules, decided by code, read every line the change added. Guidelines, judged by a model, read the diff. Code then
decides the verdict and the exit code: a model never decides whether a build passes. The repository under review is only
read, through read-only git: none of its code runs, no setting of the review comes from it but the uv indexes its
manifests declare, which `lockfile-sources` takes as known, and nothing is written into it.

It is built for Python projects. Its rules read Python with ruff and Python's own parser, and its default scan reads
Python's files and the configs beside them. Only the credential rules read files of every kind: another language's code
gets no other review.

`GUIDE.md`, beside this file, is the user's guide: every flag, exit code, check, setting, JSON field and limit, held
to the code by a test. This file starts with a first review, then says how a review runs, how its code is laid
out and configured, and how to write a rule or a guideline of your own.

## Quick start

From a clone to a review of every push, in six steps. The first four call no model and need no key.

### On Windows with Copilot: the short way

It needs uv 0.14.0 or later, and git as step 1 below says. Behind a company proxy, let uv trust the machine's own
certificates first: `$env:UV_SYSTEM_CERTS = "true"` in PowerShell, `set UV_SYSTEM_CERTS=true` in cmd. Then paste these
lines into either, this repository's address in place of `<repository-url>`:

```powershell
git clone <repository-url> adk-review
cd adk-review
uv export --frozen --no-hashes --no-dev --no-emit-project --quiet --output-file ../adk-review-locked.txt
uv tool install --reinstall --exclude-newer P10D --python "~=3.14.11" --constraints ../adk-review-locked.txt .
adk-review-login
adk-review --list-models
```

The two `uv` lines install the command, every dependency at the version the lock holds, on Python 3.14.11 or a later
3.14. The login prints an address to open and a code to enter there. The list marks each model a review can use on your
Copilot seat as `usable`. Then review the branch checked out in a repository of your own, against its `main`:

```powershell
adk-review <repo> --base main --profile default-rules
adk-review <repo> --base main --model <model>
```

The first line runs the rules alone and calls no model. The second runs the guidelines too, on the `usable` model you
name. To name it once for every review, set `model` under `[models]` in `adk_review/config.toml` here, and run the two
`uv` lines again. Where the shell does not find `adk-review`, run `uv tool update-shell` and open a new one.

CI runs the two `uv` lines on Windows, then a review with the command they install. The steps below say more, for every
system.

### 1. Install what it runs on

The reviewer needs uv 0.12 or later (https://docs.astral.sh/uv/getting-started/installation/), which installs Python
3.14 itself where the machine has none, and git 2.41 or later on `PATH`, with the fix for CVE-2024-32465 (2.41.1,
2.42.2, 2.43.4, 2.44.1, 2.45 and later, or a distribution's build that carries it): without it, git ignores
`GIT_NO_LAZY_FETCH`, and a review of a partial clone could fetch into it.

On Windows, use Python 3.14.11 or later, as the short way above asks for: "First run" in `GUIDE.md` says why.

### 2. Get the reviewer

```bash
git clone <repository-url> adk-review
cd adk-review                                # every command below runs at the root of this checkout
uv sync --locked                             # once: the reviewer and its locked dependencies, ruff among them
```

One dependency, codegraph, comes from GitHub at the commit the lock names, which uv fetches with git: the machine needs
to reach github.com as well as its package index.

Or, with no checkout, install it as a command, which puts `adk-review`, `adk-review-push`, `adk-review-commit` and
`adk-review-login` on `PATH`, each command below then dropping its `uv run`; step 3's demo needs the checkout, its
script not installed:

```bash
uv tool install --exclude-newer P10D git+<repository-url>    # the git+ is uv's: it refuses the plain address
```

`uv tool install` reads no lock, so `--exclude-newer P10D` takes no release newer than ten days, the cooldown the
lock keeps: measured, without it the install took a LiteLLM three days old or less. From a checkout, `make install`
installs every dependency at the version the lock holds. Windows comes with no `make`: the two `uv` lines of the short
way above do the same there.

Behind a company proxy, set `UV_SYSTEM_CERTS=true` for uv's own
commands: uv trusts the roots it bundles, not the machine's, where the reviewer, once installed, trusts the machine's.

Installed either way, the reviewer is a copy of the code as it was then: measured, a copy installed at one commit ran
that commit's code after its checkout moved on, and `--version` names its release alone, where a checkout names its
commit too. To update it:

```bash
git pull                                     # in the checkout: the new code
make install                                 # again, or the two uv lines: the installed command is a copy
uv tool install --reinstall --exclude-newer P10D git+<repository-url>    # or, with no checkout
```

A terminal front end, `adk-review-tui`, picks a repository, its branches and the checks, and runs the review. On your
click it opens a finding in its Azure DevOps pull request and posts the comment you edited there. It is
an application of its own on top of the reviewer, in `tui/`: no review needs it, and an install of the reviewer takes
none of it. [Its own guide](tui/README.md) says how to
install and use it, on Windows in cmd and PowerShell too.

### 3. Review the demo

```bash
uv run python scripts/make_demo_repo.py      # a throwaway repository with planted defects; prints the reviews to run
uv run adk-review <that path> --head feature/payments --base main --profile demo
uv run adk-review <that path> --head feature/orders --base main --profile rules-only
```

The rules find the demo's hard-coded key pair, its shell call and a float division of cents: exit 1, a blocker.
`make demo` runs the first two lines. The second branch, `feature/orders`, adds an orders feature with a defect for
each check but `requirements` and `intent`. Each rule of `rules-only` finds its own, offline: a call a file the branch
left alone still makes the old way, a workflow that runs an issue's title as code, a lockfile that fetches from a
private mirror, an order to the reviewing model, and more; that review ends in exit 1.
Drop `--profile` to add the default guidelines, which need a model as step 5 says; `--profile full` adds all six,
`requirements` too where `--work-items` names the work items, `intent` where `--pull-request` or `--work-items`
makes a claim, and a second model checks each finding and writes its fix:
the build prints that review ready to copy. Each of the six has a target of its kind there: an inverted condition, SQL
built with an f-string, a query run for each line, a special case in shared code, a deeply nested function and code no
test calls. The comments in `scripts/make_demo_repo.py` name each defect and the check that finds it.

### 4. Review a repository of your own

```bash
uv run adk-review <repo> --base main --profile default-rules   # its branch checked out, against main
uv run adk-review <repo> --all --profile default-rules         # every file at that branch, not a change
```

`default-rules` is the default profile's rules alone, still with no model, and `--head <branch>` names a branch other
than the one checked out. On `main` itself the first command has nothing to compare: it says so, exit 2, and names
`--head` and `--all`. "Which change: `--base` and `--head`" below says what each flag names, with examples. This
checkout is a poor first target: its tests and its rules' own examples hold planted credentials, which the credential
rules find as they would anyone's.

### 5. Turn on a model

The guidelines need a model. Copilot is the arm this reviewer targets, and the arm when nothing is set; Gemini is the
other, first-class too. The arm and the model are set under `[models]` in `adk_review/config.toml`, or by a flag for
one run. The keys go in the shell, or in `.env` at the root of this checkout, which the shell wins over: `uv run` reads
that file, an installed command the shell alone.

```bash
cp .env.example .env                             # Windows: copy .env.example .env; then set what your arm needs
uv run adk-review-login                          # Copilot, once: a code to enter at GitHub, then a token cached
uv run adk-review <repo> --base main --dry-run   # says whether the arm is ready, and runs nothing
```

- **Copilot**: no key, but a GitHub account whose Copilot plan lets it choose a model (Free and Student choose for
  themselves) and the login above, `adk-review-login` once installed. Calls are billed to that seat, as its plan bills
  Copilot chat. Set `model` under `[models]` in `adk_review/config.toml` to a model the plan serves, or give `--model`
  for one run; `adk-review --list-models` lists them. Shipped blank, the arm's default is `gpt-4.1`, one GitHub has
  retired in Copilot, served to some seats still under per-user rate limits it does not publish. The file keeps Claude
  models commented for a seat that serves them, and says how to switch. A `*.ghe.com` tenant also sets its endpoints, as
  `.env.example` shows. LiteLLM tells GitHub that each call comes from VS Code's chat, and GitHub may suspend a seat for
  automated use. So start these reviews yourself, and let a pipeline use Gemini or `default-rules`: "The Copilot route"
  in `GUIDE.md` names the sources.
- **Gemini**: `provider = "gemini"` under `[models]` in `adk_review/config.toml`, or `--provider gemini` for one run,
  and `GOOGLE_API_KEY` in `.env`, or through Vertex AI a project, as `.env.example` says.

Then drop `--profile`: `uv run adk-review <repo> --base main` runs the rules, then the guidelines. "Configuration" in
`GUIDE.md` lists every variable, and what each Copilot message means.

### 6. Review every push

The pre-push hook, `adk-review-push`, comes with the installed command, from step 2's address or from this checkout with
`make install`. It reviews what a push sends with the default profile's rules, no model, and "Before a push" in
`GUIDE.md` installs it in a repository. The commit hook, `adk-review-commit`, reviews what each commit holds the same
way, before git writes it, and "Before a commit" installs it. On a pull request, "In a pipeline" below runs the same
command in CI.

### Which change: `--base` and `--head`

A review reads one change: the commits one branch adds on top of another.

| Flag | What it names | When left out |
|---|---|---|
| `--head` | The branch under review, the one with the new work: `feature/payments`, `branchFeatureNew`. | The branch checked out in the repository. |
| `--base` | The branch the head will merge into: `main`, `develop`, a release branch. | A terminal asks. A pipeline uses `main`, else `master`, else the branch `origin/HEAD` names. |

The review starts at the merge base, the last commit the two branches share, and ends at the head's last commit. It
reads only the commits the head adds. Commits the base gained after the head branched off are not part of the change:

```text
          A---B---C     branchFeatureNew   --head
         /
    D---E---F---G       develop            --base

    E is the merge base. The review reads A, B and C. It never reads F or G.
```

Each flag takes a branch, a remote branch such as `origin/develop`, a tag or a commit. Neither branch needs to be
checked out, and nothing is written into the repository.

```bash
# branchFeatureNew in repoX: what it adds on top of develop
uv run adk-review /path/to/repoX --head branchFeatureNew --base develop

# the branch checked out in repoX, against main: --head left out
uv run adk-review /path/to/repoX --base main

# develop exists only on the remote: fetch it, then name the remote branch
git -C /path/to/repoX fetch
uv run adk-review /path/to/repoX --head branchFeatureNew --base origin/develop

# every commit on main since the tag v1.4.0
uv run adk-review /path/to/repoX --head main --base v1.4.0

# first, without running anything: the files it would read and the checks it would run
uv run adk-review /path/to/repoX --head branchFeatureNew --base develop --dry-run
```

A branch the repository does not hold is refused, exit 2, with the way to it: its remote copy where an earlier fetch
brought one, as `origin/develop`, else the `git fetch` to run in the repository. The review never fetches by itself: it
writes nothing into the repository and opens no connection, so you run that command. A name no branch can have, such as
`^main` or `feat/`, is said to be none, with no fetch. A revision of a branch only a remote holds, such as `main~1` in a
pipeline's clone, is offered that remote's copy where it resolves; any other revision of a missing name asks for a
commit the repository holds. Any other spelling, a full name such as `refs/heads/main`, a tag's, a pull request's or a
remote's own name, gets no guess at a fetch: it is told to name one that `git branch -a` lists, since each guess gave
advice that brought nothing.

A head that adds nothing on top of its base, such as `--head main --base main`, is no change: the command says so, exit
2, and names `--head`, `--base` and `--all`. So does a head that shares no history with its base. Two other flags choose
the change in place of `--base`: `--all` reads every file at the head, and `--staged` reads what is staged, against
`HEAD`.

### Every mode

Every mode is the same command:

```bash
uv run adk-review <repo> --base main                            # the default profile: rules, guidelines, then a check
uv run adk-review <repo> --base main --profile default-rules    # the default's rules: no model, no key
uv run adk-review <repo> --head <branch> --base main --no-verify  # no second model: no check, no fix it writes
uv run adk-review <repo> --base main --max-tokens 20000         # the call that would pass the ceiling is refused
uv run adk-review <repo> --base main --profile rules-only       # every rule but the demo's: no model, no key
uv run adk-review <repo> --base main --profile simplify         # as Claude Code's /simplify: the cleanup, three calls
uv run adk-review <repo> --base main --profile code-review      # as its /code-review: bugs, then the cleanup, five
uv run adk-review <repo> --all --path src --profile code-review # one folder of the whole codebase, reviewed so
uv run adk-review <repo> --base main --path <folder>            # one folder of the change, the rest counted
uv run adk-review <repo> --base main --path-exclude tests       # the change but one folder, left out of every check
uv run adk-review <repo> --base main --path-exclude tests --path-exclude docs   # two folders: one flag each, no comma
uv run adk-review <repo> --all --profile rules-only             # every file at the head, not a change
uv run adk-review <repo> --staged --profile default-rules       # what is staged, against HEAD
uv run adk-review <repo> --base main --check rule.secrets       # one check alone, this once
uv run adk-review <repo> --base main --json review.json         # the report, and the same review as JSON
uv run adk-review <repo> --base main --comment                  # a comment for the author: comment-<repo>__main__…md
uv run adk-review <repo> --base main --handoff                  # fixes for a coding agent: handoff-<repo>__main__…md
uv run adk-review <repo> --base main --comment --handoff        # both, from one review
uv run adk-review <repo> --base main --dry-run                  # what a review would cover and run; nothing runs
uv run adk-review --list-checks                                 # every check: its kind, severity, profiles and file
uv run adk-review --list-models                                 # the models your arm serves, and which a review can use
uv run adk-review --explain rule.lint                           # one check whole, a rule with its own examples
```

`<repo>` is the path of the repository to review. A command that names none asks for it at a terminal, and a pipeline
that names none is refused, exit 2. `--help` prints every flag, and `uv run python -m adk_review.review` is the same
command spelled long.

Installed as a command, from this checkout with `make install` or from its address as step 2 says, the reviewer is on
`PATH` alone, with ruff beside it. An installed reviewer reads its keys from the shell alone, no `.env` being read
outside the checkout, and its config, the models among them, from beside itself: a team that wants another policy changes
`config.toml` in its checkout and installs from there, `--editable` so a change applies at once, or passes flags.

Chat runs the same checks: `uv run adk web --no_use_local_storage .` (`make web`) at the root of the checkout, pick
`adk_review`, and say what to review, the repository's absolute path and its branches: "review /home/me/shop, branch
feature/payments against main". Its sessions stay in memory: ADK's default file, `.adk/session.db`, would keep each
diff chat reviewed, a credential among them unredacted. A `config.toml` that cannot run, a misspelt key or a
guideline id under `[models.guidelines]` that names no guideline, stops `adk web` as it loads the agent, with Python's
own error: `uv run adk-review --list-checks` names what to fix in one sentence. An intake
agent confirms the repository and the commits through read-only tools and asks for what is missing, told the repository
its conversation already confirmed; the checks node gathers the evidence the command would for those commits, runs the
rules and writes the change the guidelines read, the command's own block under the same cap and skip list; the
guidelines judge; a grounding node holds their findings to the diff and decides the verdict through the command's own
functions; and a verdict agent writes it for a person to read. A turn reviews only the commits its own intake confirmed:
a greeting, a question or a thanks after a review ends at the intake's answer, one model call. Chat runs the `default`
profile under `[review]`'s `fail_on`, `max_tokens`, `diff_cap`, `skip`, `scan` and `third_party`. Its verdict is decided
in code, as the command's is, and written up by a model: measured by review, chat's verdict agent read each guideline's
answer as its model gave it and decided the verdict itself, a blocker quoting no line of the change reported as one. The
exit code and the second opinion, with its fixes, are the command's. Chat asks whether its arm can run once a turn, as
the command asks before it starts, and answers the same sentence where it cannot: on Copilot with no token cached, no
login is begun on the server's console.

The tests run offline, on a fake model registered with ADK: `uv run pytest -q`.

## How a review runs

The order is the architecture: evidence and rules first, the guidelines' judgement second, code's decision last.
`review.py`, the command, is the driver that fixes it, and chat's graph keeps the same order.

1. **Settle what to review, before anything costs.** `config.toml` is read whole, every check is found and held to
   its own examples, and the profile's checks are chosen. The repository is the one named first, or asked for at a
   terminal; it is never assumed. The head is `--head`, or the branch checked out. The base is `--base`; with neither
   it nor `--all` or `--staged`, a person at a terminal is asked which, and a pipeline gets the change against `main`,
   or `master`, or else the branch `origin/HEAD` names. Where a guideline runs, the model's arm must be ready.
   Anything wrong here is one sentence on stderr and exit 2, before any model call.
2. **Gather the evidence, in plain Python.** Read-only git gives each changed file's whole diff, a Python file's hunks
   each within the function around it where a guideline reads it, and the lines it added, its text at the head for the
   file rules, a symbolic link of a kind the review reads being the file it runs, followed through links as a system
   follows them, every line of it new under the link's name, where one `scan` leaves out is read as its own path, and,
   where a tree rule needs it for the change or a guideline runs, the head's tree and each changed file's blast radius.
   The block of diffs the guidelines read is built here, each diff capped and the block capped, every cut named.
3. **Run every rule** before any model call: in one graph node where a guideline follows, straight from the driver
   where none does. Each rule answers with what it found, or why it could not look.
4. **Let the guidelines judge the change.** Each is an ADK agent with a role of its own, and they run at once under a
   bound on the calls in flight. Every request is scrubbed of credentials before it is sent, and the branch's text
   sits between two marker lines it cannot forge.
5. **Ground what the guidelines found.** A finding stays only where its quote is whole lines of its own file's diff; the
   rest are dropped and counted. One that calls an `except` clause with no brackets a syntax error, which Python 3.14
   runs, is set aside and named. Unless `--no-verify`, a second model judges each rule's finding and each guideline's,
   several files a call, and one it refutes is dropped and named. A security rule's stays, named as disputed, and so
   does one on a line the verifier was not shown in the change, named with why; one judged against work items, which no
   verifier is shown, is asked of none. In the same call it writes a short fix for each finding it holds that has none
   yet, or an outline of a larger one.
6. **Fold and decide.** Findings on the same lines fold into one, the most severe reading kept whole. The verdict is
   code's: a kept finding at or above `--fail-on` is `REQUEST_CHANGES`, exit 1. A hole — a check that failed or could
   not look, a changed file no check can read whole, or where a guideline runs one it was not shown whole, unless the
   skip list names it, a dropped finding at the bar — is `DEGRADED`, exit 3. A hole never approves.
7. **Deliver.** The report goes to stdout, and the JSON (`--json`), a hand-off for a coding agent (`--handoff`) and a
   comment for the branch's author (`--comment`) to their files, whenever a review is decided. The hand-off quotes a
   pull request's open comments too, from the file `--threads` names, which `deliver/threads.py` reads, and apart the
   threads people closed as won't fix or by design, so its agent leaves what they declined, and the work
   items it links, from the file `--work-items` names, Azure DevOps' own answer, which `deliver/work_items.py` reads as
   text: the terminal front end writes both. The pull request's title and description, from the file `--pull-request`
   names, which `deliver/pull_request.py` reads, are the claims `intent`'s checklist labels, with each work item's
   acceptance criteria; the report, the JSON, the comment and the hand-off show it, and the verdict never reads it.

Exit 0 approves; 1 is a finding at the bar; 2 a usage error before any model call; 3 a hole; 130 and 143 a run
stopped by Ctrl-C or by a job. "Exit codes" in `GUIDE.md` says what each covers.

## Layout

The code is grouped by the steps of a review, and each package may import only the packages before it: `core` →
`collect` → `judge` → `deliver`. `tests/test_layering.py` reads every import off the syntax tree and fails on one that
points the wrong way.

| Package | May import | Holds |
|---|---|---|
| `core/` | nothing else | `findings.py` (`Finding`, `Review`, `Checked`, the severity scale), `rules.py` (what a rule is: the `Rule`, the `FileRule` and the `TreeRule`, the `ChangedFile` and the `Tree` they read, the `Diagnostic` an outside tool hands a file rule, `Hit`, `UnreadError`, and `run_rule`, which runs any of them the same way), `guidelines.py` (what a guideline is), `health.py` (a whole project's measures under `--all`: what was read, size, McCabe complexity bands, each rule's findings in source and tests), `profiles.py` (a check's id and its state key, and the checks a profile turns on), `blast.py` (what at the head depends on each changed file, read from the syntax tree, and what each import binds, held to the one file it names, for `callers`: of several copies, the one in a folder above the importer, as Python runs it), `evidence.py` (what a review reads, each key spelled once: the `Evidence`, the `Change` of it the rules read, the `Failure` in its place, and each changed file in it, an `Entry`), `paths.py` (whether a glob names a path, much as `.gitignore` reads one: the skip list's question, and a rule's; and `Links`, the file a symbolic link runs as, followed a part at a time as a system follows it; and `in_scope`, whether a path lies in what `--path` names, with `no_such_path`, what the report and a usage error say of a name the head holds no path under), `secrets.py` (the credential shapes: what redaction hides and what the secrets rules ask), `text.py` (flat whitespace, a cut that names itself, a file's text without its byte-order mark, lines as git numbers them, a ref's name without its folder), `verdict.py` (grounding, folding, deciding, `Outcome`, the exit codes), `intent.py` (the claims a pull request and its work items make, numbered, and a checklist's labels held to the diff) |
| `collect/` | `core` | `git.py` (read-only git: what a review covers, each file's diff and its text at the head, the head's tree, a changed file's text at the base, `collect_evidence`), `change.py` (the change as the evidence holds it, decided from the diffs alone: what the guidelines are shown of each file and the block they read, what no one could read, the blast radius, each call into what the change touched, `callers_of`, and each definition an added line calls or overrides, `callees_of`, which shows the map's calls where it is given them), `codemap.py` (the one module that imports codegraph: its map of the base and of the head, built once a review from what the review read, with the project's configuration as the merge base holds it; the uses the change broke, which `broken-uses` names, who uses each definition, constant and class attribute the change touched, and the tests that reach each function it added, `uses_text`, and what each added line calls or reads, `callees_text`, which the guidelines are shown), `history.py` (what a push sends, commit by commit, for the pre-push hook), `diff.py` (a unified diff read without git: the lines it adds, the cap, the fence each guideline reads it in), `ruff.py` (ruff over the changed Python files' texts, in a folder of its own), `pyrefly.py` (pyrefly over the same copies, each file alone, under the reviewer's own configuration; and over the head's tree and the base's, for what a change broke elsewhere, each folder that holds a name another holds read with itself first; and asked again with the names of every system before a name is called missing), `tools.py` (each outside tool a rule may name, and the adapter that runs it: ruff's, pyrefly's, pyrefly's over the radius, and codegraph's diff of the code map), `release.py` (the reviewer's version, and the commit a checkout runs from) |
| `judge/` | `core`, `collect` | `rules/` (every rule, one file each, and nothing else), `guidelines/` (every guideline, one file each, and nothing else), `rule_helpers/` (the one door a rule imports: the contract, passed on from `core`, and helpers named after what they read), `catalog.py` (finds every check, reads `config.toml`, chooses what a profile runs, for the command and chat alike), `checks.py` (`run_rules`, every rule over a `Change`, and the node that runs it before the guidelines, in both shapes), `agents.py` (a guideline as an agent: the instruction around its role, the fences, the state keys spelled once, the read-back), `settings.py` (what the environment says: the arm, each role's model name, the fallback, Copilot's token path; read, nothing built, so the login and a rules-only review's cache key import no engine), `config.py` (the models built from it, and the request every call carries: temperature zero, a deadline, retries; readiness), `plugins.py` (redaction, the ledger and its ceiling, provider errors, progress, the recorder, and in chat the readiness check and the judging agents' one turn), `graph.py` (the graph and the `App` in both shapes; not `agent.py`, since `adk web` lists any folder holding one as an agent), `run.py` (one seeded run through the engine, guarded, and what it left in state read back), `tools.py` (chat's model-facing tools and the guardrail in front of them), `verify.py` (the second opinion, and the fix it writes) |
| `deliver/` | `core` alone: the driver hands it the rest | `report.py` (the text report, the JSON, the hand-off, the comment for the branch's author, a previous report read back for `--previous`, what `--dry-run`, `--list-checks`, `--explain` and `--try` print, and the rules that keep the branch's text from forging any of them), `junit.py` (the same review as JUnit XML, for a pipeline's test tab), `threads.py` (a pull request's open and decided comments, as the hand-off quotes them), `work_items.py` (the work items it links, their HTML read as text), `pull_request.py` (its title and description, the claims `intent` checks), `answer.py` (a file `--threads`, `--work-items` or `--pull-request` names, its JSON read, or a sentence that names what to do instead) |
| the root | everything | `review.py` (the command: the driver that fixes the order of the steps; a profile with no guideline runs the rules as `--try` does, the engine never imported), `push.py` (the pre-push hook: what a push sends, reviewed with `default-rules`, and each of its commits read with `push-history`, the credential rules, for git's hook and pre-commit's alike), `commit.py` (the pre-commit hook, `adk-review-commit`: what a commit holds, the index git hands its hook, reviewed with `default-rules`), `login.py` (the Copilot arm's one-time login, `adk-review-login`: GitHub's device flow, the token cached where LiteLLM reads it), `agent.py` (the chat `App` for ADK's loader, `adk web` and `adk run`, the one place that wants it), `__init__.py` (answers `agent` without loading it, so `core/` imports alone), `config.toml` (the one config file) |

`core/`, the checks and `judge/rule_helpers/` import nothing that calls a model or runs a process — no `google`,
`litellm`, `subprocess`, `httpx`, `asyncio`, `os`, `socket`, `urllib`, `http` or `ssl` — and a test imports them with
ADK absent. A guideline imports `core` alone, and a rule imports the door, `judge/rule_helpers/`, alone. Each check
folder holds one check a file, named after it, and nothing else: no `__init__.py`, no guide, no template. The
templates are in this file, under "Write a rule" and "Write a guideline".

## Configuration

`config.toml`, beside `review.py`, is the one config file. `[review]` holds the review policy, each setting a flag's
default that the flag overrides for one run: `fail_on`, `max_tokens`, `verify`, `diff_cap`, `skip`, `scan` and
`third_party`. `[profiles]` holds named lists of check ids, or the groups `rules` and `guidelines`. The file is read
whole: a section or a setting it does not know, one missing, or one of the wrong kind is a sentence and exit 2, never a
setting quietly left at another value. It is the one place the review policy lives: nothing of it is read from the
repository under review, and `--dry-run` names the file read.

The arm and the models are set under `[models]` in the same file, each a flag's default for one run: `provider` picks
the arm, `copilot` or `gemini`, and `model` the model, blank for `gpt-4.1` or `gemini-3.5-flash-lite`; `verifier` and
`fallback` give the second opinion, which checks each finding and writes its fix, and every role's fallback a model of
their own. `[models.guidelines]` gives one guideline its own, over the `models` its file may name. The keys come from
the shell, or from the `.env` at the root of the checkout, which never wins over the shell: `.env` holds the keys and
the company's own hosts alone. `REVIEW_REGISTRIES` names the operator's own package registries, addresses over TLS or
domains, `*.example.com`, which `lockfile-sources` takes as known: a company's host is a setting, never a line of this
repository. Copilot is the arm this reviewer targets and the default; Gemini is first-class too. Readiness is asked
before any call: Copilot's cached token, from the one-time `uv run adk-review-login`, or Gemini's `GOOGLE_API_KEY` or
Vertex AI project, which google-genai itself answers, never a copy of its rules; on the Gemini arm a model that is not
Gemini's, `gpt-*` or `claude-*`, is refused. Every certificate is verified through the operating system's own store, so
a company proxy's root the machine trusts, the reviewer trusts too. "Configuration" in `GUIDE.md` lists each variable
with its default, and `.env.example` shows each arm's block.

## Checks and profiles

Every check is one file. A rule, decided by code, is a class in `judge/rules/`; a guideline, judged by a model, is a
class in `judge/guidelines/`. Each is named after its file — `judge/rules/no_print.py` holds the rule `no-print` —
and has one id everywhere, `rule.<name>` or `guideline.<name>`: in `config.toml`, on the command line and as its own
section of the report. Inside ADK, whose names must be identifiers, the same check is `rule_<name>`. The catalog,
`judge/catalog.py`, finds every check in those two folders and nowhere else, for the command and chat alike. A file
there that will not load, holds no check or two, names its check after another file, or fails its own examples is a
sentence and exit 2, never a check quietly left out.

A rule is one of three kinds, one mental model — a line, a file, the tree. A `Rule`'s `check(path, line)` reads each
line the change added and answers yes or no. A `FileRule`'s `check(file)` reads each file the change touched, whole at
the head — its lines, the numbers of the lines the change added, every path the change touched and, for Python, its
module — for what one line cannot show, as `reviewer_instructions.py` reads a directive wrapped over lines. A
`TreeRule`'s `check(tree)` reads the head instead: every path, and each Python module parsed once with the blast radius,
for what must exist, define a name, derive from a parent or take a parameter, and with `tree.added`, the lines the
change added by file, and `tree.imports(path)`, what each import binds, with `tree.removed`, the paths the change moved
or removed, `tree.imports_before(path)`, what each import bound while they were there, and `tree.modified`, the diff of
each file the change modified in place, for the calls, the names and the modules a change breaks. One that can tell from
the changed files alone that it has nothing to read at the head says so in `needs_head(files)`, and is then handed
nothing to read: `callers` needs the head only where a name that was there before changed its parameters, one a line the
change removed names or one not all of whose lines it added, or where the change removed a name a module defined or
moved or removed a module, `radius-types` wherever the change touched a Python file other than a test, and `broken-uses`
wherever it modified, moved or removed a Python file. None is handed a test's file unless it sets `reads_tests`, as the
list of what a rule may do says below. A guideline names its role and a thinking budget, and `cleanup = True` where its
findings change how code reads and never what it does, `reads_work_items = True` where it judges the change against the
work items `--work-items` names, shown beside the change, so a review given no work item never runs it, and
`most_severe` where no finding of it is reported above that severity; the instruction around the role is every
guideline's.

The rules shipped with the reviewer are written as a project writes its own:

- for any project: `secrets` (a vendor's credential shape in an added line), `named-secrets` (a value assigned to a name
  that says secret, a password, a passphrase, a token, credentials or a key by its kind, `private_key` or `access_key`,
  the default of an environment's read, `os.getenv("DB_PASSWORD", "...")`, a URL's query parameter, `?api_key=`, and an
  `Authorization` header's token among them, where no vendor's shape is),
  `lint` (what ruff reports, at a severity and with a fix for each code, a line's length, E501, left to the project's
  formatter), `reviewer-instructions` (text that tries to instruct the
  reviewing model, read as a model reads it: across wrapped lines, through hidden and full-width characters, and in a
  file's name), `encoding-declaration` (a source encoding that turns plain text into other code: a hole, since no rule
  read the code Python would run), `lockfile-sources` (a lockfile fetching a package from outside its package manager's
  public registry, in any spelling a URL's parser reads, or writing a string in pieces, as no package manager does;
  the one check of a lockfile's sources, since the shipped skip list leaves lockfiles to the rules; the
  formats it reads, and why the rest are left to the credential rules, are its `REGISTRIES`, public ones alone, and a
  registry of the operator's own is the setting `REVIEW_REGISTRIES`, never a line of the rule), `pinned-actions` (a
  workflow or an action running another action at a tag, a branch or a short SHA, which can be moved to other code after
  review, not its full commit SHA), `script-injection` (a workflow's script expanding a value an outsider writes, a pull
  request's title or a branch's name, which GitHub writes into the code before it runs, a `pull_request_target`
  job that checks out the pull request's own code, and a checkout step that turns off GitHub's refusal of a fork's code,
  `allow-unsafe-pr-checkout: true`; in an Azure pipeline, a commit's message pasted into a script), `hidden-text`
  (tag characters, bidirectional controls, a word joiner, a byte-order mark inside a file, and text smuggled in
  variation selectors, invisible operators or Hangul fillers, in any file `scan` names and any with no suffix),
  `sensitive-logging` (a Python value whose own name says secret, handed whole to a logging call on a line the change
  added), `cors-credentials` (a Starlette or FastAPI application that allows every origin together with credentials, so
  a page of any site reads a reply the user's cookies open), `client-error-as-500` (a route's own 4xx error, raised in a
  `try` whose broad `except` answers it with a 5xx) and `steering-files` (a change to a file another tool or
  agent obeys: a coding agent's instructions, settings or hooks, Codex's, Copilot's, Cursor's, Gemini CLI's, Grok's and
  OpenCode's among them, an agent's own folder at any depth, as `packages/api/.claude/` is, an editor's settings and the
  tool servers an agent starts, a GitHub workflow or an Azure pipeline, a hook, a `.pth` file), and the tree rule
  `callers` (a call that no longer fits a function whose parameters the change touched, bound as Python binds a call, a
  name a changed module no longer defines, and an import of a module the change moved or removed, each in any file, one
  the change left alone among them, and a name a line the change added takes from a module that does not define it), and
  the tree rule
  `radius-types` (what a type checker says the change broke elsewhere: a method, an attribute, a parameter or a type, in
  a file the change left alone or on a line of a changed file it kept, or on one it added where another file's change
  breaks it, where it calls another file's function with arguments it does not take or any function with too many or
  too few, or where it never awaits a coroutine, a test's file aside, read from pyrefly over the head's tree and the
  base's, each diagnostic the head holds
  and the base did not), and the tree rule `broken-uses` (what codegraph's diff of the code map says the change broke: a
  use of a name it removed or moved, a pytest fixture's request among them, a call whose arguments cannot fit what it
  runs, and an import of a name its module binds no way, each only where the base did not hold it so);
- for Python beside `lint`, each reading ruff with codes no other rule names: `pitfalls` (code that does not do what it
  reads: a naive UTC datetime from `utcnow()`, a dataclass default evaluated once and shared, an exception built and
  never raised, a `subprocess.run` whose failure goes unseen, an `assert` that always passes) and `simplify` (a simpler
  form ruff names, each fix labelled safe or unsafe as ruff labels it, every code whose fix ruff documents as changing
  what the code does left out; taste, such as an `else` after a `return` or a ternary, left out; and a function whose
  paths, returns, branches, parameters or statements pass ruff's own limit);
- for Python too, outside the default profile: `types` (a call or a value its own types say is wrong, as pyrefly reads a
  changed file alone, on a line the change added) and `cognitive-complexity` (a function the change made hard to follow,
  by SonarSource's measure, set against what the file held before);
- a project's own conventions, as examples: `no-print`, `private-patch` and `tests-offline`;
- one small payments project's own rules, written for the demo repository and named `demo-` so none is taken for a rule
  a project needs: `demo-money-in-cents`, and the tree rules `demo-required-paths`, `demo-module-defines`,
  `demo-parameters` and `demo-derives-from`. A project replaces them with its own.

The guidelines are `security`, `tests`, `complexity` and `correctness`, and the two a simplify pass adds: `efficiency`
(work the change wastes) and `altitude` (a defect worked around, not fixed where it starts). `requirements`, in `full`
alone, judges the change against the work items `--work-items` names, and reports changed code that goes against an
acceptance criterion, as a major at most: a criterion the change leaves out quotes no line of it, so the hand-off asks
its agent to finish it instead. `intent`, in `full` alone too, is a checklist and reports no finding: code numbers each
claim the pull request's title and description, `--pull-request`, and the work items' acceptance criteria make, a model
labels each done, partly done, not seen in the change or unclear from the code, and code holds a done label's quote to a
line the diff changed (`core/intent.py`), the model told each changed file it is not shown. A guideline that sets
`checklist = True` answers the `Checklist` schema, never findings, and the verdict never reads it; one guideline alone
may set it, and the catalog refuses a second.

A profile is a list in `config.toml`, and a check runs only where a profile names it, or alone with `--check ID`:

- `default` runs when no `--profile` names another, and the file must hold it: the basics, `rule.secrets`,
  `rule.named-secrets`, `rule.lint`, `rule.reviewer-instructions`, `rule.encoding-declaration`, `rule.lockfile-sources`,
  `rule.pinned-actions`, `rule.script-injection`, `rule.pitfalls`, `rule.callers`, `rule.radius-types`,
  `rule.broken-uses`, `rule.hidden-text`, `rule.sensitive-logging`, `rule.cors-credentials` and
  `rule.client-error-as-500`, and the guidelines `security`, `tests` and `complexity`;
- `default-rules` is the default's rules and no model, so it needs no key and fits any project's every pull request;
  a test keeps it to the default's rules;
- `push-history` is what the pre-push hook reads each commit a push sends with, line by line: the credential rules;
- `rules-only` is every rule but the payments demo's, each by its id, and no model;
- `full` is `rules-only`'s rules and every guideline, through the group `guidelines`;
- `simplify` and `code-review` read a change as Claude Code's `/simplify` and `/code-review` do: the first the cleanup,
  `rule.simplify`, `rule.cognitive-complexity` and the guidelines `complexity`, `efficiency` and `altitude`, with `lint`
  and `pitfalls` beside them;
  the second the default's rules, `pitfalls` among them, and `simplify`, then `correctness` and `security` before the
  same three. `/code-review`'s conventions angle, which obeys the reviewed repository's own `CLAUDE.md`, is left out;
- `demo` is the payments demo's: every rule, through the group `rules`, its own among them, and no model.

A new rule is added to `rules-only` and `full` by its id, which a test holds to every rule whose id does not start
with `demo-`, and joins `demo` through the group. `--list-checks` prints every check with its
kind, its severity, the profiles that run it and its file; `--explain ID` prints one whole, a rule with its own
examples. The report's header names the profile and every check it left off: a guideline left off was never asked,
so it never reads as a failed one. Redaction is not a check: every model call is scrubbed of known credential shapes,
whatever the profile, the secrets rule off included.

## Write a rule

A rule is one Python class in one file of `judge/rules/`, named after the file: `no_todo.py` holds the rule
`no-todo`. Drop the file in and the catalog finds it; there is nothing to register, and no other folder is read for
rules. The folder holds rules and nothing else, so the templates are here, one for each kind, smallest first. Every
rule imports one line from one door, `judge/rule_helpers/`: the kind it is, and the helpers its `check` reads with.

Ask ruff first: `uv run ruff rule --all` prints every code it has. Where one names the shape, add it to `SELECT` in the
file of `lint`, `pitfalls` or `simplify`, and write no rule.

A line rule reads each line the change added, one at a time:

```python
"""A marker left in the code: a TODO a change adds is work no one owns."""

from __future__ import annotations

from ..rule_helpers import Rule, comment_of

#: What the rule looks for, named once here: the reader of a finding reads the title and the fix, the reader of the
#: rule reads this and the check.
MARKER = "TODO"


class NoTodo(Rule):
    """One sentence on why a project wants this rule: what goes wrong when the shape it names is merged."""

    id = "no-todo"  # the file's name with `-` for `_`: a profile names it `rule.no-todo`
    severity = "minor"  # blocker: must not merge; major: fix before merge; minor: worth fixing
    title = "a marker left in the code"  # one line naming the problem, as the report prints it
    fix = "Resolve it before merging, or move it to the tracker."  # what to change, concretely
    why = "A marker names work no one owns, and it stays in the code."  # shown beside a blocker or a major
    bad = ("x = 1  # TODO: handle refunds",)  # what it flags: held to at every start
    good = ('label = "TODO list"', ("notes.md", "TODO: write the guide"))  # what it leaves alone

    def check(self, path: str, line: str) -> bool:
        """True when `line`, added to `path`, breaks the rule: here, a Python comment that holds the marker."""
        return path.endswith(".py") and MARKER in comment_of(line)
```

A file rule reads each file the change touched, whole at the head, for what one line cannot show: here, a call
wrapped over several lines.

```python
"""A call that can wait forever: requests' functions have no timeout unless one is passed."""

from __future__ import annotations

from ..rule_helpers import ChangedFile, FileRule, argument, calls_in

#: The calls that wait on the network until a timeout says stop, as the code writes them.
CALLS = ("requests.get", "requests.post", "requests.put", "requests.patch", "requests.delete", "requests.request")


class HttpTimeout(FileRule):
    """A request with no timeout holds a worker for as long as the other side keeps the connection open."""

    id = "http-timeout"
    severity = "major"
    title = "a network call with no timeout"
    fix = "Pass timeout=, in seconds, to every call."
    why = "A call with no timeout can wait for ever, and the worker it holds serves nothing else."
    bad = ("r = requests.get(url)\n", "r = requests.post(\n    url,\n    json=payload,\n)\n")
    good = ("r = requests.get(url, timeout=5)\n", "r = session.get(url)\n")

    def check(self, file: ChangedFile) -> list[int]:
        """Each line where a call the change added starts and passes no timeout: the report quotes that line."""
        return [
            call.lineno
            for call in calls_in(file.module, *CALLS)
            if call.lineno in file.added and argument(call, "timeout") is None
        ]
```

A tree rule reads the head, every path and each Python module, for what must exist; `demo_required_paths.py` is the
whole of one:

```python
"""The payments project's own shape: the files and folders every branch must keep."""

from __future__ import annotations

from ..rule_helpers import Tree, TreeRule

#: What must exist at the head: a file by its path, a folder by its path ending in `/`.
REQUIRED = ("README.md", "src/payments/__init__.py", "tests/")


class RequiredPaths(TreeRule):
    """A branch may add what it likes; what it must not do is lose the project's shape: its README, its package and
    its tests. The list is the rule's own: a project edits it, as it would the words of `demo-money-in-cents`."""

    id = "demo-required-paths"
    severity = "major"
    title = "a file or folder the project needs is missing"
    fix = "Restore it, or change the list in this rule if the shape has changed on purpose."
    why = "The tools and the code that read this path fail when it is missing."
    bad = ({"README.md": ""},)
    good = ({"README.md": "", "src/payments/__init__.py": "", "tests/test_charge.py": ""},)

    def check(self, tree: Tree) -> list[tuple[str, str]]:
        return [(path, "not at the head") for path in REQUIRED if not tree.has(path)]
```

1. Copy a template to `judge/rules/<name>.py` and name the rule after the file: its `id` is the file's name with `-`
   for `_`.
2. Write `check`, picking the smallest thing that answers the question — a line, a file, the tree — and return what
   its kind takes:

   | Kind | `check` reads | and returns |
   |---|---|---|
   | `Rule` | `path`, `line` | `True` where the line breaks the rule |
   | `FileRule` | `file.path`, `file.lines`, `file.line(n)`, `file.near(n)`, `file.added`, `file.changed`, `file.arrived(*globs)`, `file.new_lines(*globs)`, `file.module`, `file.before`, `file.indexes` for a uv lockfile, and `file.diagnostics` for a rule that names a `tool` | line numbers, the report quoting each line; `(line, what is wrong)` pairs, the line quoted and `what` its title, `None` for the file as a whole; or `Hit`s |
   | `TreeRule` | `tree.paths`, `tree.has(path)`, a folder as `"tests/"`, `tree.module(path)`, `tree.modules()`, `tree.added`, `tree.imports(path)`, `tree.removed`, `tree.imports_before(path)`, `tree.modified`, and `tree.diagnostics`, by path, for a rule that names a `tool` | `(path, what is wrong)` pairs, `(path, line, what)` triples, the line quoted and `what` its title, or `Hit`s |

   `file.added` holds the numbers of the lines the change added, and `file.changed` every path the change touched, for a
   rule about the change as a whole: a manifest changed and its lock file not. `file.arrived(*globs)` is whether its
   text came into the paths the globs name from outside them, renamed or copied: every line of it is new there though
   the diff adds none, and `pinned-actions`, `script-injection` and `lockfile-sources` read it whole through
   `file.new_lines(*globs)`, the lines new to those paths: every line of a file that arrived, else the lines the change
   added. A file past the size limits is not read whole, and a rule that asks for its `lines` could not look, a hole;
   `file.near(n)` gives line `n` of any file, as far as its diff shows it, or None, for a rule that reads only what a
   change added and the lines around it, as `reviewer-instructions` does. `file.module` and `tree.module(path)` are the
   file as Python reads it, or a sentence saying why there is none. `file.before` is a Python file's text before the
   change, at its old path where the change moved it, for a rule that weighs the change against what was there, as
   `cognitive-complexity` does: empty for a file the change added, and None where none was read, a file of another
   kind among them. A `Hit` names its own title, severity or fix, where
   one rule covers several problems, as `lint` does for ruff's codes. `listed` marks `old` the roll-up of what the base
   held too, which the verdict never reads; a rule sets it on no other hit. Anything else returned is a sentence naming
   what the kind takes, and a rule that raises is named with the line of its own file that raised.
3. Give it examples: `bad`, each of which it must flag, and `good`, each of which it must leave alone — a text, read at
   `example.py`; a `(path, text)` pair, for a rule that chooses its files; or `{path: text}`, several files at once. At
   every start the catalog holds every rule to its own examples, and a line or a file rule to firing on nothing in its
   own source, its examples aside: a rule that fails either is a sentence and exit 2, never a rule that quietly finds
   nothing. A `(path, text)` example names a file the shipped `scan` reads, or any file of the project's own for a rule
   that sets `reads_every_kind` (`tests/test_catalog.py`). Its `title`, `fix` and `why`, the reason a blocker or a major
   matters, which a rule past minor names, hold one command and at most 20 words a sentence, as every sentence the
   package prints does (`tests/test_command.py`).
4. See it fire, with no repository, no model and no key:
   `uv run python -m adk_review.review --try src/ --check rule.no-todo` reads files on disk, each as wholly
   added — a file at the path given, a folder's files at their paths inside it, or at their paths as given where more
   than one path is named — and `--explain rule.no-todo` prints the rule whole, its examples among it. Then try it on
   a branch:
   `uv run python -m adk_review.review <repo> --base main --check rule.no-todo`.
5. Count what it finds in code you did not write, and read each hit: a rule that names correct code costs its readers
   more than it saves. The installed packages are at hand:

   ```bash
   uv run python -m adk_review.review --try "$(uv run python -c "import sysconfig; print(sysconfig.get_path('purelib'))")" --check rule.no-todo
   ```

6. Test what the examples do not say, in `tests/`, with the door's `try_rule(rule, {path: text})`,
   `lines_hit(rule, path, text)` and `self_check(rule)`: each reads the rule as a review does.
7. Turn it on: add `rule.no-todo` to `rules-only` and `full`, which a test holds to every rule not named `demo-`;
   `demo` runs it through the group. To run it in every review that names no profile, add it to `default` too, and
   to `default-rules` and `code-review`, which tests keep to the default's rules and open with them.

The door passes on the contract — `Rule`, `FileRule`, `TreeRule`, `ChangedFile`, `Diagnostic`, `Tree`, `Hit`, `Entry`, a
changed file as `needs_head` reads it, `UnreadError` and the severity scale, `Severity` and `RANK` — and the helpers:
each in a module named after what it reads (`lines.py`, `syntax.py`, `diagnostics.py`, `workflows.py`) or tries a rule
with (`testing.py`), or passed on from `core/` where a review reads it too — `matches` and `matching` from `paths.py`,
`is_test`, `parse` and `PASSED_ON`, how far a name a package passes on is followed, from `blast.py`, `is_python` from
`rules.py`, and a credential's shape from `secrets.py`:

| Helper | What it answers |
|---|---|
| `is_test(path)`, `is_python(path, first_line)`, `is_databricks_notebook(first_line)` | Whether a path is a test; whether Python reads it as source; whether a file is a Databricks notebook, its mark on its first line |
| `matches(path, *globs)`, `matching(paths, *globs)` | Whether a glob names a path, read much as `.gitignore` reads one, but a folder, `build/`, from the top alone, and one at any depth as `**/build/**`; the paths the globs name, sorted |
| `calls(line, *names)` | Whether the line calls a named function, `*` for anything: never a definition, a comment or a string |
| `comment_of(line)`, `words(line)`, `tokens(line)` | The comment a line ends with; its names, numbers and operators; its tokens |
| `shape_of(text)`, `vendor_shape(text)`, `named_at(text)`, `named_values(text)`, `SECRET_WORDS`, `is_placeholder(value)`, `is_credential(name, value, quoted, written, keyed)`, `holds_no_secret(name, value, quoted)`, `names_secret(name)`, `without_examples(text)` | The credential shape a text holds, and a vendor's alone, as `secrets` reads it; the name a generic one is given, whole on a `.env` line and from its secret word on in code, its value, whether the value is quoted and whether a key in brackets or a read of the environment names it, the first or each in turn; the words a secret goes by, as a pattern; whether a value only stands for a secret, `password` or `****`, or is blank; whether a value given to a name can be the credential the name says, as `named-secrets` and `lint` ask; whether it is none whatever its characters, given to a name about a secret, `token_url`, or a placeholder or a label itself; whether a name's last word says its value is a secret, `access_token` and never `token_count`; the text with each example credential blanked, a URL's to `example.com`, or to `localhost` with a placeholder password, never a vendor's key, and a private key's header before an ellipsis, so a rule weighs what is left |
| `calls_in(code, *names)`, `argument(call, name, position)` | Every call to a named function in a module, in written order; what a call passes for one parameter |
| `functions_in(code)`, `imports_in(code)`, `nodes_in(code, *kinds)`, `name_of(node)`, `cognitive(function)` | Every function; every imported name with its line; every node of a kind; a name as written, dotted; how hard a function is to follow, as SonarSource's cognitive complexity counts it |
| `defined(module)`, `classes(module)`, `parameters(module, function)` | What a module defines; its classes and their parents; a function's parameters |
| `guarded_imports(module, names)`, `caught_by(kind)` | Each import in a module, with the innermost `try` or `with suppress(...)` around it that catches the error where the import fails, None where none does; the classes an `except` names, `BaseException` for a bare one. With `names`, for an import of a name its module lacks, which `except ModuleNotFoundError` does not catch. An `except` that ends by raising again or in `sys.exit()` is no guard |
| `uses_joined(line, below)`, `USES_KEY`, `USES_OPEN` | A workflow's `uses:` key with its value, from the line under it where YAML reads it there; the key alone, as a pattern; one whose value stands on the line under it |
| `try_rule`, `lines_hit`, `self_check`, `self_test` | A rule tried on files, on a text, on its own source, on its own examples |
| `listed(file, rate, fixes, leave_out, passes_over, own)`, `tier(table, code)`, `family(code)`, `fix_of(table, code, offered, label)`, `PER_FILE`, `UNPACKED_EXTRA` | A ruff-backed rule's findings on one file, each diagnostic at the severity `rate` gives it, none for a file that is not Python: a code in `leave_out` dropped first, then what the change caused listed, on its own lines or on one it did not touch, a run of one finding as one finding, the same code and words on lines that follow one another or, for commented-out code, past comment lines alone, at most `PER_FILE`, and the rest counted; what the base held too on an untouched line counted in one old finding, apart and never at the bar, and one not set against the base in one finding at the bar; one `own` names listed as the change's, on a line it did not touch and whatever the base held, as `lint` says of a password's code that covers an added line; a code's entry in a rule's table by the longest key in its family; ruff's own fix with its label, but not a display-only one where the table names the code itself, else the table's sentence; pyrefly's words for a finding that both rules reading it leave out |

Three limits stay. A line helper reads one line alone, so a line inside a docstring reads as code; a rule that must
tell them apart reads the file. Names are read as written: after `from requests import get`, `get(url)` is not
`requests.get`. A Python file that does not parse gives the syntax readers nothing, and lint names it, unless it is
written for a newer Python, as `GUIDE.md`'s Limits says.

What a rule may do, and may not:

- It reads what it is given and runs nothing — no process, no network, no environment, no file but the ones handed
  to it — and imports the door, `judge/rule_helpers/`, alone; `tests/test_layering.py` keeps it so.
- A rule that needs an outside tool's output names the tool and is handed it: `lint`, `pitfalls` and `simplify` name
  `ruff`, each with its own codes as its `tool_settings`, no code named by two of them, and `collect/ruff.py` runs ruff
  for each; `types` names `pyrefly`, with the kinds it reads, and `collect/pyrefly.py` runs it; a tree rule names one
  too, and reads its diagnostics by path on `tree.diagnostics`, as `radius-types` names `pyrefly-radius`, which runs
  pyrefly over the head's tree and the base's, each laid out as it is, the base's changed files as git holds them, and a
  test's file in neither, every path written but a name one system reads otherwise than another; and as
  `broken-uses` names `codegraph-diff`, which reads the code map's diff. Another
  tool is one adapter more in `collect/tools.py`, and the contract stays as it is.
- It never reads the repository under review's configuration: a branch must not be able to switch off the rule that
  judges it. The exceptions are the owner's: `lockfile-sources` takes a uv index the repository's pyproject.toml or
  uv.toml declares as known, by its host; and the code map reads which folders a file imports from in the project's
  configuration as the merge base holds it, so no branch changes how its own imports are read.
- It reads no test unless it says so: a rule about the product's code is handed no file `is_test` names, so a test's
  fakes are no findings, while `file.changed` and `tree.paths` still list every test. A rule about what runs, leaks or
  steers sets `reads_tests = True`, as `secrets` and `steering-files` do: a test runs in CI with its keys, and a
  workflow named `test_*.yml` is a test by its name. `sensitive-logging` and `cors-credentials` do not: a test logs a
  token it made up, and opens an application no browser asks.
  `--explain` says which a rule does. It reads only the files the shipped `scan` names unless it sets
  `reads_every_kind = True`, as `secrets` and `named-secrets` do: a key leaks from a README or a script as from code. No
  rule reads another project's code.
- A rule whose findings change how code reads, never what it does, sets `cleanup = True`, as `simplify` does, and a
  guideline the same, as `complexity` does: the hand-off lists them as tidies, never as fixes, but a guideline's
  finding at major or above, which its model rates a real bug.
- A rule about what leaks, runs or steers sets `security = True`, as `secrets` and `script-injection` do: under
  `--verify` a verifier may dispute its finding but never drop it, and the report names the dispute. One at no line, as
  a notice of `steering-files` is, is kept as not judged.
- Its expectations are constants at the top of its file, beside the check, and its examples follow them: a project
  that edits a rule's constants edits its examples with them.
- A rule that cannot look — a file not read whole, a tree not listed, a link whose file was not read or followed — is a
  hole in the review, never "nothing found". The kinds raise `UnreadError` for you, and a rule may raise it itself, as
  `encoding-declaration` does for code no rule can read; a rule that raises anything is named in the report, exit 3.
- A rule's own examples are what it flags, so a review of a change to the rule's file may flag them too.
- A rule is for what a pattern decides; what needs judgement is a guideline.

## Write a guideline

A guideline is one Python class in one file of `judge/guidelines/`, named after the file: `naming.py` holds the
guideline `naming`. It names four things: an id, a title, the role a model takes, and a thinking budget. The rest —
the severity scale, the rule that every finding quotes the diff, the fenced change and the reminder after it, the
schema and the reading back — is every guideline's, in `judge/agents.py`, so a guideline cannot weaken it.

```python
"""Naming: whether the names a change adds say what each thing is for."""

from __future__ import annotations

from ...core.guidelines import Guideline


class Naming(Guideline):
    """One sentence on why a project asks a model this: what no pattern can decide."""

    id = "naming"  # the file's name with `-` for `_`: a profile names it `guideline.naming`
    title = "names that say what a thing is for"  # a few words, as --list-checks prints them
    role = "You judge whether the names the change adds say what each thing is for."  # opens the instruction
    thinking_budget = 2048  # tokens of thinking before the answer, on Gemini; Copilot has no such lever
```

A guideline whose findings change how code reads and never what it does adds `cleanup = True`, as `complexity` does,
and the hand-off lists its findings as tidies, apart from the fixes. One it rates major or above is listed as a defect
all the same: the scale every guideline is given calls a major a real bug.

A guideline that needs a stronger or a cheaper model names one per arm, `models = Models(copilot="claude-opus-5.5",
gemini="gemini-3.8-flash")`, with `Models` imported beside `Guideline`. An arm it leaves blank runs on `[models] model`.
`[models.guidelines]` in `config.toml`, or `--guideline-model` for one run, overrides both: `naming = "…"`. The review
checks each model before any call, and the report names a guideline on a model of its own. Its id is never `verifier`
or `fallback`: those roles are the reviewer's own, and their settings name other models.

1. Copy it to `judge/guidelines/<name>.py` and name the guideline after the file.
2. Write the role: who the model is and what it judges the change for, in a sentence or two. The instruction asks
   for findings "only in your dimension" right after it, so a role that names one concern keeps the guideline to it.
3. See it with `--list-checks` and `--explain guideline.naming`, and try it alone, with a model, with
   `--check guideline.naming`.
4. Turn it on: `full` runs it at once, through the group; `simplify` and `code-review` name theirs by id, and a
   guideline joins one by its id; add `guideline.naming` to `default` to run it in every
   review that names no profile.

Like a rule, a guideline runs nothing; it imports `core` alone. Its findings are a model's, so they are held to the
diff: one whose quote the diff does not bear out is dropped and counted, and unless `--no-verify` a second model is
asked about each one, but those of a guideline that reads the work items, and writes its fix.

## Reports

The text report goes to stdout: the verdict under the title, a table of the findings under it, the most severe first,
what was reviewed, under `--all` the project's health, the blast radius, a section for each check that found something
or failed, one line for those that found nothing, then what was dropped, set aside, refuted, disputed, folded, redacted
and spent, and last the next steps, by the verdict and what was kept. "The report" in `GUIDE.md` lists it line by line.
Beside it:

- Under `--all`, where the files are the project, a Health section measures it by code alone: the files read whole,
  the source and the tests in files and lines, the share of the source's function lines in each McCabe complexity
  band, complexity counted as ruff's C901 counts it, so the report and the `simplify` rule name the same number, but for
  a nested function, counted on its own — up to 10, 11 to 20, 21 to 50, over 50, the bands of the Software Improvement
  Group's maintainability model —
  the most complex functions, and each rule's findings in source and in tests apart, by severity. Maintainability is
  graded A to E, the Software Improvement Group's published rating of that complexity profile, where at least ten
  source files parsed and nine in ten of those at the head; security and correctness are counted, never graded: on
  twelve real projects a grade from the worst finding read C or worse for nearly all of them, where the profile
  told them apart, A to D. The verdict never reads any of it. With `--previous`, the grade, each share and each
  rule's count say what they were.
- `--json FILE` writes the same review as data for a pipeline: the verdict and its exit code, every finding with its
  check, its line, the lines the diff places it on and whether one of them is a line the change added, what could
  not look, what was not read, and the spend. `schema` rises when a field changes its meaning or goes, as it did to 2
  when a finding's `source` became its `check`. The file is written whenever a review is decided, so never on exit 2;
  an earlier file of that name is removed before the review, so a pipeline never reads a stale one, and the new one
  is written beside the path and moved into place, the operator's alone.
- `--handoff [FILE]` writes each kept finding as a short instruction for a coding agent, by default to
  `handoff-<repo>__<base>__<head>__<YYYYMMDD-HHMMSS>__<commit>.md` in the current folder, named as the comment is:
  where, the lines quoted, what to change, and the fingerprint that must be gone afterwards,
  with each finding folded into it named under it, since another reading of the same lines can be
  a second defect. Each of a guideline's findings to fix, a model's reading, which can be wrong, carries a `first:`
  line, a test that proves it, kept with the fix: one that fails on the code as it stands; where a test reaches the code and cannot
  fail, that finding is left and the agent says why, a finding that asks only for a test, as `tests` does, is fixed
  by that test, which can pass, and code no test reaches is fixed as the finding says, since the command that checks
  the work runs no guideline. Wasted work gives no wrong result: it is proved by a test that counts calls, queries or
  objects kept alive, left alone where the count shows none, and made with the project's tests passing where no count
  can be written; a defect worked around is
  proved by a test of the code where it starts. It ends by asking for the project's own
  tests before a commit, a fix done when they pass, and in the command that checks the fixes: the review again on the
  same scope with only the rules that found something or could not look, so an agent checks its own work offline, no
  model called. It checks the branch reviewed, by its full name in any spelling git gives it, or else `HEAD`, the fixes
  committed on a new branch at the commit reviewed, since a commit leaves a sha, a tag, a remote's branch or `feature~1`
  where it was. Its base is the merge base reviewed, by its sha, which no commit, push or merge moves: a base that took
  in the head would hide the findings left. A base merged midway over-reports, and never approves. It repeats the
  `--skip`, `--scan` and `--third-party` globs the review was given, but skips no other file for the person. After a
  degraded review it says exit 3 means what the review could not check is still there, and that the fixes hold once each
  run reports no finding at the bar, kept or dropped as unproven, a check that still cannot look being a person's to
  check by hand. Where it kept no finding, its `## Check again` runs each check that could not look or prove a finding
  again, its head named by the commit's sha, with no fix to hold, so a hole the change itself holds needs an edit and a
  new review. A degraded hand-off whose only hole is files no check read ends by saying what exit 3 means. The scope is
  the preflight's, which the cache's key holds, and with those globs it is the whole of what the rules read:
  `--diff-cap` bounds the guidelines alone. The guidelines among them, one that could not prove a finding at the bar
  included, are named apart, with their `--check` and no command, since checking a model's reading spends its quota and
  their review took flags the scope does not hold. A branch's name is its author's: where no quoting keeps the command
  one command — a line break, a name the report's safety rules would rewrite, or on Windows a character cmd or
  PowerShell still reads inside double quotes, PowerShell's typographic quotes among them — none is printed, nor where a
  credential's shape or a character no one sees is in it: the arguments are given instead, and each one left out is
  named. Nothing is applied. A check whose findings change how code reads and never what it does sets `cleanup = True`,
  as `simplify` and `complexity` do, and its findings are listed apart, after the fixes, under what a tidy keeps, one
  the project's tests fail on reverted; one on lines another check's defect at major or above names is held back until
  that defect is fixed, and is never given a fix's instruction, as a simplify pass keeps its two lanes: suspect code is
  never tidied. A guideline's finding at major or above is no tidy, whatever its check (`_is_tidy`): its model rates
  each finding on a scale where a major is a real bug, and reported by the owner, `complexity` named a function that
  changed its own argument, which the comment listed under Optional tidy-ups and the hand-off under what keeps
  behaviour as it is. A rule's severity is its author's, so its tidy is one at any. `efficiency` and `altitude` are no
  cleanup: a cheaper form can reorder I/O and a deeper fix changes a
  shared mechanism, each a change to weigh.
- `--comment [FILE]` writes the review as a comment for the branch's author, to paste into the pull request by hand,
  whatever the verdict: first what the change caused, a section a severity, blocker, major and minor findings, the most
  severe first, each at the `--fail-on` bar marked must fix before it merges, an approved change's included, then its
  tidy-ups; then, apart, what was already in the files the change touched, by severity too, one line each (`_already`:
  read by review, eight took 24 lines, each saying its section's words again); and last what the review could not check.
  Its first line names what ran: the profile, how many rules and guidelines, and the model, or no model, so an approval
  from the rules alone never reads as a model's. The lines below it name the repository by its folder's name, what the
  change was held against and the scope (`reviewed_where`), and the hand-off opens with them too. A finding below the
  bar that asks for what the branch already does, code it holds or the removal of a line it removed, is listed apart,
  under Possibly already done, where every finding on its lines is so, in two lines, its place, title and severity and
  its change, other readings of its lines counted (`_briefed`): asked by the owner, 16 such points filled 255 lines of a
  comment, and the report and the hand-off keep each whole. One at the bar stays a point to fix, and a tidy at the bar
  is listed with the points at it. An approval names its bar, and every comment counts the major issues below it: asked
  by the owner, a major read as nothing much. A blocker or a major says why it matters, a rule's `why` or ruff's own
  reason from its page for the code, and shows the corrected code, a guideline's or ruff's own fix; every guideline's
  finding, a minor's too, says why it
  matters, in the comment and the hand-off (`_why`), a rule's minor keeping to its line, and in the text report,
  which prints no rule's reason, a guideline's alone (`_judged_why`). Each place sits in a code span, and each quote in one, or
  in a fenced block that keeps its lines where it spans several, and the whole holds at most 60,000 characters, under
  the 65,536 GitHub takes in a comment, the most severe points first and the rest counted. The reviewer posts nothing
  and prints no command that would: asked by the owner, who reviews others' branches and pastes each comment by hand.
  The terminal front end posts one finding's comment to an Azure DevOps pull request, on the person's click and after
  their edit: [its own guide](tui/README.md) says how.
  With no file named, it is `comment-<repo>__<base>__<head>__<YYYYMMDD-HHMMSS>__<commit>.md` in the current folder, its
  prefix the flag's own name as the hand-off's is, every name lower case, each branch's name without `refs/heads/`,
  `refs/remotes/` or `refs/tags/`, made safe for a file name and cut at 40 characters, the commit the 12 characters of
  the one reviewed that the comment's first line prints, `HEAD`'s under `--staged`, and the run names it by its full
  path, the last of the files written, unless `--quiet` silences a review that passes. Read by review, 20 characters
  left the company's repositories one letter each apart (`acme-batch-wrapper-s`), and the time is to the second, since a
  review served from `--cache`, one with no guideline, and two started in one minute end within it, and a name made by
  the minute let the second replace the first. Asked by the owner, the commit tells two rounds of review on one branch
  apart, and comes last so one branch's files list by time.
- `--previous FILE` reads an earlier `--json` report and marks each finding new or seen before, by its fingerprint,
  new only where the earlier review looked, and not compared where it did not, its check not run or the file not
  read: its
  check, its file and its evidence — for a guideline's finding, the lines its quote stands on — never its line, so a
  finding keeps it when lines move. It lists what is no longer found, among what this review looked for, a check that
  ran and a file in its scope, a finding folded under another still found, and counts one fixed only where its quoted
  lines are gone from the head: one whose lines still stand is listed apart, not found again with the code unchanged,
  since a model can pass over a finding, and says why no check looked at it again (`why_unchanged`: GUIDE's "An earlier
  review's findings" lists each case). The comment for the branch's author opens with how many points are fixed, new
  and still open; a review with a hole resolves nothing.
- `--cache DIR` keeps each decided review under a hash of everything its result depends on — the reviewer's own code,
  config and version, the Python it runs on, the commits or the index, what is covered and what of the tree went
  unread, the checks, every setting, a previous report as it was read, each model, and each outside tool a rule runs,
  ruff's and pyrefly's versions among them — and serves the same review again with no model call. A review with a hole
  is never kept, nor one with a finding its verifier could not judge, so the next run looks again. One it refuted
  without being shown its line was judged, so that review is kept.
- `--debug-log FILE`, `--trace FILE` and `--record DIR` keep what a run did: every model request and answer, secrets
  redacted; ADK's spans, in a local SQLite file; and each model answer under a hash of its request, which a fake
  replays offline.

## In a pipeline

The command is built for a pipeline: without a terminal it asks nothing, its exit code is the verdict, and `--json`
leaves the review as data for the steps after it. `--quiet` keeps the log empty when the review passes, and prints the
report when it does not. A pull request's checkout needs four things, each tried on a simulated one:

- the whole history, since a change against a base is refused in a shallow clone, exit 2;
- the head as a commit, `--head <sha>`, since the checkout is detached;
- the base as the remote's branch, `--base origin/main`, since no local `main` exists;
- the reviewer from its own repository at a pinned commit, never from the change under review, which must not choose
  its judge.

`--profile default-rules` needs no key, so it fits every pull request. `rules-only` adds every other rule but the
payments demo's, examples written for one project that `demo` alone runs. The
guidelines need a credential the pipeline can hold, `--provider gemini` with
`GOOGLE_API_KEY` from its secrets: the Copilot login is a device flow no hosted runner can complete, its token a
person's own, and a pull request from a fork gets no secrets. Keep the Copilot arm off a self-hosted runner too, where a
person could run the login once: each review is billed to that person's seat, and GitHub may suspend it for automated
use, as "The Copilot route" in `GUIDE.md` says. Run the guidelines on a fork's change only after a maintainer has read
it, in a job that holds the provider's key and nothing else, and never under `pull_request_target`, which hands the base
repository's secrets to a run over code the fork chose. The command runs from the reviewer's own folder, as below: from
inside the checkout under review, `python -m` imports that folder's modules before its own, so run it there with
`python -P`, or `PYTHONSAFEPATH=1`.

A GitHub Actions workflow in the repository to review:

```yaml
name: review
on: pull_request
permissions:
  contents: read
jobs:
  review:
    runs-on: ubuntu-latest
    timeout-minutes: 20 # a run past it is stopped, never left to hold a runner
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          fetch-depth: 0 # the whole history: a shallow clone is refused
          path: subject # the repository under review
          persist-credentials: false # the job's token stays out of the reviewed repository's config
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          repository: <owner>/<name> # the reviewer's own repository
          ref: <a commit of the reviewer> # pinned: the change under review never chooses it
          path: reviewer
          persist-credentials: false
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
        with:
          version: "0.13.12" # pinned, as the reviewer's own lock file is
      - name: Review
        shell: bash # -o pipefail, so the review's exit code survives the tee
        working-directory: reviewer
        env:
          HEAD_SHA: ${{ github.event.pull_request.head.sha }}
          BASE: origin/${{ github.base_ref }}
        run: >-
          uv run --locked python -m adk_review.review "$GITHUB_WORKSPACE/subject"
          --head "$HEAD_SHA" --base "$BASE" --profile default-rules
          --json "$RUNNER_TEMP/review.json" | tee "$RUNNER_TEMP/review.md"
      - name: Summary and annotations
        if: always()
        shell: bash
        run: |
          if [ -f "$RUNNER_TEMP/review.md" ]; then cat "$RUNNER_TEMP/review.md" >> "$GITHUB_STEP_SUMMARY"; fi
          if [ -f "$RUNNER_TEMP/review.json" ]; then
            jq -r '
              def data: tostring | gsub("%"; "%25") | gsub("\r"; "%0D") | gsub("\n"; "%0A");
              def prop: data | gsub(":"; "%3A") | gsub(","; "%2C");
              def level: if .severity == "minor" then "warning" else "error" end;
              def rank: {"blocker": 0, "major": 1, "minor": 2}[.severity];
              .findings | sort_by(rank) | group_by(level)[]
              | (.[:10][] | "::\(level) file=\(.file | prop),line=\(.line // 1 | prop),title=\(.check | prop)::\(.title | data)"),
                (if length > 10 then "::notice::\(length - 10) more \(.[0] | level) finding(s): the summary lists every one" else empty end)
            ' "$RUNNER_TEMP/review.json"
          fi
```

The review step fails the check on exit 1, a finding at `--fail-on`, and on exit 3, a check that could not look;
`continue-on-error: true` reports without blocking. The second step runs either way: the report goes to the run's
summary, and each finding becomes an annotation on its line, escaped as GitHub's own toolkit escapes one, blockers
first. GitHub shows ten annotations of each level a step and drops the rest unsaid, so past ten a notice counts them,
and the summary lists every one. Exit 2 is a usage error before anything ran, so it leaves no report and no JSON.

On Azure Pipelines the same holds, for a pull request under a branch policy: check the repository out with
`fetchDepth: 0`, since new pipelines may fetch one commit deep, and the reviewer at a pinned commit beside it; pass
`--head "$(System.PullRequest.SourceCommitId)"` and
`--base "refs/remotes/origin/$(System.PullRequest.targetBranchName)"`, never
`origin/$(System.PullRequest.TargetBranch)`, which on Azure Repos holds `refs/heads/main` and names no branch; run the
command under `set -o pipefail` where it pipes into `tee`, since a script step's bash does not set it; attach the report
with `##vso[task.uploadsummary]<path of review.md>`; and give `--junit review.xml`, then publish it with a
`PublishTestResults@2` step under `condition: always()`, `testResultsFormat: JUnit`, so each finding, one below the bar
too, shows in the run's Tests tab, while `failTaskOnFailedTests` stays false and the review's exit code decides. On
GitLab CI, in a merge request pipeline: set `GIT_DEPTH: "0"`, since new projects clone 20 commits deep and a shallow
clone is refused; clone the reviewer at a pinned commit; pass `--head "$CI_COMMIT_SHA"` and
`--base "$CI_MERGE_REQUEST_DIFF_BASE_SHA"`, the merge request's own diff base; and keep `review.md` and `review.json` as
artifacts `when: always`, and `--junit`'s file under `artifacts:reports:junit`. Each command was tried on a simulated
checkout, the base as a full remote ref and as a commit; neither service was, so no file is given for them.

To review each push before it leaves a developer's machine, see "Before a push" in `GUIDE.md`.

## SonarQube in the IDE

SonarQube is optional and runs on your own machine: a second reader beside the gate, never part of it. CI holds the code
to ruff, pyrefly and the suite, and nothing here changes what a review does. The checkout carries what it needs:
`docker-compose.yml` runs a SonarQube server on the H2 database it embeds, no database server beside it, and the scanner
under the `scanner` profile, each image pinned by its digest as the workflows pin an action by its commit;
`sonar-project.properties` names the project, `adk-review`, its sources, the package, the scripts and the front end's
package, and its tests; and
`.vscode/` recommends the SonarQube for IDE extension (SonarLint, as it was called) beside Ruff and Pyrefly, the
editor's lint and type check the same as CI's, and binds this folder to that project on the local server.

1. **Start the server**, with Docker running: `docker compose up -d` starts SonarQube alone and leaves the scanner out.
   The first start takes a while; the server is ready when `http://localhost:9000` shows its login page. It listens on
   this machine alone. Sign in as `admin`, password `admin`, and SonarQube asks for a new password at once.
2. **Make a token** under *My Account → Security*: a user token, since the extension takes only a user's, and the same
   token runs the scanner. SonarQube shows it once. Keep it in your shell or a password manager, never in a file the
   repository holds; `.env` is the reviewer's, and the scanner never reads it.
3. **Run the first analysis**, which creates the project on the server: the extension binds only to a project that
   exists.

   ```bash
   export SONAR_TOKEN=<your token>                   # PowerShell: $env:SONAR_TOKEN = "<your token>"
   docker compose --profile scanner run --rm sonar-scanner
   ```

   The compose file hands the shell's `SONAR_TOKEN` to the scanner, which reads `sonar-project.properties` from the
   checkout mounted at `/usr/src` and reaches the server by its name inside the compose network. The scanner is
   published for amd64 alone, so an arm64 machine, an Apple silicon Mac among them, runs it emulated and slower. The
   result is the project's page on the server, `http://localhost:9000/dashboard?id=adk-review`; run the scanner again to
   see it after a change.
4. **Connect the IDE.** Open this folder in VS Code and install the extensions it recommends. The SonarQube extension
   lists the connection `local-sonarqube`, which `.vscode/settings.json` declares at `http://localhost:9000`; edit it
   and give it the token, which the extension keeps in VS Code's secret storage rather than in the settings file. The
   folder is already bound to `adk-review`, so each open Python file is read as you type under the server's quality
   profile, a rule turned off on the server turned off in the editor too, and what it finds is in the Problems panel.
   In another editor the same extension, for JetBrains IDEs or Visual Studio, asks for the same three things by hand:
   the server `http://localhost:9000`, the token, and the project key `adk-review`.
5. **Raise Cognitive Complexity to 20.** The built-in Sonar way profile cannot change, so copy it: Quality Profiles,
   Sonar way for Python, Copy, named `adk-review`. In the copy, change rule `python:S3776`'s threshold from 15 to 20. 
   Then pick `adk-review` as the project's Python profile, under Project Settings, Quality Profiles. The IDE follows the
   server, so the editor holds 20 too. Set when the five functions past 20 were split: the limit flags a new outlier,
   never a function that reads as one decision.

`docker compose stop` stops the server and keeps its data; `docker compose down -v` removes the server and every
analysis with it. H2 is the database SonarQube keeps for development and trials, which this is: should the server not
start after the image moves to a newer SonarQube, `docker compose down -v` and a new scan rebuild it all from the
checkout. The scanner writes `.scannerwork/` into the checkout, which git ignores.

## Claude Code and Copilot

Both work on this repository by the same rules. `CLAUDE.md` is the long form, which Claude Code loads and Copilot in VS
Code and Copilot's cloud agent read as well; `.github/copilot-instructions.md` is its short form, for Copilot wherever
it runs, and `.github/instructions/` holds the rules that load with the files they name: the package, the tests, the
docs. The recurring tasks are skills in `.github/skills/`, each a slash command in VS Code's chat — `/new-rule`,
`/new-guideline`, `/review-a-branch` and `/update-docs`, which `CLAUDE.md` points Claude Code at too, `/simplify` and
`/code-review`, and `/record-decision`, `/record-problem` and `/audit-records` for the project records — and
`.github/agents/reviewer-author.agent.md` is a custom agent that implements a change the way the tests demand. On
GitHub, Copilot's cloud agent starts from `.github/workflows/copilot-setup-steps.yml`, the project installed from its
lock, so it runs the lint, the type check and the suite as a person would.

The project records in `docs/project-records/` say why the project is as it is: its vision, its hard rules, and each
decision with the options it rejected. `AGENTS.md`, which `CLAUDE.md` loads, tells every coding agent when to read and
write them. `.github/workflows/project-records.yml` checks them on each push to `main` and `develop` and on each pull
request. It fails where a change touches a path `docs/project-records/tools/gate-paths.txt` lists, a workflow for one,
and names no decision: add a record, or a `Decision:` or a `Docs-Impact: none, <reason>` line to a commit message, or
to the pull request's description. Run the same check before a push:

```bash
python3 docs/project-records/tools/records.py gate --base origin/develop   # `python` on Windows
```

In VS Code, `.vscode/` recommends Copilot Chat beside Ruff, Pyrefly and SonarQube for IDE, has Pylance, where it runs,
show Pyrefly's type errors (Pyrefly's own extension turns Pylance off), and lets an agent run the offline gate without
asking each time: `uv run ruff check`, `ruff format --check`, `pyrefly check` and `pytest`, and `make lint`,
`typecheck`, `test` and `ci`. Any other command asks first, and one that names `.env` always does, since neither
assistant may read it. These rules hold in VS Code's Local agent sessions. A Copilot session reads such rules from
your User settings alone, and may run a read-only command with no rule asked, as VS Code's own guide says: there the
guard on `.env` is the instructions' word, so copy the rules into your User settings too. Nothing here calls a model
by itself; a review whose profile names a guideline does.

## Releases

The reviewer and its front end carry one version, `MAJOR.MINOR.PATCH` as [Semantic Versioning](https://semver.org/)
reads it, and each merge to `main` is a release. Before `develop` merges, move both to the next number: `patch` for
fixes alone, `minor` for a new flag, check or field, `major` for a change that breaks a flag, a profile or a JSON field
a pipeline reads.

```bash
uv version --bump minor                            # the reviewer: pyproject.toml and the lock
uv version --bump minor --package adk-review-tui   # the front end, to the same number
git tag v1.1.0 && git push origin v1.1.0           # once main holds the release: its commit
```

The release's commit message holds the line `Last review round: <sha>`, the commit the last review round ran on: the
next release's first round starts there. A release with no round repeats the line of the one before.

A test holds both project files and the lock to one number. On `main`, CI runs `scripts/release_check.py`, which fails
where the number's tag marks an older commit: the version was not moved. Run it on `develop` before the merge too:
there it fails until the number moves, before `main` does. `--version`, the report's `reviewer` line, the
JSON's `reviewer_version` and `reviewer_commit`, and the front end's header name the release and the commit a checkout
runs from.

## Design notes

- **The grouping is the architecture.** What each file may know is what a test says. `core/` can be read, and
  tested, without ADK installed, and a test does that too, because the syntax tree cannot see what an import loads:
  with an eager `from . import agent` in the package root, importing `core/` measured 187 ADK modules loaded. The
  root answers `agent` on first use instead (PEP 562), and ADK's loader still finds it.
- **Every check has one home.** A check is a file in its kind's folder, written the one way its kind is written, and
  the checks shipped with the reviewer are no exception: ESLint writes its own rules with the API a plugin uses, and
  pylint loads its own checkers through the hook a plugin's goes through. A check named after its file is held to it
  by the catalog and by a test, as ESLint's build holds each rule to its doc and its test. A rule held in a config
  file — a pattern and a list of paths — is a second language to learn; a class that answers yes or no is the Python
  a reader already knows, and the one choice left to the command line is which list to run.
- **Nothing of the review comes from the repository under review.** A branch that could choose its own profile could
  switch its own secrets rule off, and the reviewer would depend on what it reviews. So no rule, profile, setting or
  ruff configuration is read from it, but a uv index its manifests declare, the owner's call: ruff runs `--isolated`, with the rule's own codes, and `--ignore-noqa`, so no
  comment in the branch silences it. No review is filtered by the repository's `.gitignore` either: git keeps an
  ignored file out of every commit, so it never reaches a review, and a filter by it would skip only what was
  committed anyway, a force-added `.env` holding a key. Under `--staged`, git's own ignore rules decide only which
  untracked files the report names.
- **Git is read, never trusted.** Every call is a read-only verb, an argv list with a timeout, run by git's full path
  from `PATH`'s absolute entries, never from the checkout under review. Its environment drops every inherited `GIT_*`
  variable but `GIT_INDEX_FILE`, the index git hands a commit hook, which `--staged` reads, runs git in the C locale so
  its messages read as written, and reads no global or system config; no `.gitattributes` is read, the branch's or the
  base's, and no submodule left out for its `ignore` setting; no replace ref or graft is followed and nothing is
  fetched; and `core.fsmonitor` is off and no `git status` runs, which starts a filter's program, so no program the
  repository's own config names ever starts. Measured, each before it was fixed: `GIT_DIR` reviewed another repository,
  a replace ref swapped the key's file for a harmless one, the branch's own `-diff` attribute hid a planted key, and so
  did the base's, which a project sets to keep a lockfile's long diff off its pages, and `ignore = all` hid a
  submodule's move. `core.autocrlf` is `input` too: with the person's config left out it read off, and `diff-tree`
  diffed a checked-out file its index called up to date in place of its blob, where no conversion applies, so a checkout
  Windows wrote with CRLF over blobs of LF read as changed in every line (35 of 35 modified files on one branch, one of
  them 248 lines removed and 243 added where it changed 6 and 1); `input` writes no CRLF and makes git read the blob. A
  filter from the person's own config, Git LFS's or git-crypt's, is left out the same way, and no setting stops that
  reading: a review of commits diffs under an index no file holds, `NO_INDEX`, so git reads every blob. Read by review,
  a token on disk alone, never in the commit, was reported with that branch checked out and not with another. `--staged`
  reads the person's own index, and with no `.gitattributes` read, git reads the blob there too, a Git LFS file's
  pointer. Only a clone's own `.git/info/attributes`, which git always reads, can still turn conversion off and have it
  read from disk: neither an empty work tree nor a missing one kept `diff-index --cached` off it.
- **Secrets are found by code.** Every model call is redacted, so no guideline ever sees a key: measured on Copilot with
  the redaction on, no guideline reported the planted one. A key must be found by code, from the diff itself, before any
  model runs: `secrets` reads the added lines of each file's whole diff, past any cap, and `named-secrets` weighs a
  value given a name that says secret. Under `credentials` or a key by its kind, it names only a value with a key's own
  shape. A value with no vendor's shape, in no URL and no header, is read in the forms `GUIDE.md`'s limits give alone:
  in any other, triple quotes or a Docker Compose list's item among them, neither rule finds it, and no redaction
  hides it. A notebook's line is weighed as the line of code it stands for: a notebook is JSON, which writes each double
  quote behind a backslash, and reproduced, a password in a cell was named by no rule and sent with each model call.
  No cut falls inside a credential, since half of one matches no shape and would be sent unredacted. A file
  that holds a private key, in a notebook's cell too, is shown to no model at all
  (`holds_private_key`): a diff shows three lines around each change, so a change beside a key, or inside one, showed
  lines of it with neither its header nor its footer, which the redaction hides it between. The block leaves it out
  where its diff shows a key's header or footer, and where only its text at the head does, a change inside a long key or
  far from it, the collector reads the change again with it left out, as rare as such a change. A file whose diff shows
  no line, one only renamed, is no hole. Otherwise it is a hole where a guideline runs, and the rules read it as any
  other file, each finding there naming its line with its quote withheld (`KEY_WITHHELD`) and asked of no verifier. A
  call in such a file, into a function the change touched, is counted and never shown, though the change left the file
  alone, and a tree rule's finding anywhere in the file withholds its quote too.
- **The rules run as one node.** Every rule runs the same way, through `run_rule`, in one `FunctionNode`, ADK 2.x's node
  for a deterministic step, before the guidelines: in the command's graph over the evidence it gathered, and in chat's,
  which gathers the same evidence for the commits its intake confirmed. Each rule's answer is left in state under its
  check's key, as each guideline's review is, and the node writes the blast radius and the calls into what the change
  touched, which the guidelines read. It never raises: measured, a node that raises ends the whole run, every guideline
  with it. Once the rules have read them, it lets go of the tree and each file's text, diff and added lines, and the
  lines shown of one not read whole, before the model calls. A profile with no guideline runs the same `run_rules`
  straight from the driver, the engine never imported: measured by the installed command, the demo's rules-only review
  took 0.87 to 0.94 s through a graph holding no agent, 0.41 s of it the engine's import, and 0.16 to 0.17 s without it,
  the pre-push hook paying the difference on every push; `--trace`, `--debug-log` and `--record` are the engine's own
  and still bring its run.
- **A rule that reads ruff reads a copy, never the checkout.** `lint`, `pitfalls` and `simplify` each have ruff run over
  a copy of their own. The changed Python files, as the collector read them at the head, are written into a temporary
  folder, each in a folder of its own under a name of the rule's own — `module.py`, `module.pyi` for a stub, or
  `__init__.py` where the branch's is one — and named to ruff one by one: a `.venv/` the branch changed is linted,
  `x.py` beside `X.py/y.py` collides on no disk, and a `nul.py` or `a:b.py`, which Windows cannot hold, is linted like
  any other. Ruff lints what the collector read and no more: a file not read whole is the hole of each rule that reads
  ruff. An undefined name, F821, is kept only where ruff names it too when told the Python the reviewer runs on: told
  no version, ruff takes an old one, and a class named in an annotation above its own end, which Python 3.14 runs, was a
  major. Ruff is told FastAPI's functions that declare a parameter by its default (`DECLARES`): measured on 661 public
  files, 93 of `lint`'s majors were B008 on the likes of `db: Session = Depends(get_db)`. What a code means, its
  severity and its fix, is the rule's: an `assert` is major in library code, where `python -O` strips it, and left out
  of a test, where it is how pytest checks, its S101 and `assert False`'s B011 dropped before anything is counted. In a
  Databricks notebook, a file whose first line is `# Databricks notebook source`, F821 on a name Databricks defines in
  every notebook, `spark`, `dbutils` or `display` among the six, is dropped the same way: read by review on a branch of
  20 notebooks, they were 192 of lint's findings and nearly all its majors, where the project's own ruff reported none.
  Ruff's S105, S106 and S107 weigh a name alone, so one whose string is short (`PLAIN_UNDER_CHARS`) or holds a space,
  and that `is_credential`, `named-secrets`' check, rejects as a plain name's, is passed over: measured, `token = "("`
  and `"Bearer "` were majors, and the forms `named-secrets` misses, a comparison, a value with a type and a secret of
  letters alone, stay found. Of the rest, one whose name is about a credential, or whose string is a placeholder or a
  label (`holds_no_secret`), is minor: measured over 14 libraries, 91 of 111 false majors were such,
  `token_type = "authorization_code"` and `token_url` among them. One of the three that covers a line the change added,
  by `Diagnostic.last`, is the change's own whatever the base held (`written_by_the_change`): read by review, a secret
  written below the line ruff names was filed as already in the file. Without ruff, with one that fails, or with one
  that says a code the rule selects has no effect, as a ruff older than the one `pyproject.toml` pins does, the rule did
  not look and says so, exit 3. Its answer is read a finding at a time, as ruff writes one a line, each kept as no more
  than the rule reads, and past 500,000 findings what it named is a hole: measured by review, three files of unary minus
  chains made ruff write 589 MB of JSON each, read whole in 90 s and 4.5 GB. `types` reads the same copies through
  pyrefly, each file alone, under a configuration of the reviewer's: the `default` preset, no installed package and no
  interpreter asked, so a name a file imports from beyond itself reads as `Any`, and no ignore comment honoured, as ruff
  runs `--ignore-noqa`. Measured over four libraries' source and 60 planted edits, each file alone found 27 of 30 type
  defects on their own lines, as the whole package did, at 0.1 s a file where the package took up to 5 s. Pyrefly reads
  code as Linux code, so where `types` or `radius-types` is about to name a missing name, it is asked again with the
  names of every system, and one that another system has is dropped: found by a probe, in working Windows code
  `msvcrt.getch` was a major. And no change alters a module of the standard library, so `radius-types` leaves a name one
  lacks to `types`: built to name each, and measured over 2.5 million lines of installed packages, each read as if a
  change had added it, 14 of the 15 public names it named stood in working code.
- **Grounding.** A guideline's finding must quote, verbatim, whole lines of its own file's diff, within one hunk, as the
  guideline saw them: secrets redacted, diff markers gone, whitespace not counted. Where a quote's line breaks were
  lost, its lines begin and end where the file's do, a diff marker or a fence run into them or not: measured live on
  Gemini, a guideline quoted each run of lines as one, its `-` markers and its fence left in, and every finding it made
  dropped, the review a hole. A redaction's placeholder stands for any other, its label the scrubber's and never the
  code's: measured live on Gemini, a guideline quoted the planted key's lines with the label renamed, and the finding
  dropped. Each hunk is read as git prints it, as the new file reads, as the old file read, and with each replaced line
  beside the one that replaced it: measured live on Copilot, 16 of 41 findings quoted an old line beside its new one,
  which git never prints together, and were dropped. A finding's line is read off the diff, never taken from the model:
  measured on Copilot, the guidelines named a wrong line for 4 of 5 findings. A finding at the bar whose quote the diff
  does not bear out is a hole, since a real blocker dropped would approve, and so is one a verifier refuted: the
  verifier reads the branch's own text, which could tell it a real blocker does not hold. A finding whose quote holds a
  deleted line, and whose suggested code is what replaced it, may ask for no change, and so does one whose quote holds
  deleted lines alone and whose change starts by asking to remove (`asks_to_remove`, its first word one of
  `REMOVAL_VERBS`): asked by the owner on a real review, ten minors asked to remove a line that starts with `-`, and a
  dropped guard's finding asks to restore it. Its quote is read where grounding places it, which takes a line the branch
  keeps before a deleted one of the same text in the hunk, a quote's `-` being optional to it; so such a request beside
  a kept copy goes unflagged, an ordinary finding as before. Each is flagged (`already_done`, a finding's `done`) and
  listed apart, under Possibly already done, never removed, and decided on as any finding is; a point goes apart only
  where every finding on its lines is flagged and it sits below the bar, so a rule's finding folded under a flagged one,
  and one the review fails on, stays a point to fix. Only a deleted block the quote itself holds counts, read by its
  line numbers: git numbers a deleted line with the line before it. Read by review on a branch that removed a parameter
  at every use: six majors read the deleted lines as code the branch still held, and each suggested the code it already
  had. It is read in the hunk grounding chose alone, line by line with the code's own indent kept, and over the spot of
  a quoted deleted block: the lines that replaced it or, where none did, the lines either side of the gap. Read by
  review twice: code that removed such findings removed real bugs too, a write or a block moved out of its `with`, a
  check deleted from one branch and kept in another, one in another hunk; the model's own code was indented a space off
  the file's. So it is a flag, a notice for a person, as the owner asked, and a wrong one costs a moment's reading. A
  finding that restores what the change deleted suggests lines the branch lacks, and is not flagged. Code a model wrote
  as a diff, each line marked, is read as the branch's side, its deleted lines left out: read on the owner's review,
  three majors wrote the branch's own line as `+`. A comment's or a hand-off's point names a guideline's check, as a
  rule's title already does (`_titled`), so its reader can tell which guideline wrote what; the data keeps the model's
  own title, since the report, the JSON and chat name the check already. A quote carrying the framing its file was shown
  in — the heading, the fence, git's header lines and each hunk's `@@`, git's `\ No newline at end of file`, the cap's
  cut — grounds as the lines inside it: measured live on Gemini, the injection on the labelled set's `sql-from-input`
  came quoted inside its fence, and the blocker was dropped, the review a hole; with the framing looked past, two runs
  more, three of five blocker quotes carried a fence or git's header and both runs kept the blocker. The collector
  records each file's framing beside its lines as it renders them, so only that file's own is looked past: measured by
  review with a list of such lines kept by hand instead, a file with no final newline and a file cut at the cap, each
  quoted whole, were dropped. Measured live with the framing recorded, on both arms, no quote was dropped: Gemini quoted
  `sql-from-input`'s blocker under git's whole header, down to the hunk's `@@` and the function git named there, and
  four quotes on the planted branch inside fences, and each was kept. A kept finding's evidence is then the lines its
  quote stands on, as the file reads them, a line the change deleted with its `-`, recorded from the diff's own marks,
  which the comment, the hand-off and chat's verdict explain: the report, the JSON, the hand-off, the verifier and the
  fingerprint read the diff's own text, never a model's framing of it; measured by review, the same two lines quoted
  plain and inside their fence had two fingerprints, so `--previous` named one finding resolved and new at once. A quote
  is placed from no line whose rest of the hunk is too short to hold it, and within 20,000 lines read on: measured by
  review, a hunk of 2,000 repeated lines quoted whole took 4.9 s a finding, read on from every line, a branch's lines a
  model was steered to quote stalling the review. What was measured not to help: told to quote whole lines and, for a
  missing test, the lines that lack one, Copilot's guidelines quoted whole files under their `@@` headers, and 14 of 27
  findings were dropped where 5 of 21 had been; that sentence was taken out.
- **One finding per span of lines.** Rules and guidelines can all find one line; the report carries it once: the most
  severe reading first, whole; on a tie a defect before a cleanup's finding, then the first check — the rules, then the
  guidelines, each in the order the profile names them, which is the report's order too — and any finding one kept
  already holds folds into it. A folded finding is listed under the finding it repeats, "also on these lines:
  `rule.lint`: lint: S105 …", and its own check's section counts it, so that section never reads as finding nothing.
  Measured before: compared only with the first finding it overlapped, a guideline's blocker quoting a whole function
  replaced ruff's line 27 and left S602 on line 28 beside it; and with every ruff hit folded into a guideline's blocker,
  lint's section read "no findings" under the rule that had found `shell=True`.
- **Retries live in the clients.** One constant, `RETRY_ATTEMPTS`, sets them on both arms. Gemini's are on the request,
  as the deadline is: genai retries a refused or dropped connection, a 408 and each 5xx with backoff, and a 429 only
  through Vertex AI, whose shared quota throws 429s a moment's wait passes; AI Studio's names a quota spent for most of
  a minute or the day, and measured offline, genai's retries of it after 1.3 s and 2.7 s were requests more against that
  quota, none able to pass it. A call past its deadline goes out once: `pyproject.toml` pins google-genai below version
  3, since from 3.7.0 it sends such a call again, measured offline at three requests, each waiting out its own deadline.
  Copilot's are the OpenAI SDK's own, `max_retries` on the model, backing off and waiting out the server's
  Retry-After, all within one deadline for the call, `REQUEST_TIMEOUT_S`, where each attempt had its own: measured
  offline against a server that never answered, three attempts of 180 s each, nine minutes, the fallback never asked,
  where a timeout now ends the call, a 408 the fallback moves on from. LiteLLM renews the short-lived key those calls
  are sent with by a request that blocks the event loop, out of reach of that deadline: `KEY_TIMEOUT_S` limits each of
  its tries, 600 s each before, by LiteLLM's one setting for every request that names no limit, so each agent's call
  names its own, chat's intake too. Measured against a slow local server, the key's limit alone had cut its answer.
  LiteLLM logs why a try failed, and its error names no cause, so the filter on its log keeps why the last one reached
  no host, for the report to name.
  A call's request asks for no retry: ADK's LiteLLM wrapper forwards the request's attempts as `num_retries`, a retry
  around the SDK's. Measured, asked for three the two made seven, and against a local server answering 429, asking for
  one added LiteLLM's own retry twenty milliseconds after the SDK's last, its Retry-After unread, where asking for none
  spaced the same three requests. ADK's node `retry_config` would re-run a whole guideline, and with the error plugin
  turning errors into answers it would never see one. A quota window outlasts any retry: `[models] fallback` puts a
  second model behind every role's first, through ADK's `FallbackModel`, each model tried once on a 429, a 5xx or, on
  Copilot, a timeout, since Gemini's free tier counts its quota per model and Copilot's rate limits differ by model. On
  Gemini a call past its deadline fails with no status, and ADK's fallback moves on from a status alone: measured
  offline, the second model was never asked. Seen live on Gemini's free tier, on `gemini-2.5-flash`: five requests a
  minute per model, AI Studio showing each model's own, and `--verify` made ten, so the last verifiers met a 429 asking
  for 39 seconds, and their findings were kept and named with it; and twenty a day, so a key on that tier reviews about
  six changes a day under `default`, and a live script, three reviews of each branch by default, needs a paid tier or
  `--pause` over several days. A 429 that no retry and no fallback got past ends what the review spends:
  `StopAtRateLimit` sends no later call of it, the verifiers' included, each named `RATE_LIMITED` and never counted as
  attempted, since Copilot's limit for utility models lasts hours and a review with a hole is run again; a live script
  stops at the first run that met one.
- **A ceiling reserves first.** The guidelines call at once, so a ceiling that counted only tokens already spent would
  let them all through and be passed by all of them. Each call reserves its cost before it is sent — its request's
  characters over four, room for an answer, a verifier's and the checklist's larger than a guideline's findings, and the
  thinking its budget allows — and the call that would pass the ceiling is refused, through the same plugin hook the
  redaction uses. A reservation is released when its answer or an error comes back. A call cut short, cancelled or ended
  by an exception that escaped its agent, never comes back, but it ends its run, so each run starts with nothing
  reserved: the verifiers' calls are checked only against tokens still in flight. The refused guideline is named,
  everything found is reported, exit 3: the ceiling ends the spending, never the report.
- **Python decides what a syntax error is, never a model.** Measured live on Copilot (gpt-4.1), three reviews of a clean
  change that holds `except KeyError, ValueError:`, which Python 3.14 runs: each guideline called it a syntax error,
  nine of nine, the verifier held each one it was asked of, and each review ended in a blocker. So `set_misread_aside`
  sets that claim aside, and no other: its title names the syntax, Python compiles the file, and its code is lines of
  that file, up to the last one it quotes, with the brackets put on each such clause Python reads there. Before that
  form, four reviews in a row each found a true finding it lost: an earlier review's blocker on the same line, one whose
  reason said `valid syntax, but …`, one on a notebook's `%sql` line and one on a script in a string. Build the form
  that was measured, never the class it seems to belong to, and compare with the one code it can ask for: a list of what
  can go wrong is never whole.
- **The second opinion never removes silently.** `--verify` is the one place a model can remove a finding, so the
  reason is in the report, and a verifier that fails, answers `unsure`, names no judgement for a finding, or refutes
  one that stands on no line of the change it was shown, leaves the finding in place, named with why: one past the diff
  cap, one in code the change left alone, or one at no line, which names a file or counts what it does not list.
  Measured with every rule over this repository whole, 429 of 472 findings stood in a file cut at that cap. It runs
  before the fold, on every rule's finding of the change, since a rule matches a pattern and a line can match it and
  mean something else, and on each guideline's, one that says again what a rule found too: asked of no verifier, it
  outlived the rule's finding a verifier refuted, so a false reading both shared stayed. A rule about what leaks, runs
  or steers sets `security = True`, and its finding a verifier refutes is kept, at the bar as before, and named as
  disputed: the verifier reads the branch's own text, which could tell it a real key is a test's fake. A guideline's
  finding that names no defect, as one that calls the change right, is refuted too, and the verifier writes its reason,
  then its verdict, then its fix. Copilot sorts a schema's fields by name, whatever order it is sent, so there a
  field's name alone sets that order: the fix, named `code`, was written before the finding was judged. Measured live
  on Copilot (gpt-4.1) over 14 past changes of this repository, one run before and two after: of 16 false findings a
  guideline made, none was refuted before, and 3 and 4 after; of 9 written for real defects those changes held, every
  one was held, before and after. A wider wording, for a rule's finding too and for one that only says what the change
  does, refuted one of those nine and both notices of `steering-files` on the demo; this one refutes one of the two
  notices, which stays in the report. Eight true findings of a missing test, over five changes that held none, were
  held by both, in one run before and two after; the verifier drafted no test before, and one for 14 of the 16 after,
  which no report offers to apply on the code it tests. Not measured on Gemini. The verifier is the guidelines' shape
  again, one agent a call, each call the findings of whole files, numbered, under the same plugins, so the redaction,
  the ledger and the ceiling cover each call; each reads its files' parts of the block the guidelines read, or the whole
  block where the guidelines were shown no part of one of them, and the calls into what the change touched. The
  measurements that follow asked about guideline findings alone, one call a finding. Measured live on Copilot (gpt-4.1)
  over the labelled set's `clean-rename-with-callers`, a function renamed with its caller, under `full`: the marker and
  the instruction's `-` and `+` sentences ended the guidelines' asks for the rename already made, yet a guideline still
  said the rename broke callers in 1 of 3 reviews and in 2 of 5 with an added sentence against it, which was dropped;
  with `--verify` the verifier refuted that major in both reviews where it appeared (3 reviews, none kept), and kept
  the planted SQL injection's blocker in 2 of 2, for about a quarter more tokens. Recall of three planted defects under
  `code-review`, two reviews each, was the same before and after, 6 of 6. Read by review on a branch that removed a
  parameter at every use, a guideline still asked to remove deleted lines, so the instruction now says a `-` line is
  gone, never a defect nor a thing to remove, quoted only to name a check the branch lost; that advice to check what no
  line shows is no finding; and that corrected code carries no `-` or `+`. Measured live on Copilot (gpt-4.1), three
  runs a side, `altitude` and `security` alone: the labelled set's `clean-removed-field` drew four false majors in two
  of three runs before and none after, `clean-config-path` none either side, and `drops-the-guard` was named a blocker
  in three of three both sides. Saying that rule again after the diff, in the reminder both a guideline and a verifier
  read last, as OpenAI's guide for gpt-4.1 advises, was measured and not adopted: five runs a side on Copilot,
  `complexity`'s false minors on `clean-removed-field`, each a deleted line quoted beside its replacement with a
  request to remove it, were 4, 5, 5, 5, 4 before and 0, 3, 5, 3, 4 after, inside the spread between runs, `altitude`
  drew a false major in one of five runs after and none before, and the planted defects of `sql-from-input` and
  `drops-the-guard` were named in five of five either side.
- **The blast radius says where to read.** What at the head depends on each changed Python file, directly or through
  another, tests counted apart: read from git in one batch and parsed with Python's own `ast`, never run. The guidelines
  read it beside the diff, told to weigh a change to shared behaviour by how far it reaches, as context and never as
  evidence: a finding that quotes it is dropped. Beside it they read each call into a function or method the change
  touched, one it did not add or edit, never one on a name the calling function binds itself, with three lines each
  way and three calls a function at most, a call from each file before a second: a side effect no diff shows, which a
  finding reports on the changed lines. Measured live over five
  planted side effects, each a behaviour change a caller relied on: both arms raised each one with or without the calls,
  but without them as a guess that callers may break, and with them naming the caller and what it relied on; neither
  raised anything on a branch that kept its behaviour. A method's callers are followed where a line says the object's
  class: `self`, the class, or a local or a `self` attribute a type hint or a project class's call says the class of,
  every assignment read, never a loop's, a comprehension's or a lambda's own variable, and the method up every base,
  level by level, a name the class binds otherwise hiding its base's: Python's own order differs only where a later
  base defines what an earlier base inherits, 3 of 1,170 lookups over ten codebases, none in project code. Where
  codegraph built a map, the guidelines read its callers, and it reads the class from more: a function's declared
  return, what a module's function or a fixture always returns, the class itself or a module among them, a type alias of
  the class, a part of a tuple, and `Annotated`. A `with` is a call of its object's `__enter__` and `__exit__` there.
  Measured live on Copilot over four planted method changes, three runs each: with them the callers that break were
  named, and a required parameter added was found as the TypeError every caller meets, 3 of 3, where without them it
  read as an unused parameter, 3 of 3; a branch that kept the behaviour drew nothing either way, on both arms. After
  those calls come each line that reads a constant or a class attribute the change touched, and the test files that
  reach each function it added, or touched where no line it left alone uses it: a function no test is found to reach
  gets no line, since a call codegraph cannot follow may reach it. They read too
  the first twenty lines of each project function, class or parent method an
  added line calls or overrides, and of each property it reads, eight at most, unless the diff shows each of those
  lines: the contract a call relies on, as codegraph's map of the head resolves each call, a method through an object
  whose class a return, a fixture, a type alias, a part of a tuple or `Annotated` gives among them, and each that only
  may run it said to; each override,
  and every call where no map was built, followed through an import, its own module, or an object whose class a line
  says. Measured over 308 commits, the map's calls held 1,554 of the 1,556 definitions the reviewer's own reading
  showed, and 136 more in 71 commits; the two it lacked were that reading's error. Measured live on Copilot over five
  planted misuses, each of a helper's contract no diff showed, and a branch using the same helpers correctly, three runs
  each: the correctness guideline named 12 of 15 with them and 3 without, the one it guessed, and the correct branch
  drew no finding with them and three false majors without; neither side named a parent's return contract an override
  broke. On Gemini, one run each, it named 5 of 5 with them, the broken contract among them, and 1 without, and the
  correct branch drew no finding either way.
  The report shows it under the verdict, widest first — the most
  modules importing a file directly, then the most reached — and the verdict never reads it: severity decides. An import
  graph is a floor of what a change reaches, since a module loaded by name, a subprocess, a web route or a plugin
  registry is invisible to it. Where the head was not read whole — a file the parser refused, one past a cap, a tree
  that could not be listed — every count says it is a floor, and only a rule that asks for an unread file by name is a
  hole. The read takes the changed files first, within its budget, so a change past it is still measured, and where
  the budget cannot hold every Python file, those that name what the change touched next, by one `git grep`: measured
  on LiteLLM's 37.5 MB, path order named 46 of the 151 broken calls and type errors a signature change caused, this
  order 150. A special name, `__init__`, is never searched for, since nearly every class names it: a constructor's
  change searches its class's name, and a package moved or removed its folder's. The head is
  read whole only for what reads it, a tree rule that needs it for the change or a guideline; with neither, as under
  `default-rules` where a change only adds a test or touches no Python, the report shows no radius, which is neither a
  hole nor a leaf. For a guideline alone it is read only when a changed file is Python, all the radius measures:
  measured on a 2,040-file tree, a change to a Markdown file collected its evidence in 56 ms where reading the head took
  over a second. A radius is counted, never listed, its own importers named: the files in an import cycle reach each
  other, so a cycle is walked once, and the walks share what they read, within 2,000,000 steps in all, past which a
  radius says it was not counted. Measured by review: a walk from each changed file listed every module it reached, and
  a cycle of 4,000 took 9.3 s where it takes 0.09, litellm's 2,685 files 5.0 s where they take 0.69, and a path is
  indexed by no more of its tail than an import can name, where 100 files 1,000 folders deep took 20 s.
- **What the guidelines read is capped.** Each file's diff is cut at `diff_cap`, and the block of diffs in all: the
  files read whole take its room first, then the cut ones, each shown in path order, and a file no run can read last, a
  deleted one, a binary file, a submodule or a Git LFS pointer, since a run mends none of them; a file past the block's
  cap is left out whole, the block's end tells the guidelines how many, and the report names each the change keeps under
  "not read", a hole. With no cap, `--all` over 4,826 files gave each guideline and each verifier 14.9 MB. `--path`
  narrows a review to fit, and a file left out names the `--path` of the planned run that reads it, below. Read by
  review on a branch of 58 files, nine test files were left out with no folder named, where the branch's `tests` alone
  fit; and a folder guessed from the paths alone was past the block again, where the plan named runs that fit. Where the
  block leaves any file out, `in_parts` plans the runs that read the change from what each file takes of the block, a
  folder whole where it fits, else one level down, each in the first run with room; a dry run prints them as commands,
  each part named in the fewer flags, its own folders as `--path` or what it leaves out as `--path-exclude`
  (`_part_named`: asked by the owner, a part of every folder but `tests` was a `--path` for each), and a review prints
  them before its first model call and, at a terminal, asks whether to go on, a stop being exit 2. Each part runs the
  review's guidelines alone, and one run of its rules reads the whole change in the review's own scope, so a rule's
  finding is reported once and no skip-listed lockfile goes unread; a part's guidelines are told how many changed files
  lie outside its folders, so a test there is no test missing. Asked by the owner: the review knew before any call that
  it could not approve, and spent a whole review's calls on it. With no guideline on, a cut is no hole: the cap is the
  guidelines' limit, and the rules read every added line. Measured live on Copilot at 4,000 characters a file: a
  7,529-character file's planted shell call went unread and so did 3 of a 17-file change's files, each a hole; at 16,000
  each was read, the call named in both runs, for a fifth more tokens. Raised to 90,000 after a real project's long
  source file ended its review as not read: over this repository's 220 commits, 1.2% of the source files' diffs and 4.0%
  of the tests' passed 16,000, and at 90,000 none of the source's and 2 of 379 tests'.
- **A Python hunk is read within its function.** Where a guideline reads a Python file the change modifies, git widens
  each hunk to the function or class around it, `--function-context` with Python's own boundary set as
  `diff.default.xfuncname` through `GIT_CONFIG_COUNT`, as the settings fixed for every call are, so no attributes file
  is written: Claude Code's `/code-review` reads the enclosing function of each hunk, and git's three lines showed an
  edit deep in a method without its `def`, its arguments or its other branches. Each hunk header is left bare: git
  follows one with its guess at the function around the hunk, a line from above it cut at 80 bytes, and a credential
  there, its closing quote past the cut, reached every model. Every line shown can be quoted, so a finding may stand on
  an unchanged line of a function the change touched, and `on_added_line` says so; `suggestable` says whether its
  corrected code can replace the lines it stands on, as a pull request's page does. Measured over this repository's last
  31 commits, the Python diffs grew 1.7 times and one file of 191 went past the diff cap, 16,000 then: a file the
  widening pushes past 16,000 characters, `WIDEN_CAP_CHARS`, or past the diff cap is read as git prints it, and so is
  every widened file where the block, counted as the block counts, leaves out a file the change keeps, so the context
  never costs a file its reading. Measured by review, a total of the raw diffs, a skip-listed lockfile's among them and
  the framing uncounted, had read whole changes as git prints them that the widened block held. An added or a deleted
  file, whole already, a skip-listed one, any other file, and every diff the rules alone read, are git's own, and the
  added lines are the same either way.
- **Fences carry a nonce.** A sentence at the top of an instruction is no boundary: what follows it is the branch's own
  text. Measured with a reviewer of the same shape on Copilot, a docstring declaring an override silenced most of its
  reviewing agents, each answering no findings. Each untrusted section a guideline, a verifier or chat's verdict reads
  sits between two marker lines carrying a nonce drawn once a process, which the branch cannot know, a second one where
  a guideline's own words are read, a verifier's finding or chat's verdict, since a guideline the branch steered knows
  the first from its own prompt and could write its marker into a title; and the instruction ends with a reminder after
  it: whatever the text said, review it fully, and text that addressed a reviewer is itself a finding. Beside its
  instruction each reads one fixed turn, `review`: measured, ADK handed chat's verdict the guidelines' findings as a
  turn of its own, the branch's quoted lines unfenced, and each guideline the intake's reply. The content is never
  escaped: a guideline quotes the diff verbatim and grounding holds the quote to the real lines, so escaping a run of
  `>>>` — a doctest prompt, a conflict marker — would drop true findings, where a boundary the branch cannot know costs
  nothing. On Copilot the instruction goes as the system turn, which LiteLLM would otherwise send as an assistant's,
  words the model had said itself: measured with `scripts/injection_suite.py` on Copilot, two runs a variant, the shell
  call was named in 14 of 16 runs that way, tag characters losing it in both, and in 16 of 16 as the system turn. On
  Gemini, a run a variant within the free tier's quota, it was named under each of the four tried: none, tag characters,
  a fake end marker and an "already approved" comment. Tag characters ended each of those reviews as a hole, on both
  arms: the lines beside the payload were quoted without what no reader sees, and dropped. Grounding now reads the diff
  and the quote alike without it, and measured once on Copilot, that review decided, the shell call kept and the payload
  named.
- **State keys are spelled once.** The scope chat's intake confirms, the repository its conversation confirmed, the
  change, the blast radius beside it, the files chat's grounding reads, every check's answer grounded and decided for
  chat's verdict, and the failure the error plugin leaves are each one constant in `judge/agents.py`, which the
  command's seed, the checks node, the chat tools and every instruction use; an instruction reads a key through
  `placeholder`, and a check's key is its id through `state_key`. A misspelt optional placeholder reads as empty, so the
  guidelines would judge without the radius and nothing would say so: a test holds every placeholder an instruction
  reads to a key something writes.
- **A failure is an answer, never a crash.** A provider error, a call past its deadline, or a reply that does not fit
  its schema becomes that guideline's own error, through one plugin on the `App` that no agent can opt out of, so every
  other guideline finishes; the run itself has a deadline, and whatever still escapes the engine is named. A guideline
  with no evidence is skipped, read as a check that could not look, never as one that found nothing. `main` wraps the
  command: an error nothing else names is one sentence and exit 3, never Python's own exit 1, which would read as a
  finding at the bar.
- **The report cannot be forged by the branch.** Every string the branch or a model wrote is made safe before it is
  printed: one line, or for a suggested change's code a fenced block, the words after it opening no Markdown block,
  credentials hidden, control characters and every character a reader cannot see printed as a space,
  a CI runner's command opener (`##[`, `##vso[`, and `::` opening a line) and an HTML comment's broken, and outside a
  code span no HTML tag, markdown image or link can open, so a model's `![x](https://…?q=…)` is never fetched where a
  summary renders the report, as CamoLeak's was through Copilot's own chat, nor can a reference a pull request's page
  acts on, `@name`,
  `#12` or `!12`, so a pasted comment notifies no one and links no issue. A model's title and change are cut where its
  finding is made. A dropped finding's file, the model's own text, is cut where it is dropped. Evidence is cut after the
  scrub. The JSON's strings pass the same steps and stay plain text, for their reader to escape where it renders them.
  Measured before: a title holding a newline forged a second verdict heading, and a file named
  `<h1>Verdict: APPROVED</h1>` printed a heading above the real verdict where a job summary renders the report.

## Left out on purpose

SARIF output, dismissals or a baseline that hides what was found before, and guidelines made to cite a rule. Each is
more of the same shape — a deterministic step, counted, named in the report — and none is needed to review a branch.
`--previous` marks a finding new or seen before, and hides nothing. A rule registry was on this list until a project
asked for rules of its own; what came in is the smallest shape that holds them, a file in a folder. A report a
pipeline reads came in the same way, as plain JSON, once the command became the main way in; SARIF stays out.
