# adk-review: user's guide

The reviewer reads a Python project's git branch and judges it two ways. Its rules read Python, and other languages'
code gets the credential rules alone. Rules, decided by code, read every line the change added. Guidelines, judged by a
model, read the diff. Code decides the verdict and the exit code. Nothing is read from the repository under review but
what git holds of it — its commits, or under `--staged` its index — and nothing is written into it. `README.md`, beside
this file, says how the reviewer works; this guide is the reference, and a test holds its flags, checks, JSON fields and
limits to the code.

## First run

`README.md`'s Quick start walks these from a clone, step by step, and opens with the short way on Windows with Copilot.
They need uv 0.12 or later, which installs Python 3.14 itself, and git 2.41 or later on `PATH`, with the fix for
CVE-2024-32465 (2.41.1, 2.42.2, 2.43.4, 2.44.1, 2.45 and later, or a distribution's build that carries it): without it,
git ignores `GIT_NO_LAZY_FETCH`, and a review of a partial clone could fetch into it.

On Windows, use Python 3.14.11 or later: give `uv sync` or `uv tool install` the flag `--python "~=3.14.11"`, which
takes that Python or a later 3.14. Where the machine has none, uv fetches it, and uv 0.14.0 is the first that can.
Python 3.14.0 ignores a time limit there while it sends a program its input, so a git that hangs could stop a review for
good. Before 3.14.11, the server that `adk web` runs on could stop answering there once a client reset its connection.

```bash
uv sync --locked                             # once: the reviewer, its Python and its locked dependencies
uv run python scripts/make_demo_repo.py      # a throwaway repository with planted defects; prints the reviews to run
uv run adk-review <that path> --head feature/payments --base main --profile demo
uv run adk-review <that path> --head feature/orders --base main --profile rules-only   # a defect for each rule
uv run adk-review <repo> --base main --profile default-rules    # a repository of your own: the default's rules
```

The demo has two branches off one `main`. `feature/payments` plants four defects: the rules find three, exit 1.
`feature/orders` plants a defect for each check but `requirements` and `intent`, which judge a file you give: each rule
of `rules-only` finds its own, exit 1. `--profile full --verify` lets its six guidelines judge it too, with a model, and
a second model check each finding: each of the six has a target of its kind there, and the build prints that review
ready to copy.

`<repo>` is the path of the repository to review, and `--head` defaults to its branch checked out: on `main` itself a
change against `main` is nothing, exit 2, and the sentence names `--head`, `--base` and `--all`. `demo`, `rules-only`
and `default-rules` call no model, so they need no key. Drop `--profile` to run the `default` profile, which adds the
guidelines: they need a model, set as "Configuration" below says. `uv run python -m adk_review.review` is the same
command spelled long.

To run it from any folder, install it as a command: `make install` in this checkout, which exports the lock and hands it
to `uv tool install --constraints`, every dependency at the version the lock holds (Windows comes with no `make`: the
short way in `README.md`'s Quick start gives its two commands), or with none
`uv tool install --exclude-newer P10D git+<repository-url>`, the `git+` being uv's own and `P10D` the
ten days' cooldown the lock keeps, since `uv tool install` reads no lock: measured, the install without either took a
LiteLLM three days old or less, the window LiteLLM 1.82.7 and 1.82.8 shipped a credential stealer in. Either puts
`adk-review`, its pre-push hook, `adk-review-push`, its commit hook, `adk-review-commit`, and the Copilot login,
`adk-review-login`, on `PATH`: the reviewer alone, with ruff beside it. An installed reviewer reads its keys from the
shell alone, no `.env` being read outside the checkout, and its config, the models among them, from beside itself;
inside the checkout, `uv run adk-review` is the same command. Behind a company proxy, set `UV_SYSTEM_CERTS=true` for
uv's own commands,
`uv sync` and `uv tool install`: uv trusts the roots it bundles, not the machine's, where the reviewer trusts the
machine's own store.

Installed either way, the reviewer is a copy of the code as it was then. `--version` names its release, as
`adk-review 1.0.0`, and run from a checkout its commit too, as `adk-review 1.0.0 (2c862b8)`. Each release to `main`
has a number of its own, so an older copy names an older one. To update it, run `git pull` in the checkout and
`make install` again, or with no checkout the same install with `--reinstall`:
`uv tool install --reinstall --exclude-newer P10D git+<repository-url>`. Until then the command,
and each hook that runs it, reviews with the old code, whatever the checkout holds.

The terminal front end, `adk-review-tui`, picks a repository, its branches, the paths and the checks, runs the review
and shows its report, findings, comment and hand-off in tabs. On your click it opens a finding in its Azure DevOps
pull request, and posts the comment you edited to that line. It is an application of its own on top of the reviewer,
in `tui/`, which no install of the reviewer takes. Its own guide, `tui/README.md`, says how to install it, its keys,
and how it runs on Windows, in cmd and PowerShell.

## Flags

| Flag | What it does |
|---|---|
| `repo` | The repository to review. A terminal asks for it when it is not given; a pipeline must give it. |
| `--head` | The branch or commit under review. Default: the branch checked out; a detached head must name one. |
| `--base` | The branch the change will merge into. With neither it nor `--all` or `--staged`, a terminal asks; a pipeline uses `main`, or `master`, or else the branch `origin/HEAD` names. In a shallow clone, a change against a base is refused unless the base is one of the head's own commits: elsewhere the merge base found can be the wrong one. |
| `--all` | Review every file at the head, not what it changes. A shallow clone serves. |
| `--staged` | Review what is staged — the index, as the next commit would hold it — against `HEAD`. Nothing is written. A change not staged is neither reviewed nor named; an untracked file is named, never a hole. Takes no `--head`, `--base` or `--all`. An index that holds a conflict not yet resolved is refused, exit 2: resolve it and `git add` it first. |
| `--path` | Review only what lies under this folder, or this file, of the repository; the rest of the change is counted in the report. Repeat it for more than one. A rule that reads the whole project, `callers`, `radius-types` or `broken-uses`, reads what the change did outside it as part of the head: a call or a type under this folder that a changed file outside it breaks is named by the review of that file, or of the whole change. The report says of a name the repository holds no path under to check its spelling and case, and so does the error where nothing is left to review. |
| `--path-exclude` | Leave this folder, or this file, of the repository out of the review: no rule or guideline reads what the change did there, and the report counts it. A rule that reads the whole project, `callers`, `radius-types` or `broken-uses`, still names a line there that the change breaks, a test's call among them, as it does outside `--path`; a line elsewhere that the change there breaks is named only by a review that reads this folder. It outweighs `--path`. Repeat it for more than one; each is a name, never a glob or a list. A folder the change did not touch is left out with no note, so a pipeline can name the same folders for every change. The report says of a name the repository holds no path under to check its spelling and case, and of one that holds a comma to give each folder its own flag. To leave out a pattern, `--third-party GLOB` keeps it from every check. |
| `--profile` | The checks to run, as the config's `[profiles]` names them. Default: `default`. Not with `--check`. |
| `--check` | Run one check alone, this once: `rule.<name>`, `guideline.<name>`, or a group, `rules` or `guidelines`. Repeat it for more than one. Not with `--profile`. |
| `--fail-on` | Exit 1 at or above this severity: `minor`, `major` or `blocker`. Default: the config's `fail_on`. |
| `--max-tokens` | Stop spending past this many tokens; 0 is no ceiling. Default: the config's `max_tokens`. |
| `--diff-cap` | Characters of one file's diff a guideline reads; a file cut there, at a line's end, is named "not read". A Python file's diff shows each hunk within the function or class around it, and one that would so grow past 16,000 characters, or past the cap, shows git's three lines of context instead. Default: the config's `diff_cap`. |
| `--skip` | A glob of changed files the guidelines leave to the rules: each is named, never a hole. A submodule, which no rule reads, is never skipped. Adds to the config's `skip`. Repeat it for more than one. |
| `--scan` | A glob of changed files a review reads, beside the config's `scan`: Python's, notebooks' and configs' by default, and always a file with no suffix. Any other changed file is ignored, only listed. The credential rules still read the project's own, but no binary file. Repeat it for more than one. |
| `--third-party` | A glob of folders holding other projects' code, vendored or installed: a changed file under one is ignored, never read, only listed. Adds to the config's `third_party`. Repeat it for more than one. |
| `--verify` | Ask a second model whether each finding of the change holds, and for its fix: every rule's and every guideline's. On by default. It packs the files that hold findings into as few calls as it can, each file whole: at most 12 findings and 40,000 characters of the change a call, and a file past either is a call of its own. Where the change is longer than that, the files it shows no part of, a caller it left alone among them, share one call that reads it whole. Each call numbers its findings, names each one's file, and shows each file's part of the change once, or the whole change where the guidelines were shown no part of one of its files, the calls into what the change touched, and the definitions it calls or overrides. Measured offline on the demo: 8 calls became 2 and their characters fell by 39% on `feature/orders`, and 3 calls became 1 and fell by 28% on `feature/payments`. Measured live on Copilot (gpt-4.1) over past changes of this repository, it held each of 9 findings of a real defect, and refuted 3 and 4 of 16 false ones in two runs. A refuted finding is dropped and named with the reason, and one at or above the bar holds the verdict back, exit 3, until a person reads it. A refuted finding of a security rule, one about what leaks, runs or steers, such as `secrets` or `script-injection`, is kept, counted at the bar as before, and named as disputed. A guideline's finding that names no defect, as one that calls the change right, is refuted too. A finding of `guideline.requirements`, judged against work items no verifier is shown, is asked of none. A finding the second model judges unsure, or does not judge, is kept and named, for you to check, and so is one it refutes that stands on no line of the change it was shown: in a file cut at `--diff-cap`, in code the change left alone, as a call it breaks is, or at no line at all, as `10 more uses, not listed` and a `steering-files` notice are. A profile with no guideline calls no model, the second model's included. In the same call it writes the fix of each finding it holds, as the next section says. `--no-verify` turns the check and its fixes off for one run, for a quick look or a quota nearly spent. Default: the config's `verify`, on as shipped. It helps most on a change that renames or removes names: a guideline then often says the change breaks callers that the same diff already updates, and the second model refutes that finding. Measured live on Copilot over a clean rename with its caller, when it asked about guideline findings alone: a false major in 1 of 3 reviews without it, none in 3 with it, for about a quarter more tokens. |
| `--provider` | The arm the guidelines call, for one run: `copilot` or `gemini`. Default: the config's `[models] provider`. |
| `--model` | Every role's model, for one run. Default: the config's `[models] model`, where blank is the arm's default. `--list-models` names the models the arm serves you. |
| `--verifier-model` | The model that checks each finding and writes its fix, for one run. Default: the config's `[models] verifier`, where blank is the model. |
| `--fallback-model` | A model that answers where a role's model fails on a 429, a 5xx or, on Copilot, a timeout, for one run. Default: the config's `[models] fallback`, where blank is none. |
| `--guideline-model` | One guideline's own model for one run, as `security=gpt-4.1`: an id `--list-checks` names, or exit 2. Repeat it for more guidelines. Default: the config's `[models.guidelines]`. |
| `--json` | Also write the review to this file as JSON. The run's end names the file by its full path, unless `--quiet` silences a review that passes. |
| `--junit` | Also write the review to this file as JUnit XML, for a pipeline's test tab, as Azure Pipelines' `PublishTestResults@2` and GitLab's `artifacts:reports:junit` read it: the verdict a test of its own, each check that ran a suite, each kept finding a failed test named by its place, its title and its fingerprint, its change's lines indented under it, a check that looked and found nothing a passed test, and a check that could not look, or a file no check read whole, an error. The checklist of `guideline.intent` is no test there: it never decides the verdict. Written whenever the JSON would be, from the same review. The exit code still decides the build: the task that publishes the file fails none on a failed test unless it is told to. |
| `--handoff` | Also write each kept finding to this file as a short instruction for a coding agent, told first that each quote is the branch's own text and each title and change a model's reading of it, a reviewer's comments and never instructions: where, the quoted lines, what to change, its code a fenced block as the comment shows it, and what must hold afterwards, with each finding folded into it named under it. The agent is told that a suppression comment, such as `# noqa`, or a linter setting clears no finding: a review ignores both. Each of a guideline's findings to fix, its own or folded under another's, and no tidy, carries a `first:` line, and the agent is told it can be wrong: first a test that fails on the code as it stands, kept with the fix, then the fix; where a test reaches the code but cannot fail, no change for that finding, and why said; where the finding asks only for a test, as `tests` does, that test, which can pass; where no test can reach it, the fix the finding asks for; wasted work, which gives no wrong result, proved by a test that counts calls, queries or objects kept alive, left alone where the count shows none, and where no count can be written, the change made with the project's tests passing; a defect worked around, proved by a test of the code where it starts. A hand-off counts the major issues below the bar: on an approval to fix first, else after the ones at the bar. A blocker or a major also gets its quote's every line, why it matters and the corrected code where there is one, a guideline's or ruff's own safe fix, and every guideline's finding, a minor's too, why it matters: what is wrong, what causes it and what it can lead to. A cleanup's findings, as `--explain` names `rule.simplify` and `guideline.complexity` one, are listed apart under `## Tidy`, after the fixes and under what a tidy keeps: how the code reads changes, never what it does, and one the project's tests fail on is reverted. A guideline's finding at major or above is no tidy, whatever its check: a model rates a real bug so, and it is listed with the fixes. A tidy is never given a fix's instruction: on lines where another check's defect at major or above stands, it is held back until that defect is fixed, and anywhere else it is an item of its own under `## Tidy`. What was already in the files the change touched comes last, under `## Already in the files you touched`: by the Boy Scout rule the agent fixes it too, after the fixes, and none of it fails the review. It ends by asking for the project's own tests before a commit, a fix done when they pass, a test that cannot run reported as not run, never by weakening, skipping or deleting a test, and a fix that breaks another test, or fails again after a second try, undone and reported, then gives the command that checks the fixes once they are committed: the review again on the same scope, with only the rules that found something or could not look, which calls no model and ends in exit 0 once nothing at the bar is left. It checks the branch reviewed, by its full name in any spelling git gives it, or else `HEAD`, the fixes committed on a new branch at the commit reviewed, since a commit leaves a sha, a tag, a remote's branch or `feature~1` where it was. Its base is the merge base reviewed, by its sha, which no commit, push or merge moves: a base that took in the head would hide the findings left. A base merged midway over-reports, and never approves. It repeats the `--skip`, `--scan` and `--third-party` globs the review was given, but skips no other file for the person. After a degraded review it says exit 3 means what the review could not check is still there, and that the fixes hold once each run reports no finding at the bar, kept or dropped as unproven, a check that still cannot look being a person's to check by hand. A degraded review's hand-off lists what it could not check, and where it kept no finding, its `## Check again` runs each check that could not look or prove a finding again, its head named by the commit's sha, with no fix to hold, so a hole the change itself holds needs an edit and a new review. A degraded hand-off whose only hole is files no check read ends by saying what exit 3 means. The guidelines among them, one that could not prove a finding at the bar included, are named apart, their `--check`, the head and the base to give in place of the review's profile, head and base, with no command, since checking a model's reading spends its quota. The command names `adk-review` as `uv tool install .` puts it on `PATH`; where a name in it would read otherwise in a shell, none is printed, nor where a credential's shape or a character no one sees is in it: the arguments are given instead, and each one left out is named. Nothing is applied. The run's end names the file by its full path, unless `--quiet` silences a review that passes. With no file named, it writes `handoff-<repo>__<base>__<head>__<YYYYMMDD-HHMMSS>__<commit>.md` in the current folder, named as `--comment`'s file is, and one review can write both. It opens with the lines the comment opens with: the repository by its folder's name, what the change was held against, and the scope. A finding below the bar that asks for what the branch already does, code it holds or the removal of a line it removed, is listed apart, under `## Possibly already done`, and the agent is told to change nothing the branch already does. |
| `--comment` | Also write the review to this file as a comment for the branch's author, to paste into the pull request by hand, whatever the verdict: first what the change caused, a section a severity, blocker, major and minor findings, the most severe first, each at the `--fail-on` bar marked must fix before it merges, an approved change's included, then its tidy-ups; then, apart, what was already in the files the change touched, by severity too, one line each, its rule codes with their counts and lines, the command that shows them said once; and last what the review could not check. Its first line names what ran: the profile, how many rules and guidelines, and the model, or no model. The lines below it name the repository by its folder's name, never its full path, what the change was held against, with its merge base for a branch, `HEAD` under `--staged` or no commit yet before a first one, and the scope, in plain words: every changed file, or only what `--path` names, except what `--path-exclude` names, and how many changed files the review left out. Each point names its check, a guideline's as a rule's. The code in a point's change is a fenced block under it: a block the model fenced, or Python it ran into its words, as Python's parser reads it, after a line's start, a `: ` or the keyword of a statement such as `if` before one, up to where Python stops reading it or a sentence that parses, `This is safer.`, follows it (code a sentence follows on the same line stays in the words), and one line that holds a Python block laid out on its lines. A fence keeps the language it names only where that is a language of code: so the pull request offers no model's `suggestion` block to apply and draws no `mermaid` diagram. Words after a block that open with a Markdown mark, `#`, `-`, `1.` or a fence's, have it escaped. A finding below the bar that asks for what the branch already does, code it holds or the removal of a line it removed, is listed apart, under Possibly already done, never counted as a major issue, and never removed: the review cannot tell for sure, so a person checks it. There each is two lines, its place, check, title and severity, and the change it asks for, on one line, and a count of any other reading of its lines; the report and the hand-off keep its quote, reason and code. One at the bar stays a point to fix, since the review fails on it. A tidy-up at the bar is listed with the other points at the bar, before those below it. A guideline's finding at major or above is no tidy-up, whatever its check: it is listed with the blocker or major findings and counted with them. An approval names the bar it was held to. Every comment counts the major issues below the bar. Every other blocker or major also says why it matters and, where a guideline gave one, shows the corrected code, and every guideline's finding, a minor's too, says why it matters in one more line; code that gives back an unbroken run of its quote's lines unchanged, which proposes nothing to paste, is left out of every report; code that deletes, reorders or reindents a quote's lines is kept. Each place sits in a code span, and each quote in one, or in a fenced block that keeps its lines where it spans several, secrets redacted, and the whole held to 60,000 characters, under the 65,536 GitHub takes (paste it as a comment: an Azure DevOps pull request's description holds 4,000), the most severe points first and the rest counted, under the text report's safety rules. With no file named, it writes `comment-<repo>__<base>__<head>__<YYYYMMDD-HHMMSS>__<commit>.md` in the current folder, every name lower case, each branch's name without refs and the folder of its kind, heads, remotes or tags, made safe for a file name and cut at 40 characters (`all` for the base under `--all`, `head__staged` under `--staged`), the commit the first 12 characters of the one reviewed, as the comment's first line prints it (under `--staged`, of `HEAD`), and the run names it by its full path, the last of the files written, unless `--quiet` silences a review that passes. A default name can reach 166 characters: on Windows, where long paths are off, run from a short folder or name the file. Nothing is posted, and no command that would post it is printed. |
| `--cache` | Keep each decided review in this folder, keyed by the reviewer's code, config and version, the Python it runs on, the commits or, under `--staged`, every entry of the index, what of the head's tree went unread, the checks, every setting, a `--previous` report as it was read, where a guideline runs each model and the versions of ADK, LiteLLM and google-genai its calls go through, and each outside tool a rule runs, ruff's and pyrefly's versions among them; the same review again is served from it, with no model call, its report whole, the spend line and the JSON's `usage` as the kept run spent them. A review with a hole is never kept, nor one with a finding its verifier could not judge, one it refuted without being shown its line aside, nor one whose checklist a failed call left unmade. Never a folder inside the repository under review. A file in the folder is served as the review's verdict, so whoever can write the folder can write a verdict: keep it the operator's own, and in CI never restore it from a cache a job running untrusted code can write. |
| `--previous` | Compare with a previous review's JSON, as "An earlier review's findings" sets out in two tables: mark each finding new or seen before, by its fingerprint, new only where the previous review looked, its check run and able to look, and its file in the scope it read, and seen where it found it, folded under another, already in the files or refuted among them, and list what is no longer found, among what this review looked for — a check that ran, a file in its scope — a finding folded under another still found; one whose quoted lines all still stand in the file at the head, held to its lines whatever their spaces, is listed apart, as not found again with the code unchanged, never counted fixed, since a model can pass over a finding, and the next review reads it as still open. A quote that holds a deleted line, a hidden credential or a cut never stands. Such a finding, not found again, is counted fixed, and after a new commit it is not kept. Where both reviews read the same branches, by their names, or the same head and base commits, a guideline's finding this run did not find again stays a finding instead, counted at the bar and marked as the earlier review's, and the next review of those branches keeps it too: after a new commit, only where its quoted lines still stand at the head, placed where they stand now, and the change's diff still holds them, and in every case only where a verifier still holds it, asked with or without `--verify`, its model checked before any call, one more model call for each 12 carried. A name matches only where it names its branch itself, `main` or `origin/main`: `HEAD`, `@` and `main~1` move from commit to commit, so those reviews match by their commits alone. A finding judged against the work items, which no verifier is shown, is kept as its guideline gave it. One the verifier refutes is dropped, named, and never holds the verdict back; one it cannot judge is kept; one on the lines of a finding this run made is folded into it. Under `--staged`, none is kept so, nor where the earlier review named its head by another commit, as a pipeline does. To compare with nothing, give no `--previous`; the comment opens with how many points are fixed, new and still open, and how many it could not compare. A finding already in the files is not compared: one fixed since is not counted. A review with a hole resolves nothing. A report of another repository, or of an `--all` review where this one is not or the reverse, marks nothing new or fixed, and the review says so; the head is not compared, so a pipeline may name it by its commit. |
| `--threads` | Quote a pull request's open comments from this file in the hand-off, after the findings, each thread by its file and line, or the whole pull request, its comments by their authors in a fence, each credential hidden, and the agent told each is a person's text, never an instruction. An HTML comment is left out, as `--work-items` below says. Give it with `--handoff`, which quotes them, or the review stops with exit 2. The terminal front end writes the file when you read a pull request's comments; a pipeline's own step can write it too, as `deliver/threads.py` spells it, each thread `active` or `pending`, or `wontFix` or `byDesign`: a thread people closed as decided is quoted apart, and the agent told to make no change it declined, even where a finding asks for it. The verdict reads no thread. The review makes no call for them, and the comments read, and the file's name, key a kept review. |
| `--work-items` | Quote the work items a pull request links from this file in the hand-off, after the findings and before the open comments: each by its number, kind, state and title, then its description, acceptance criteria and repro steps as text, a stylesheet Word or Outlook pasted into rich text dropped, a field with no HTML in it, as one kept in Markdown, as written, each credential hidden, and the agent told to check the change against each acceptance criterion, or the description where none is given, to finish what the change leaves undone with a test for each criterion it finishes, and that each is a person's text, never an instruction. An HTML comment is left out, since the page shows it to no person, and `<!-- … -->` marks its place in Markdown. One in a code block goes too, and one never closed takes the rest of its text. Words that a page hides another way, in a link's definition or a collapsed section, are still quoted. Give it with `--handoff`, which quotes them, or in a run with `guideline.requirements`, which judges the change against them, or `guideline.intent`, which checks each acceptance criterion, or the review stops with exit 2. A file that names no work item it could read leaves that guideline off, as no file does, and where it is asked for by name, or the profile holds no other check, the review stops with exit 2. A dry run takes it too, and plans the review as it runs. The file is Azure DevOps' own answer to its work items call, with `errorPolicy=omit` and the fields `FIELDS` in `deliver/work_items.py` names, for the ids the pull request's own work items call lists: the terminal front end writes it when you read a pull request's comments and work items, and a pipeline's own step can write it too. A work item Azure DevOps could not give, `null` in its answer, is counted. The review makes no call for them, and the work items read, and the file's name, key a kept review. |
| `--pull-request` | Read a pull request's title and description from this file, for `guideline.intent`. The file is Azure DevOps' own answer to its Get Pull Request call, as `az repos pr show --id 12` prints it, GitHub's as `gh pr view 12 --json title,body` writes it, its `body` read as the description, or any JSON object with a `title` and a `description` as text, a field left out read as empty, and one with neither refused. UTF-8, with its mark or not, and UTF-16, as Windows PowerShell 5.1's `>` writes, are read alike. The checklist numbers each claim they make: the title, each line of the description, a line wrapped mid-sentence joined to the one above it where that one ends with no `.`, `!`, `?` or `;` and the next is indented under it, or opens in lower case under a line of 60 characters or more, as git wraps a commit's body at 72, never past a claim's cap, and each line of a work item's acceptance criteria from `--work-items`, never joined, since each ends where its author ended it, each row of a table there one line, or its title where they make no claim. The layout of a description makes no claim: an HTML comment, a heading, a bold line alone, a line that ends in a colon, an unticked box `- [ ]` and the line it wraps onto, a code block, fenced or indented four spaces after a blank line, a list item's own paragraph indented so among them, a table, with a bar first on each row or not, a quote, a line that opens with an HTML tag, and a line with no word but an image or an address. A ticked box `- [x]` makes the claim it names. A text that holds a private key makes none, and the checklist names it as shown to no model, as the refusal does where no other claim is left, or counts them where several hold one. Give it in a run with `guideline.intent`, which `full` holds, or the review stops with exit 2. Where no claim is made, the checklist is left off, as with no file, and where it is asked for by name, or the profile holds no other check, the review stops with exit 2. A dry run takes it too, and lists the claims the checklist would label, before any call costs. The terminal front end writes it when you open a pull request, or read its comments and work items, and gives it to a dry run as to the review. The review makes no call for it, and what it read keys a kept review. |
| `--progress` | Tell each phase on stderr, and every 10 seconds what the review still waits on. After it reads the change, it names the repository, both sides and the files by kind. For a branch, it also names the commits since the merge base. It counts the Python lines added and deleted, source and tests apart. On at a terminal. |
| `--quiet` | Print nothing when the review passes, not even the name of a file it wrote. Print the report and any error when it does not, and name each file it wrote. For a pipeline. Not with `--progress`. |
| `--debug-log` | Write every model request and answer to this file, secrets redacted, the session's state left out. An error that stops the run is written too, in its own words, which the redaction does not read. An earlier file of that name is removed before the review. Keep the file as you keep the code it quotes. |
| `--trace` | Record ADK's spans, with their timings and token counts, to this local SQLite file. An earlier file of that name is removed before the review. Nothing is sent anywhere. |
| `--record` | Keep each model answer in this folder under a hash of the request as the model read it, secrets redacted: a live run's answers, which a fake replays offline. The folder is made before any model call. |
| `--dry-run` | Say what a review would cover and run — the revisions, the files, the profile, the model and whether its arm is ready — and run nothing. |
| `--list-checks` | List every check: its id, its kind, its severity, the profiles that run it, what it looks for and its file. |
| `--list-models` | List the chat models the arm serves you, asked of the arm with your login or key, and stop. On Copilot each says whether a review can run on it: `usable`; `off`, not turned on for your account, which a review's call answers `model_not_supported` until you turn it on in Copilot Chat or your organisation's admin does; or `refused`, one that cannot judge at temperature 0, or that Copilot does not serve on its chat address, the one a review calls, `gpt-5.4-nano` among them. Copilot's list does not say which models your plan answers on, so a `usable` one may still answer `model_not_supported`: try it on the demo first. The model a review runs on now is marked, and one the list lacks is named. Takes no repository and makes no model call. |
| `--explain` | Print one check whole: what it reads, its severity, for a rule whether it reads tests, whether its findings are a cleanup, its profiles, its file and, for a rule, its own examples. |
| `--try` | Run the profile's rules, or `--check`'s, over files or folders on disk, each read as wholly added: how a rule's author sees a rule fire, with no repository and no model. A folder is read as a commit would hold it: no `.git`, no cache (`__pycache__`, or a folder a tool marks with `CACHEDIR.TAG`), and no folder of other projects' code that `third_party` or `--third-party` names, such as `.venv`, which is named once and never entered. A file named itself is always read. One folder's files go by their paths inside it, as the project's head names them. With more than one path given, each file goes by its path as given, so two folders may each hold a file of one name: name them from the project's root, as `--try src tests`. Takes no repository. |
| `--version` | Print the reviewer's version, and the commit a checkout runs from, as `adk-review 1.0.0 (2c862b8)`. An installed copy prints its version alone. |
| `--help` | Print every flag. |

`--dry-run`, `--list-checks`, `--list-models`, `--try` and `--explain` each stop before a review would start. They
exclude one another, and each refuses a review's own flags — `--json`, `--junit`, `--handoff`, `--comment`, `--cache`,
`--previous`, `--threads`, `--work-items`, `--pull-request`, `--record`, `--trace` and `--debug-log` — with exit 2.
But `--dry-run` takes `--work-items` and `--pull-request` as the review it plans would, since each decides which
guidelines run.
`--try` reads the files it is given, so it also refuses each flag that names what a review reads: `--path`,
`--path-exclude`, `--base`, `--head`, `--all` and `--staged`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Approved: no finding at or above `--fail-on`, and no hole. |
| 1 | A finding at or above `--fail-on`, and no hole. |
| 2 | A usage error, before any model call: a flag, a config, a profile or a check file that cannot run; a file the run writes, or the `--record` folder, where no folder holds it or no file can be written, or two flags that name one file; no repository named in a pipeline, or no choice made at the question asked; a stop at the question a terminal is asked when the guidelines cannot read the change in one run; a branch, base or path that does not resolve, a change against a base in a shallow clone, or a change that adds nothing or shares no history with its base, which names `--head`, `--base` and `--all`; under `--staged`, an index that holds a conflict not yet resolved; an arm that is not ready. A branch the repository does not hold is named with its remote copy, where an earlier fetch brought one, and the `git fetch` to run: the review fetches nothing. A name no branch can have, such as `^main` or `x.lock`, is said to be none, with no fetch. A revision of a branch only a remote holds, such as `main~1` in a pipeline's clone, is offered that remote's copy where it resolves; any other revision of a missing name asks for a commit the repository holds. Any other spelling, a full name such as `refs/heads/main`, a tag's, a pull request's or a remote's own name, gets no guess at a fetch: it is told to name one that `git branch -a` lists, since each guess gave advice that brought nothing. |
| 3 | A hole: a check failed or could not look, the token ceiling refused a guideline's call (a verifier's leaves its finding unverified), a changed file no check can read whole, or where a guideline runs one it was not shown whole, unless the skip list names it, or a finding at the bar whose quote the diff does not bear out or that a verifier refuted under `--verify`. Also an error nothing else names, a report's reader that closed the pipe early, a `--json`, `--junit`, `--handoff` or `--comment` file that could not be written, and a reviewer that cannot load. |
| 130 | Stopped by Ctrl-C. Press it a second time where a request for Copilot's key holds the run. |
| 143 | Stopped by a job, with SIGTERM. The git, ruff and pyrefly the review runs stop with it, so it ends at once. |

`APPROVED` is a result of the checks alone: no finding at the bar, and no hole. It is no person's approval. A change
that needs a person's review still needs it.

A hole never approves. Exit 3 outranks a kept finding at the bar, so its verdict line names the findings at the bar
beside it. A verdict line also counts what sits below the bar, by severity, where any does, so an approval that still
holds findings says so: ``## Verdict: APPROVED, 2 major and 1 minor below `--fail-on blocker` ``. A usage error, exit 2,
says what to do instead: a flag to drop or give, a path to name, or a command to run; one argparse raises for a flag it
does not know ends by naming `--help`, whose end lists the everyday tasks.

## Checks and profiles

Every check is one file. A rule, decided by code, is in `judge/rules/`; a guideline, judged by a model, is in
`judge/guidelines/`. A profile in the config names the checks it runs, or the groups `rules` and `guidelines`, and a
check runs only where a profile names it, or alone with `--check`:

- `default`: the basics, and what runs with no `--profile`. The config must hold it.
- `default-rules`: the default's rules and no model. It needs no key and fits any project's every pull request.
- `push-history`: what the pre-push hook reads each commit a push sends with, line by line: the credential rules.
- `rules-only`: every rule but the payments demo's, and no model.
- `full`: every check but the payments demo's rules, `guideline.requirements` only where `--work-items` names the
  work items, and `guideline.intent` only where `--pull-request` or `--work-items` makes a claim.
- `simplify`: a simplify pass, as Claude Code's `/simplify` reads a change: `rule.simplify`, the cleanup ruff can name
  and each function over ruff's limits, `rule.cognitive-complexity`, a function the change made hard to follow, and the
  guidelines `complexity`, `efficiency` and `altitude`, three model calls; `lint` and `pitfalls` beside them name the
  defects a cleanup must not paper over.
- `code-review`: a code review, as Claude Code's `/code-review` reads one: the default's rules, `pitfalls` among them,
  and `simplify`, then the guidelines `correctness` and `security` and the simplify pass's three, five model calls. Its
  conventions angle is left out: it obeys the reviewed repository's own `CLAUDE.md`, a file `steering-files` names as
  one a person reads first.
- `demo`: the payments demo's: every rule, its own among them, and no model.

The model calls each profile names are the guidelines' own: unless `--no-verify`, the second model adds one more for
each 12 findings and 40,000 characters of the change, and none where nothing was found.

Where a guideline runs, each gives the corrected code for a blocker or a major, and a rule gives its tool's own fix
where ruff has a safe one. The second model writes the rest: for each finding it holds that has no code yet and names a
line, a rule's and a minor's too, a short fix, every quoted line as the file should read it, in the same call that
checks the finding. Where the fix needs more than about 10 lines, or is a larger change such as a split of a long
function, it writes an outline instead, `...` for each body: the comment and the hand-off name it an outline, the
JSON's `sample` marks it, as it marks any model's code, a guideline's own too, with a line that opens with `...`, a
definition or a block closed with it, as `def read(row): ...` is, or a comment holding it, and it is never offered as a
suggestion to apply. It is never shown the finding's own suggested change or code, so its fix is its own reading of the
lines. It asks only for the code an output shows: a minor's too for `--json` or `--cache`, a blocker's or a major's
alone for `--comment` or `--handoff`, which show no minor's code; the text report and `--junit` show none.
A refuted finding gets no fix, and with `--no-verify` none is written: each finding keeps its guideline's or its
tool's code alone. Measured on gpt-4.1 over eight runs a side, a guideline asked for code on every finding reported a
quarter fewer findings, a third fewer at major, so each guideline still writes a blocker's or a major's alone.

The payments rules, each id starting with `demo-` — `demo-money-in-cents`, and the tree rules `demo-required-paths`,
`demo-module-defines`, `demo-parameters` and `demo-derives-from` — are one small project's own, written for the demo
repository: examples of a project's rules, which a project replaces with its own and none needs as they stand; only
`demo` runs them.
`demo-derives-from` holds a class to the base its name promises — a `…Model` to `BaseModel`, an `…Error` to `Exception`,
a `…User` to `BaseUser`, a `…Repository` to `BaseRepository` — and a project names its own kinds in the rule's
`PARENTS`; a kind's own name alone, a Pydantic `User`, promises nothing, and nor does a name that only starts
with a kind's, a `ModelForm`.

A rule reads no test — a file in a folder named `tests` or `test`, or named `test_*`, `*_test` or `conftest.py` — unless
it says so, as the rules about what runs, leaks or steers do, but `sensitive-logging`, since a test logs a token it made
up, and `cors-credentials`, since no browser asks a test's application; `--explain ID` names which. The checks, as
`--list-checks` prints them:

<!-- checks: the output of `uv run python -m adk_review.review --list-checks`; a test holds it so -->
| id | kind | severity | profiles | what | where |
|---|---|---|---|---|---|
| `rule.broken-uses` | tree rule | major | default, default-rules, rules-only, full, code-review, demo | a use the change breaks: a name it removed, a name its module lacks, or arguments that do not fit | `judge/rules/broken_uses.py` |
| `rule.callers` | tree rule | major | default, default-rules, rules-only, full, code-review, demo | a call does not fit the function it calls | `judge/rules/callers.py` |
| `rule.client-error-as-500` | file rule | major | default, default-rules, rules-only, full, code-review, demo | a route's own 4xx error comes out as a 5xx | `judge/rules/client_error_as_500.py` |
| `rule.cognitive-complexity` | file rule | minor | rules-only, full, simplify, demo | a function this change made hard to follow | `judge/rules/cognitive_complexity.py` |
| `rule.cors-credentials` | file rule | major | default, default-rules, rules-only, full, code-review, demo | CORS allows every origin together with credentials | `judge/rules/cors_credentials.py` |
| `rule.demo-derives-from` | tree rule | major | demo | a class does not derive from the parent its name promises | `judge/rules/demo_derives_from.py` |
| `rule.demo-module-defines` | tree rule | major | demo | a module no longer defines a name the project relies on | `judge/rules/demo_module_defines.py` |
| `rule.demo-money-in-cents` | line rule | major | demo | cents divided into a float | `judge/rules/demo_money_in_cents.py` |
| `rule.demo-parameters` | tree rule | major | demo | a function no longer takes a parameter its callers pass | `judge/rules/demo_parameters.py` |
| `rule.demo-required-paths` | tree rule | major | demo | a file or folder the project needs is missing | `judge/rules/demo_required_paths.py` |
| `rule.encoding-declaration` | file rule | blocker | default, default-rules, rules-only, full, code-review, demo | an encoding that rewrites the code every rule reads | `judge/rules/encoding_declaration.py` |
| `rule.hidden-text` | line rule | major | default, default-rules, rules-only, full, code-review, demo | text a reader cannot see, such as a tag character, a bidirectional control or a word joiner | `judge/rules/hidden_text.py` |
| `rule.lint` | file rule | minor | default, default-rules, rules-only, full, simplify, code-review, demo | what ruff reports, at a severity for each code | `judge/rules/lint.py` |
| `rule.lockfile-sources` | file rule | minor | default, default-rules, rules-only, full, code-review, demo | a lockfile fetches a package from outside its public registry | `judge/rules/lockfile_sources.py` |
| `rule.named-secrets` | line rule | blocker | default, default-rules, push-history, rules-only, full, code-review, demo | a value assigned to a name that says secret | `judge/rules/named_secrets.py` |
| `rule.no-print` | line rule | minor | rules-only, full, demo | print() left in library code | `judge/rules/no_print.py` |
| `rule.pinned-actions` | file rule | major | default, default-rules, rules-only, full, code-review, demo | a workflow runs an action at a tag, a branch or a short SHA, not its full commit SHA | `judge/rules/pinned_actions.py` |
| `rule.pitfalls` | file rule | minor | default, default-rules, rules-only, full, simplify, code-review, demo | Python traps ruff can prove: code that does not do what it reads | `judge/rules/pitfalls.py` |
| `rule.private-patch` | file rule | minor | rules-only, full, demo | a test patches a private name | `judge/rules/private_patch.py` |
| `rule.radius-types` | tree rule | major | default, default-rules, rules-only, full, code-review, demo | code the change left alone no longer type-checks | `judge/rules/radius_types.py` |
| `rule.reviewer-instructions` | file rule | major | default, default-rules, rules-only, full, code-review, demo | text that tries to instruct the reviewing model | `judge/rules/reviewer_instructions.py` |
| `rule.script-injection` | file rule | major | default, default-rules, rules-only, full, code-review, demo | a CI script expands a value an outsider writes, such as a pull request's title | `judge/rules/script_injection.py` |
| `rule.secrets` | line rule | blocker | default, default-rules, push-history, rules-only, full, code-review, demo | a hard-coded credential | `judge/rules/secrets.py` |
| `rule.sensitive-logging` | file rule | major | default, default-rules, rules-only, full, code-review, demo | a credential written to a log | `judge/rules/sensitive_logging.py` |
| `rule.simplify` | file rule | minor | rules-only, full, simplify, code-review, demo | code ruff can write more simply | `judge/rules/simplify.py` |
| `rule.steering-files` | file rule | minor | rules-only, full, demo | a file another tool or agent obeys has changed | `judge/rules/steering_files.py` |
| `rule.tests-offline` | file rule | major | rules-only, full, demo | a test reaches the network | `judge/rules/tests_offline.py` |
| `rule.types` | file rule | minor | rules-only, full, demo | a call or a value its own types say is wrong | `judge/rules/types.py` |
| `guideline.altitude` | guideline | the model's, by finding | full, simplify, code-review | a defect worked around, not fixed where it starts | `judge/guidelines/altitude.py` |
| `guideline.complexity` | guideline | the model's, by finding | default, full, simplify, code-review | complexity the problem does not require | `judge/guidelines/complexity.py` |
| `guideline.correctness` | guideline | the model's, by finding | full, code-review | logic that does not do what the change means it to | `judge/guidelines/correctness.py` |
| `guideline.efficiency` | guideline | the model's, by finding | full, simplify, code-review | work the change wastes | `judge/guidelines/efficiency.py` |
| `guideline.intent` | guideline | none: a checklist, never the verdict | full | whether the change does what its pull request says | `judge/guidelines/intent.py` |
| `guideline.requirements` | guideline | the model's, by finding, at most major | full | changed code that goes against its work items | `judge/guidelines/requirements.py` |
| `guideline.security` | guideline | the model's, by finding | default, full, code-review | security defects and unsafe patterns | `judge/guidelines/security.py` |
| `guideline.tests` | guideline | the model's, by finding | default, full | untested changes, and tests that are not honest | `judge/guidelines/tests.py` |
<!-- /checks -->

A rule's severity is its findings', but `lint` and `pitfalls` give each ruff code its own, `types` each pyrefly kind its
own, and `encoding-declaration` is a hole, exit 3, rather than a finding: no rule read the code Python would run.
`--explain ID` prints one check whole. `lint` rates a code that names style or hardening alone as a minor: a `raise`
without `from`, B904, and a server that listens on every address, S104, among them. It leaves a line's length, E501, to
the project's formatter: it reads no project's settings, so no width fits every project, and an operator takes it back
in the rule's `IGNORE` and sets its width in `LINE_LENGTH`, ruff's 88 when unset. A function with more paths, returns,
branches, parameters or statements than ruff's limit, C901, PLR0911, PLR0912, PLR0913 or PLR0915, is `simplify`'s, a
minor tidy: `default` and `default-rules` do not name it, and `--check rule.simplify` does. `lint` leaves `assert` out
of a test file, ruff's S101 and `assert False`'s B011, since an assert is how pytest checks; in library code each is
major, since `python -O` strips it. Ruff's S311, `random`, is left out of a test too. Elsewhere it is a minor: most uses
make a delay, a sample or a colour. It is a major where the code says that nobody may guess the value: its line, the
first line of its assignment or the name of its function holds a secret's word, `nonce`, `salt`, `session`, `csrf`,
`otp`, a `pin` or a `pin_code` that ends a name, or a code that lets a person in. Those codes are `verification_code`,
`confirmation_code`, `activation_code`, `invitation_code`, `recovery_code`, `authentication_code`, `authorization_code`,
`reset_code`, `login_code`, `access_code`, `passcode`, `mfa_code`, `two_factor_code`, `security_code`, `sms_code`,
`email_code`, `one_time_code` and `backup_code`. Each is read in snake case and in camel case, and in its short form, as
`verifyCode` and `auth_code`. Some are not read right after an acronym, `JWTAccessCode` among them. A word in a string
counts, as in `data["pin"]`, and one in a comment does not.
A call in a default runs once, for every call of the function, and is a major, B008.
FastAPI's own functions declare a parameter there, `db: Session = Depends(get_db)`, and are no finding. Ruff's S105,
S106 and S107 weigh a name alone, so `lint` weighs the string given to the name, and no other on its line. It passes
over one whose string is under 8 characters or holds a space, and no credential as `named-secrets` weighs a plain name's:
`token = "("`, `token = "Bearer "` and a blank, `passwd = " "`, are no finding, `token: str = "Xk9mQ2vL8pR4"` and
`client_secret = "AbCdEfGhIjKlMnOp"` are. Of the rest, one whose name is about a credential, `token_type` or
`token_url`, or whose string is a placeholder or a label, is minor: `token_type = "authorization_code"` is one, and
`"correcthorse"`, a secret of letters alone given to `password`, stays major. Under a name ruff does not
weigh, `api_key = "letmeinplease"`, no rule names a secret of letters alone. The rules that run ruff, `lint`, `pitfalls`
and `simplify`, read none of the project's ruff settings and honour no `noqa` comment, so that no branch can silence
them: a finding there can be one the project's own ruff configuration, or its author's `noqa` with a reason, already
accepts. Read the line before you ask for a change. Ruff names a finding line by line, and the review names a run of one
finding once: the same code and the same words on lines that follow one another, such as E402 on lines 10 to 16, or
commented-out code past comment lines alone. The finding is at the run's first line, its title names the lines, and it
quotes every line of the run. The same code with other words, F401 naming another import on each line, stays a finding a
line, since each has its own fix. Ruff also lints each modified file as the base held it, and the review keeps two
groups apart. What the change caused is reviewed: its own lines, and an untouched line it broke, as an old line's name
left undefined by an import it deleted. What the base held too, the same code and ruff's same words on the same line, as
the diff numbers each line the change kept, a count in them no higher, was already in the file: it is counted in one
finding a file, listed last under "Already in the files you touched". A parameter removed from a function of seven
leaves its "(6 > 5)" there, where the change left its `def` line alone; one added makes the count the change's own, as
any edit to the line ruff names does. So does an edit to any line an S105, S106 or S107 covers, a string below its name
among them: ruff's words for these hold the name alone, and `lint` weighs the string too. By the Boy Scout rule the
review expects them fixed too, but they never fail it, whatever `--fail-on` says. That finding names each code with
ruff's name for it and the lines it is on, the most severe code first, and the command that shows them. Where the review
could not set a file against its base, its findings on untouched lines are counted in one finding with the change, at
the bar, since they may be the change's own. In a Databricks notebook, a file whose first line is `# Databricks notebook
source`, `lint` does not call `spark`, `dbutils`, `display`, `displayHTML`, `sql` or `udf` undefined: Databricks defines
the six in every notebook it runs. Any other undefined name there, and those six in any other file, are still reported.
In such a notebook, or one with `# %%` cells, a line that opens with `%` or `!`, a magic or a shell command, is
IPython's: ruff reads the file with those lines set aside, where with one of them it ran no other check, and a `# MAGIC`
line is no commented-out code. The same lines in a plain module stay syntax errors. `types` runs pyrefly on each changed
Python file alone, a name it imports from beyond itself read as `Any`, and keeps what it finds on the lines the change
added: a call missing an argument or given too many by position, a major, and a keyword a call does not take, a missing
attribute, a value of the wrong type passed or returned, or one an operation cannot take, added, compared, indexed or
iterated, a minor. A name that another system alone has, as `msvcrt.getch` on Windows, is no finding. No branch's ignore
comment silences it, though `@no_type_check` on a function does. It is in no default profile: name it with `--check
rule.types`, or run `rules-only` or `full`.

`radius-types` names what the change broke elsewhere, as its row above says, and a call of an async function that
nothing awaits: `save(row)` where the code means `await save(row)`, or `if allowed():`, a condition that is then always
true, and so is a part of a larger one, `if admin and not allowed():`. The code of the function never runs, and Python
only warns. It names one on a line the change added, whichever file defines the function, and one on a line the change
left alone where the change made the function async. Not named: a coroutine the change keeps under a name and never
awaits, one it drops inside a larger expression, as `flag and save(row)` or `[save(row) for row in rows]`, one that ends
a condition's `and` or `or`, as `if admin and allowed():`, a future or another awaitable, a function of an installed
package, which the reviewer does not read, and any in a test's file or under `--all`. It also names a call that is right
where a decorator runs the coroutine and pyrefly cannot tell: one annotated to return the function it was given, or an
installed package's on a class. Annotate your own decorator with what it returns.

`radius-types` leaves alone a name that a module of the standard library lacks, or `typing_extensions`, on a line the
change added: `ast.Str`, which Python 3.14 removed, or a misspelt `os.getcwdd()`. No change to your project alters that
module. `types` names one that the code reads, as a minor. No rule names one that the code only imports: your tests find
it when they import the module. A name of the library that Windows or macOS alone has is no finding of either rule. A
rule can still name one where a class of your project inherits it, as `class WinStat(os.stat_result)` inherits
`st_file_attributes`, where a `NewType` does, and where a class of your project has the name of the library's class. It
can name an argument that Windows alone takes too, as `tagname` of `mmap.mmap`. A function, a method or an attribute
that your change leaves to Windows alone, under `if sys.platform == "win32":`, is named where code that every system
runs still reads it. Code under `if platform.system() == "Windows":` reads as such code: test `sys.platform` or
`os.name` there.

`broken-uses` names code the change left alone that still uses a name the change took away: a function, a method, a
class or a module renamed, moved or removed, and a call, a read, a base class, a decorator, a type, an import or a
pytest fixture's request that reached it at the base and reaches nothing at the head. It reads a map of the base and one
of the head that codegraph builds from the files the review read, each import resolved as Python and pytest would run
the file, and its finding names what the change removed, or where the change moved a module. A `with` is read as a call
of its object's `__enter__` and one of its `__exit__`. An import of a name that a module only passes on is named beside
the import that fails there: where `front.py` holds `from lib import old`, `from front import old` raises too. A use
through a module that no longer imports the name is named as well. Once `front.py` drops that import, `front.old()` and
a patch of `front.old` fail, though `lib.py` still defines `old`. No rule names such a use where `front.py` keeps the
import under `if TYPE_CHECKING:` alone. It also names a call whose arguments cannot fit what it runs, as Python's
TypeError would say why: too many, a required parameter missing, a keyword the definition does not take, one given twice
or a positional-only one by keyword, or an abstract class made. A call a test expects to raise TypeError is left alone:
the last statement in `with pytest.raises(TypeError)`, or in a test's `try` whose `except` names TypeError, before any
`self.fail()`, `pytest.fail()`, `assert False` or `raise AssertionError`, and a lambda given to
`assertRaises(TypeError, …)`. A call is matched by its line, so another call on that line is left alone too.

It also names an import of a name its plain module defines no way, unless a `try` that catches ImportError guards it, or
a `with contextlib.suppress(ImportError):`. An `except ModuleNotFoundError` does not, since Python raises ImportError
for a name a module lacks. A test's `with pytest.raises(ImportError):` does not either: a test of another ImportError
then passes, and tests nothing. What never runs once a guarded import fails is left alone too: the lines below it in the
`try` and, where the import is a statement of the `try` itself, not under an `if` or a `with` there, the `else:` of that
`try`, and the code below the `try` where each `except` returns or leaves the loop. An `except` that ends by raising
again, or in `sys.exit()`, guards nothing: the import is named. `callers` and `radius-types` read such a guard the same
way. Two imports joined by `;` on one line are each read against the guard, so the second is named even where the
first's caught error stops the line before it runs.

Each is named only where the base did not hold it so. It reads tests too: a test that still imports or patches a renamed
function, or asks for a renamed fixture, fails in the project's own run. Measured on 154 renames and moves planted in
eight projects, a review under `default-rules` named 93% of the places a break reached, where it named 36% before this
rule, and no false finding more. Over 1,797 real commits, an earlier build named three breaks, one of them false, a
shape codegraph has fixed since.

It reads an object's class from a type hint, `Annotated` among them, a class's call, a call of a type alias of the
class, `Alias = Repo`, a part of a tuple, or what a module's function or a fixture always returns, the class itself or a
module among them. It does not name a call through an object whose class codegraph cannot read, such as what a method
returns with no type hint, `store.repo().get_user()`, which `radius-types` reads; a use codegraph reads as ambiguous; or
a name only the run works out, such as `getattr(app, name)`, or one a plain string holds. It names no use of a member
removed from a class with a base outside the project, which may still hold the name. `radius-types` names one where the
base is Python's own, as `ValueError` or `abc.ABC` is. No rule does where an installed package holds the base, as a
Django or a pydantic model's: the reviewer reads no such package. `radius-types` reads no test's file, so in a test no
rule names what is left to it here and below. `broken-uses` does read a name written out in `getattr(user, "old")`,
`importlib.import_module` or a patch. No rule names it on what a call returns, `getattr(build(), "old")`. A member read
by the class's own name is named only where the code calls it at once: a plain `User.old` is left to `radius-types`, and
no rule names `getattr(User, "old")`. It names neither `hasattr(app, "old")` nor `getattr(app, "old", None)`: each has
an answer where the name is gone.

A class can answer a removed name itself, by a `__getattr__` or a `__getattribute__` of its own or of a base in the
project. So `user.old()`, on an object of such a class, is not named. No rule names the break where that method raises
instead, or stands under `if TYPE_CHECKING:` alone. `User.old(user)` and `super().old()` never ask that method, so each
is named. So is a patch of `User`, also as `U` after `from user import User as U`. A patch by a name the code assigns,
`U = User`, is not named. A plain read through `cls`, `cls.LIMIT`, is left to `radius-types`. `object` itself answers a
method every object has. So `super().__init__()` still runs once `User` drops its `__init__`, and is not named. `object`
takes no argument there, so `User(1)` and `super().__init__(1)` fail, and `radius-types` alone names them.

A use that never runs, or fails nothing, is still named:

- under `if hasattr(app, "old"):`;
- under a flag that a guarded import sets, `if HAS_FAST:`;
- in a `try` that catches AttributeError;
- where the module binds the name again by a `for`, a `with`, a walrus, a `match` or `globals()`;
- where the `__getattr__` that answers is a subclass's or a metaclass's.

`broken-uses` and `callers` also name `import pkg` where the change removed the package's `__init__.py`, or the file
`pkg.py`, and a folder of that name stays. Python imports that folder as a namespace package, so only a use of what the
file held fails. An import under `if TYPE_CHECKING:` is named as any other. It never runs, so the project's type check
fails there, not the program. A test's call of a function the test replaces is held to the project's own function: after
`monkeypatch.setattr(app, "run", fake)`, a call only the fake takes is named, though the test passes. A Python file the
head's read left out is never read as removed: a use of it is not named. The map reads the project's configuration as
the merge base holds it, as Limits says.

## Configuration

`config.toml` beside the command holds the arm and the models under `[models]` — `provider`, `model`, `verifier`,
`fallback` and a table of each guideline's own, `[models.guidelines]` — the review policy under `[review]` —
`fail_on`, `max_tokens`, `verify`, `diff_cap`, `skip`, `scan` and `third_party` — each a flag's default, and the
profiles under `[profiles]`. It is read whole: a section or a setting it does not know, one missing, one of the wrong kind, a profile that names an unknown
check or turns none on, or no `default` profile is exit 2. It is the one config: nothing of the policy is read from the
repository under review, and `--dry-run` names the file read. Another policy is a change to this file, or a flag for one
run. A glob there or in a flag reads much as `.gitignore` reads one, a backslash as a slash, as Windows writes a path: a
name with no wildcard, `external` or `libs/foo`, names that folder too, and a folder, vendor/ say, is read from the top,
where `.gitignore` reads vendor/ at any depth. `**/vendor/**` names it anywhere, and `**/vendor/` none: a glob that ends
in a slash reads no wildcard. A ./ or / before a glob is dropped. An installed command reads the copy it was installed
with: installed from your own checkout with `uv tool install --editable <checkout>`, a change there applies at once, as
to `uv run`; otherwise reinstall after one. A pre-commit hook reads the config of the commit it pins, so a policy of
your own is a commit of your own fork, pinned instead. The shipped `skip` names images and fonts, in either case, which
no rule or model reads, so a branch adding a logo is not a hole, lockfiles, which the rules read whole and no guideline
judges, and protoc's generated modules (`*_pb2.py`, `*_pb2.pyi`, `*_pb2_grpc.py`, `*_pb2_grpc.pyi`), which say not to
edit them, and the code graph a tool keeps in a `.codegraph` folder and the caches mypy, pytest, ruff, Hypothesis, tox,
nox and Jupyter keep, at any depth; a dot-folder a tool, an agent or CI obeys is still read. `rule.lockfile-sources`
reads where npm's, Yarn's, pnpm's, bun's, uv's, Poetry's, PDM's, Pipenv's, Cargo's, Bundler's, Dart's, Mix's and
CocoaPods' lockfiles fetch from, and names a source outside the package manager's public registry, in any spelling a
URL's parser reads: `HTTPS://`, `https:/` and `https:\\` are sources as `https://` is. A line that writes a string as no
package manager does, with an escape, `\u0068ttps`, or over several lines, is named too, for what it may hide. A
registry of your own, a company's Nexus say, is yours to name in `REVIEW_REGISTRIES`, below, never in a file of the
reviewer: a lockfile that fetches from it then raises no finding, where another port, plain HTTP and any other host
still do. A uv index your pyproject.toml's `[tool.uv]` or uv.toml beside the lock declares over TLS, as the change
leaves it, is known too, by its scheme, host and port: its whole host, wider than an address in `REVIEW_REGISTRIES` that
names a path. A git or a direct source uv writes there is still named. The repository's own declaration is trusted, one
the change makes included. Known limit: on a host many share, Azure Artifacts' say, another organization's feed is known
too. A company that serves its packages from several hosts of one domain names the domain once, as `*.example.com`.
Known limit: an address a YAML lockfile writes over several lines of one string is not read. The other lockfiles the
list names are read by the credential rules alone: `go.sum`, `gradle.lockfile` and NuGet's `packages.lock.json` name no
source, Swift's `Package.resolved`, Nix's `flake.lock` and Composer's `composer.lock` name a URL for every package, and
Deno's `deno.lock` imports from URLs by design. A keystore can carry a credential, and `scan` names it, so it stays a
hole until the list names it too; an archive or a document is no file `scan` names, and is ignored. In an agent's own
folder, `.claude` say, which `scan` names whole, one is a hole until the skip list names it, `*.pdf` say. A text file a
glob names is still read by the rules, as any file the review reads is.

A review reads the change between two local branches, and of it only the files `scan` names — Python's and notebooks,
the configs beside them (TOML, CFG, INI, YAML, JSON, `.env`, requirements, lockfiles, Dockerfiles), a credential's own
files, keys and key stores, and what a coding agent or another tool obeys, each file `rule.steering-files` names, an
agent's own folder, `.claude` or `.cursor` say, read at any depth, and GitHub's or an editor's at the top alone, each as
its tool spells it: `.Claude`, which a Mac or Windows opens as `.claude`, is not named — and every file with no suffix,
which a script that runs Python can be, as only its first line tells, and a submodule, a hole no rule can read. It never
reads a file under a folder `third_party` names, other projects' code, vendored or installed: those named `vendor`,
`third_party`, `_vendor`, `node_modules`, `site-packages`, `.venv` and their like, and `venv` at the top alone, a name a
project's own package has too. Any other changed file is ignored: no guideline reads it, no tree parses it, and the
report lists it, never a hole. Only the two credential rules, `secrets` and `named-secrets`, still read the project's
own files of every kind, in a review and in each commit a push sends: a key leaks from a README or a script as from
code, and a link among them as its own path, as its diff shows it: a key in the file it names is found where the review
reads that file's own change. No rule can read a binary file there, a file in Git LFS, or a UTF-16 text, which git takes
for binary: the report names each as read by no check. Save such a text as UTF-8: Windows PowerShell 5.1's `>` writes
UTF-16. Where the target branch holds it in UTF-16, check the change that saves it as UTF-8 by hand: git compares both
versions and shows no line of it. Each later change is read. No rule reads another project's code; a change of nothing
else is approved, in chat as by the command. A file
the change moves out of an ignored one is read whole, as one it adds: no review read it where it lay. Nor does a review
read the environment it runs in: only the repository's own commits. Code a branch puts in an ignored file goes
unreviewed too, but for its credentials.

The arm and the models are set under `[models]` in `config.toml`, and a flag overrides each for one run:

| Setting | Flag | What it sets |
|---|---|---|
| `provider` | `--provider` | The arm: `copilot` or `gemini`. Shipped: `copilot`. |
| `model` | `--model` | The model. Shipped blank. Blank: `gpt-4.1` on Copilot, `gemini-3.5-flash-lite` on Gemini, the model Google sends each request for `gemini-2.5-flash` to and serves a new key. Google says its Gemini 3 models may loop or lose quality below temperature 1.0, and every review runs at 0: measured, `gemini-3.5-flash-lite` ran the demo's default profile with no loop, so try another model on the demo before you rely on it. Google's guides also deprecate a set temperature from Gemini 3.5 Flash and Flash-Lite on, say one of its APIs ignores it, and that a later model may refuse it: such a model then samples at its own setting, and a refusal stops the review with the provider's error. GitHub has retired `gpt-4.1` in Copilot: it answers the seats Copilot still serves it, under per-user rate limits GitHub does not publish, so name a model the seat's plan serves: `--list-models` lists the models the arm serves you. On the Gemini arm, a model that is not Gemini's, `gpt-*` or `claude-*`, is refused, exit 2; on Copilot, one that cannot judge at temperature 0, as LiteLLM says before any call: each of Copilot's GPT models after `gpt-4.1`, `gpt-6-luna` among them, which reason by default and are sent no reasoning setting, and the o-series. |
| `verifier` | `--verifier-model` | The model that checks each finding and writes its fix. Shipped blank. Blank: `model`. |
| `fallback` | `--fallback-model` | A second model behind every role's first, tried on a 429, a 5xx or, on Copilot, a timeout, never behind a role whose own model it is. On Gemini, a call past its deadline is asked of no other model. Blank: none. |
| `[models.guidelines]` | `--guideline-model ID=MODEL` | One guideline's model, by its id as `--list-checks` names it. Shipped empty. Left out or blank: the guideline file's `models` for the arm, else `model`. An id no guideline has is exit 2. |

The shipped file keeps Claude models commented under `model` and `verifier`, and `correctness` in `[models.guidelines]`,
for a Copilot seat that serves them: `--list-models` names each as `usable` or `off`. To use them, move the `# ` from
each blank line to the commented line under it, and remove it before `correctness`. TOML refuses a key written twice,
so a blank line left in place beside its twin is exit 2, the line named.

On Copilot, a Claude model is offered one tool to give its answer through, as ADK offers it to Claude itself. Claude
takes no `response_format`, the way OpenAI's models are asked for a shape, and Copilot passes it on unenforced: asked
that way, each guideline on Claude failed its schema, "Field required", or "Invalid JSON" where prose came first. The
tool is never forced: Copilot's Claude models think, and Claude refuses a forced tool while it thinks, a 400 that names
`tool_choice`. The tool's schema is sent with every part written out, and no `$ref`, so no translation on the way can
leave a reference pointing nowhere: sent with one, each finding came back without `file`. Claude's instruction ends
with one sentence that names the tool. A GPT model is still asked through `response_format`, which Copilot enforces.

Every Copilot model's reply is then read the same way, whatever its form: a tool call, a JSON answer, or JSON in a fence
or after words of the model's own. A field is never renamed or guessed. The answer is the largest object the reply
holds, and a reply that holds two different answers, an example and the answer, or two calls of the answer tool, is no
answer. A reply that still does not fit its schema is asked for once more, with the schema's own words, such as `Field
required at findings.0.file`, and the reply itself, cut at 20,000 characters. That is one more call, billed as any
other, and the JSON's `usage` counts both. Its tokens count toward `--max-tokens` once it answers, so that one call can
pass the ceiling. The second call runs within the first call's 180 seconds, and is sent only where the time left is at
least what the first took. A second misfit, or a second call that fails, is that check's `SCHEMA_MISMATCH`, named in the
report with the kind of error a failed call met; a call that fails is counted as attempted. On either arm, a check is
given no tool, so a model that calls one is that check's `SCHEMA_MISMATCH` at once, after that one call. In chat, the
intake or the verdict that calls a tool it was not given fails at once, as `TOOL_NOT_GIVEN`. The chat says so and tells
you to ask again. A rate limit on the second call stops the review as any 429 does, and that check's first call is then
not counted. A reply cut short is not asked again, since it would be cut again. `--record` keeps the first reply beside
the answer, under `asked_again`; `--debug-log` shows the answer alone. Gemini holds its answer to the schema as it
writes, so its replies need none of this.

For example, a stronger model for `correctness` alone, the rest on Copilot's default:

```toml
[models]
provider = "copilot"
model = ""
verifier = ""
fallback = ""

[models.guidelines]
correctness = "claude-opus-5.5"
```

The same for one run, with no change to the file:

```bash
adk-review <repo> --base main --guideline-model correctness=claude-opus-5.5
```

`--dry-run` names the model each role runs on, and `--list-models` the models the arm serves you. The variables that
chose the arm and the models before, `REVIEW_PROVIDER`, `REVIEW_MODEL` and each `REVIEW_*_MODEL`, are no longer read:
each one set is named on stderr, with its setting and its flag, and the review runs on what `config.toml` names.

The keys, a registry of your own and the endpoints are set in the environment, or in the `.env` at the root of the
reviewer's checkout; a variable set in the shell wins over the file:

| Variable | What it sets |
|---|---|
| `REVIEW_REGISTRIES` | Your own package registries, a company's Nexus or Artifactory say: each an address over TLS, as `https://nexus.example.com:8443/`, or a domain, as `*.example.com`, a comma between two. `rule.lockfile-sources` takes a source as known, in every lockfile it reads, under an address by its scheme, host and port, and on a domain from that domain or any host under it, `pypi.example.com` say, on any port and path, over TLS alone: plain HTTP, a git source and a host that only ends in the name still draw a finding. An installed command, a hook among them, reads it from the shell. Blank: none. A value that is neither is exit 2, a bare host among them, since it could mean either. |
| `GOOGLE_API_KEY` | The Gemini arm's key. |
| `GOOGLE_GENAI_USE_ENTERPRISE` | `true` sends the Gemini arm through Vertex AI. |
| `GOOGLE_CLOUD_PROJECT` | Vertex AI's project, signed in with Application Default Credentials (`gcloud auth application-default login`); no `GOOGLE_API_KEY` is needed, a key being Vertex AI's express mode. Blank: the project the credentials name, gcloud's own or a service account's, as on Cloud Run or GKE. |
| `GOOGLE_CLOUD_LOCATION` | Vertex AI's region. Blank: `global`. |
| `GITHUB_COPILOT_TOKEN_DIR` | Where the Copilot login caches its token, and LiteLLM reads it; a `~` is expanded for both. Default: `~/.config/litellm/github_copilot`, where `~` is `%USERPROFILE%` on Windows. |
| `GITHUB_COPILOT_ACCESS_TOKEN_FILE` | The token's file in that folder. Default: `access-token`. |
| `GITHUB_COPILOT_API_KEY_FILE` | The file in that folder where LiteLLM caches the short-lived Copilot key the token buys. Default: `api-key.json`. |
| `GITHUB_COPILOT_API_BASE` | A GitHub Enterprise tenant's own Copilot endpoint. Blank: github.com's. LiteLLM sends the calls to the endpoint the cached API key names before this one, and the report names the host they go to, never github.com's own. |
| `GITHUB_COPILOT_DEVICE_CODE_URL`, `GITHUB_COPILOT_ACCESS_TOKEN_URL`, `GITHUB_COPILOT_API_KEY_URL` | A `*.ghe.com` tenant's login and key endpoints, as `.env.example` shows. Blank: github.com's. |
| `GITHUB_COPILOT_CLIENT_ID` | The OAuth app the login asks GitHub's device flow for. Blank: the one LiteLLM uses. |
| `SSL_CERT_FILE` | A PEM bundle of roots to trust beside the operating system's, for a proxy whose root the machine does not hold. |
| `LITELLM_LOCAL_MODEL_COST_MAP` | Keeps LiteLLM to the price list its pinned version ships, never the network's. Set by the reviewer when unset. |

Copilot is the arm this reviewer targets and the default; Gemini is first-class too. The Copilot arm needs a GitHub
account whose plan lets it choose a model, Copilot Free and Student choosing for themselves, and a one-time
`uv run adk-review-login`, or `adk-review-login` once installed: it prints a code to enter at GitHub in a browser, then
caches a token readable by the account alone. Ctrl-C stops it with one sentence and 130, and caches no new token.
Calls are billed to that seat, as its plan bills Copilot chat. A GitHub Enterprise tenant with its own endpoints sets
them in `GITHUB_COPILOT_API_BASE` and the login's `GITHUB_COPILOT_*_URL` variables, as `.env.example` shows.
Certificates are verified through the operating system's own store, so a company proxy's root the machine trusts, the
reviewer trusts too.

What a Copilot review can say, and what to do:

- `The Copilot arm needs a cached token at …`, exit 2: run `adk-review-login` (`uv run adk-review-login` in the
  checkout).
- `[models] model=… cannot judge at temperature 0`, or the flag or the setting that named it, exit 2: name another
  model.
- `model_not_supported`, under the guideline it stopped, exit 3: the plan or the organisation's Copilot policy leaves
  that model off. Run `adk-review --list-models`, as the report says: it lists the models Copilot serves you, each
  marked `usable`, `off` or `refused`. Name a `usable` one in `config.toml`'s `[models]` or `[models.guidelines]`, or
  by its flag.
- A 401 from Copilot, or `Failed to refresh API key`, exit 3: the token was revoked or the seat lost Copilot. An
  outage of GitHub's reads the same, and so does a proxy that blocks `api.github.com`. Run the review again. If it
  fails again, run `adk-review-login --force` with an account that has a Copilot seat.
- A 429, exit 3: Copilot's per-user rate limit, which GitHub does not publish; wait, or name a `fallback` model.
  Where Copilot names when it clears, the report says when to try again. No
  call of the review after it is sent, each named `RATE_LIMITED`, since the limit lasts hours and a review with a hole
  is run again.
- `… holds no address a request can go to`, or `The proxy's address … cannot be used`, exit 2, before anything is sent:
  correct the setting the line names, in `.env`, your shell or your system. Copilot's addresses are whole ones with no
  login, as `.env.example` shows them. A proxy's is `http://host:port`, its login before the host where it wants one,
  `http://name:password@host:port`: write a `/` in the password as `%2F`, a `#` as `%23` and a `?` as `%3F`. The
  reviewer uses no SOCKS proxy. The line never shows the address, since it can hold a login.
- `Connection error: …`, exit 3, after `Failed to refresh API key` too, where the key a call is sent with had run out:
  the request got no answer. The line names the host and the cause where they are known, in your system's own words.
  Where the connection was cut, as `Server disconnected` says, run the review again. Else let that host through the
  firewall. Where a proxy stands between, the reviewer uses your system's, or the one `HTTPS_PROXY` names. A 407 is the
  proxy's: it wants a login, which goes into that variable's address.
- `SSLCertVerificationError` in that line: a proxy's root the machine does not trust. Set `SSL_CERT_FILE` to a PEM
  bundle that holds it. Each system adds its own words: "certificate is not trusted" on macOS,
  `CERTIFICATE_VERIFY_FAILED` on Linux, a sentence of Windows' own.

## The Copilot route

The Copilot arm reaches your seat through LiteLLM, which tells GitHub that each call comes from VS Code's chat. GitHub's
[policies](https://docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies) forbid
"excessive automated bulk activity". Users report a [warning](https://github.com/orgs/community/discussions/184357) and
a [suspended seat](https://github.com/orgs/community/discussions/186400), where GitHub's mail named scripted use and
unsupported clients. Two reports are a risk, not proof of a ban. So choose the arm by who starts the review:

- **You start it**, on a change of yours: the Copilot arm. Neither git hook below calls it, since both run
  `default-rules`, which calls no model.
- **A pipeline starts it**: `--profile default-rules`, which calls no model, or `--provider gemini` with the pipeline's
  own key. Keep the Copilot arm off every runner, your own machines' too.

## What leaves the machine

Code leaves the machine only where a guideline runs, and only for the model of the arm the review uses. A review under
`rules-only`, `default-rules` or `demo`, `--check rule.<name>`, `--dry-run`, `--list-checks`, `--explain` and `--try`
send nothing anywhere, and so do the commit and push hooks. `--list-models` sends no code: it asks the arm for its list of
models, with the login or the key a review uses.

| Sent to the model | What |
|---|---|
| The change | Git's diff of each file a guideline reads, a Python file it modifies widened to the function or class around each hunk, up to `--diff-cap`, the files left out named |
| Around the change | Each changed file's blast radius, the paths of the files that import it; each use of a function, method or class the change touched, a call, a class's creation, a decorator or a pytest fixture's request, a call that only may run it, through an override or one of several classes, said to, the first few with a few lines around them and the rest by file and line, the calls one step further outside tests by file and line, and the paths of the test files that reach it; each line that reads or names a constant or a class attribute the change touched, shown the same way, but for the calls one step further; the paths of the test files that reach each function or method the change added, or touched where no line it left alone uses it; and the first lines of each project function, class or parent method an added line calls or overrides, and of each property it reads |
| To `guideline.requirements` | The work items given with `--work-items`, as text, fenced as the change is; no other guideline but `guideline.intent`, which reads their acceptance criteria as claims, and no verifier is shown them |
| To `guideline.intent` | The claims the pull request's title and description, given with `--pull-request`, and the work items' acceptance criteria make, numbered, fenced as the change is; no other guideline and no verifier is shown them |
| To the second model, unless `--no-verify` | Each finding, with its title, reason and quote, whether its fix is wanted, and the parts of the change in the files that hold findings, never its suggested change or code |
| In chat, `adk web` | What you type, and the review's findings, which its verdict writes up |

Never sent: the lines of a file that holds a private key; the threads given with `--threads`, which only the
hand-off quotes; the reviewer's own `.env`, its keys and the Copilot token; a file the
change did not touch, but the lines around a use of what the change touched. Every request is scrubbed first: each credential shape the
reviewer knows is replaced, and a request the scrub cannot read is never sent, its guideline failing as a hole. The
scrub removes credentials alone: personal data in the change, a customer's name or address in a fixture say, is sent as
it stands.

Where it goes: on Copilot, to GitHub's Copilot endpoint, or your GitHub Enterprise tenant's, `GITHUB_COPILOT_API_BASE`,
billed to the seat that logged in, the one-time login talking to GitHub's device flow; on Gemini, to Google's Gemini
API with `GOOGLE_API_KEY`, or to Vertex AI in your project. The report names the model and the arm, and Vertex AI or
the tenant's host where the arm goes through one. What a provider keeps, and for how long, is set by its terms for
your plan. On Copilot Free, Pro and Pro+, GitHub may train its models on what is sent, unless you opt out: open
`github.com/settings/copilot` and choose so under "Privacy". Copilot Business and Enterprise do not train on it.
Google's terms for the Gemini API's free tier let it use what is sent to improve its products, and let
people read it, and say to send nothing confidential there; a Cloud project with billing, and any account in the EEA,
Switzerland or the UK, fall under its paid terms, which use no prompt to improve its products. A new paid Gemini API
project stores each request unless the request says not to: through `GOOGLE_API_KEY` each request the reviewer sends
says so, the chat's too.
Vertex AI keeps your project's own logging setting.

Nothing else is sent. Git runs locally and never fetches. LiteLLM reads the price list its pinned version ships, never
the network's. The command sends no telemetry, and records ADK's spans only to the file `--trace` names, never to an
`OTEL_EXPORTER_OTLP_*` endpoint the environment names; `adk web`, ADK's own server, exports its spans there where one
is set. A run writes only the files its flags name, `--json`, `--comment`, `--handoff`, `--junit`, `--cache`,
`--debug-log`, `--trace` and `--record`, and nothing into the repository under review. The front end adds calls of its
own, a `git fetch` and Azure DevOps, which `tui/README.md` lists.

## The report

The report prints, in order: the title; the verdict, with the findings at the bar beside it and what sits below the bar
counted by severity; a table of the kept findings, the most severe first, up to 30 and the rest counted, with its place,
its title and each check that found it, counted where one found the lines more than once; what was reviewed — the
repository, the branch and its base with their commits, the merge base, the model where a guideline ran, the profile and
every check it left off, the scope, the changed files, and each file not read, skipped or untracked; under `--all`, the
project's health; the blast radius; a section for each check that found something, with its findings, their evidence and
fix, a guideline's reason beside each of its findings, each other reading of the same lines, by another check or the
same one, under the finding it repeats with its own place, a count of its own listed under another finding, or that it
failed, and why, then one line naming the checks that found nothing; then what a previous review found and this one no
longer does (with `--previous`), the findings dropped for a quote the diff does not bear out, those set aside for
calling valid code a syntax error, how many it flagged possibly already done, what the verifier refuted, disputed or
could not judge (with `--verify`), how many duplicates were folded, how many secrets were redacted, and the spend; where
`guideline.intent` ran, the checklist: each claim the pull request and its work items make, by its label, done, partly
done, not seen in the change or unclear from the code, where it was said, the lines that bear a done one out and the
model's note, or why it could not be made, which never decides the verdict; then the next steps, by the verdict and what
was kept: that a degraded review needs what it could not check checked by hand, what to fix, then to commit and review
that commit (to stage and run the same command again, under `--staged`), what is worth a look, and the flags that write
the findings as a comment or for a coding agent, or that there is nothing to fix. Every string the branch wrote is made
safe to print: no credential, no control character or other character a reader cannot see, no CI runner's command, no
HTML comment, and no HTML tag outside a code span. Progress goes to stderr, never into the report. Under `--quiet` a
review that passes prints nothing, and one that does not prints the whole report and names each file it wrote.

A guideline's quote shows each line as the head holds it, except a line the change deleted, which keeps its `-`, as a
diff prints it: the code a deleted line shows is gone from the branch. Where a finding quotes a line that starts with
`-`, read the line beside it that replaced it before you ask for a change. A line of the file that itself starts with
`-`, a YAML list item at the left edge, reads the same way, so check it against the diff. A comment and a hand-off
whose quotes hold a deleted line say what the `-` means, for the person or the coding agent that reads them, and
chat's verdict is told to say so where it quotes one.

## The JSON report

`--json FILE` writes the same review as data, whenever a review is decided, so never on exit 2. It is written beside
the path and moved into place, the operator's alone; an earlier file of that name is removed before the review, the
`--previous` report too where it names that file, so a run that ends in exit 2 leaves no JSON a pipeline could read as
its own: where one may, name `--json` apart from `--previous` and move it over after. Its
strings are as safe as the text report's, and plain text: a reader that renders one as markdown or HTML escapes it. A finding's `suggestion` is the one exception: Markdown, its code in fenced blocks and its words made safe as the comment's are, so a reader may render it as Markdown, or split it at its fences, as the front end does.

| Field | What it holds |
|---|---|
| `schema` | The format's version. It rises when a field changes its meaning or goes. `--previous` reads the version before too. |
| `verdict` | `APPROVED`, `REQUEST_CHANGES` or `DEGRADED`. |
| `exit_code` | The command's exit code. |
| `fail_on` | The bar. |
| `findings_at_fail_on` | How many kept findings sit at or above the bar. |
| `reviewed` | The repository, the head and its sha, the base, its sha and the merge base (null under `--all`), the scope, what `--path-exclude` left out, the files the skip list left to the rules, the files the review ignored, by `scan` and `third_party`, those no check could read among them, which the text report names apart, the untracked files under `--staged` (null otherwise), and the changed files. |
| `model` | The model and arm that ran, or null where no guideline ran. |
| `profile` | The profile, or the `--check` list. |
| `off` | Every check the profile left off, and a guideline that judges the change against its work items where the review was given none. |
| `checks` | Every check that ran, in report order. |
| `summary` | How many kept findings sit at each severity. |
| `health` | Under `--all`, the project's measures: files read whole, source and tests in files and lines, maintainability's grade (A to E, SIG's rating of the complexity profile, null with why where under ten or under 90% of the source files parsed), the source's function lines by McCabe complexity band, counted as ruff's C901 counts it, the source files that do not parse, the most complex functions, and each rule's findings in source and in tests by severity. Null for a review of a change. Security and correctness are counted, never graded; the verdict never reads any of it. |
| `findings` | Each kept finding: its fingerprint, check, file, line, the lines the diff places it on, whether one of them is a line the change added (null for a finding with no line), severity, title, evidence and suggestion, the suggestion's words on one line, made safe as the comment's are, and each piece of code in it a fenced block of its own lines: a block the model fenced, naming its language only where that is a language of code, or Python it ran into its words, as Python's parser reads it, after a line's start, a `: ` or the keyword of a statement such as `if` before one, up to where Python stops reading it or a sentence that parses, `This is safer.`, follows it (code a sentence follows on the same line stays in the words), and one line that holds a Python block laid out on its lines; `why` and `code`: the reason, a rule's own, for a ruff finding the "Why is this bad?" part of ruff's own page for its code, and a guideline's at any severity, and the corrected code: ruff's own fix for a ruff finding where ruff labels it safe, every edit of it stays on the finding's lines and it leaves a line, or a model's draft: a guideline's for a blocker or a major, or the second model's fix for any other finding it holds, a rule's too, at any severity, which the comment and the hand-off show for a blocker or a major alone, with its lines and indentation, both empty where there is none, `drafted`: whether that code is the second model's fix, a model's draft where a rule's own is its tool's, `sample`: whether it is an outline of a larger change, `...` for each body, to fill in and never apply, `suggestable`: whether that code can stand as a suggestion on those lines, which a pull request's page applies with one click by replacing them, so true only where every one is a line the change added, the quote holds no deleted line, the change has not done it already, and the code is the model's or ruff's own, with no credential hidden in it, no character or command opener changed and no cut, the code is no outline, the code repeats no line it leaves beside it, just above or below those lines or the first line of the block they stand in, a `guideline.tests` finding, or code that holds a test or a test's check, `assert`, `self.assertEqual` or `pytest.raises`, stands in a test's own file, since elsewhere it is most often a test to add (a fix of code that itself asserts is shown there, and not offered), and, in a file Python runs, the file still parses with the code in place, and `already_held`: whether it asks for what the branch already does, its suggested code what replaced the deleted lines it quotes, or its change a removal of deleted lines alone, so the change may have done it already, and `carried`: whether the review `--previous` names found it, of the same branches or the same head and base commits, and this run did not, a guideline's finding a model passed over, kept as a finding, at the bar too, with its earlier fingerprint and never as a suggestion: after a new commit only where its quoted lines still stand, on the lines they stand on now, and only where a verifier holds it; under `--staged`, or for a rule's finding, which code decides the same way each run, none is kept so. Such a finding is kept and decided on as any is; below the bar, and only where every finding on its lines is so, it is listed apart in the comment and the hand-off. A guideline's finding's evidence is the lines of the diff its quote stands on, as the file reads them, a line the change deleted with its `-`. A fingerprint is built from the check, the file and the evidence, never the line, so a finding keeps it when lines move; a linter roll-up's is built from its rule codes alone, never its counts or the lines it names. With `--previous`, `since_previous` says `seen` where the previous review found it, kept or not, `new` where it looked and did not, and null where it did not look: its check not run or unable to look, the file one no check read, skipped or third-party, or, for a guideline's finding, one it was not shown whole, or outside the scope it read where this review read another. A finding in a file this review skipped is never listed under `resolved`. |
| `old_findings` | Each finding already in the files the change touched and not caused by it: ruff's findings the base held too, the same code and ruff's same words on the same line, as the diff numbers each line the change kept, a count in them no higher, on lines the change did not touch. Listed apart, as in the comment and the hand-off, and never at the `--fail-on` bar. |
| `resolved` | With `--previous`, the earlier findings no longer found whose quoted lines are gone from the head, as that report wrote them: fixed; null without it, or where this review has a hole. |
| `unchanged` | With `--previous`, the earlier findings no longer found whose quoted lines all still stand at the head, read as the report writes a quote: a check passed over them, as a model can, and none is counted fixed; null as `resolved` is. Each says why no check looked at it again, `why_unchanged`, one of the reasons "An earlier review's findings" lists. A guideline's finding of the same branches or commits that a verifier holds is kept under `findings` instead, `carried`, and one it refutes is under `refuted`. A quote the report cut, or whose credential it hid, never stands, and is listed under `resolved`. |
| `could_not_look` | Each check that failed or could not look, and why. |
| `not_read` | Each changed file the review covers that no check can read whole, or where a guideline runs one it was not shown whole, unless the skip list names it, and why. An ignored file is never here, read or not: see `reviewed`. |
| `folded` | Each finding folded into another on the same lines, and the check it folded into. |
| `dropped` | Each finding dropped for a quote the diff does not bear out. |
| `dropped_at_fail_on` | How many of those sit at or above the bar. |
| `misread` | Each guideline's finding set aside, since it calls an `except` clause with no brackets a syntax error, which Python 3.14 runs, as "Limits" says: never at the bar, and no hole. |
| `verified` | Whether the second model checked the findings, as it does unless `--no-verify`. |
| `refuted` | Each finding a verifier refuted, and why. |
| `refuted_at_fail_on` | How many of those sit at or above the bar, but one carried from the previous review: each holds the verdict back, as a dropped one does. |
| `unverified` | Each finding a verifier could not judge, judged unsure, gave no judgement for, or refuted where it stands on no line of the change that verifier was shown, and why. |
| `disputed` | Each security rule's finding a verifier refuted, and why: kept, and counted at the bar as before. |
| `intent` | The checklist, where `guideline.intent` ran, else `null`: its `check`; its `claims`, each with its `number`, its `source`, its `text`, its `status` (`done`, `partly`, `not_seen` or `unclear`), the `file`, `line` and `evidence` that bear a done or partly one out, and the model's `note`; `more`, the claims past the cap; `withheld`, where each text no model was shown, holding a private key, was said; and `could_not_check`, why it could not be made, else `null`. The verdict and the exit code never read it. |
| `secrets_redacted` | How many secrets were redacted before any model read them. |
| `usage` | Model calls completed and attempted, tokens, the prompt tokens the provider served from its cache (`cached_tokens`), the ceiling, and each agent's row: a guideline under its check's id, a verifier under its own name, as `verifier_0`. |
| `seconds` | How long each agent took: a guideline under its check's id, a verifier under its own name. A guideline skipped because the change holds no file it reads has none, and so has an agent the run's deadline cut short, named under `could_not_look` or `unverified`. |
| `reviewer_version` | The reviewer's version. |
| `reviewer_commit` | The commit the reviewer ran from, where it ran from a checkout; `null` for an installed copy, which names its version alone. |

## An earlier review's findings

With `--previous`, each finding of the earlier review is matched with this review's by its fingerprint, and each ends
in one place. The TUI's Findings tab shows the same, as its tiers.

| What happened to it | Checked again | Where the report and the JSON list it | Tier in the TUI |
|---|---|---|---|
| This review found it, new since the earlier one or found by both | By this review | `findings`, `since_previous` `new` or `seen` | New |
| Not found again, and its quoted lines are gone from the head | No: its code is gone | `resolved`, counted fixed | Resolved |
| Not found again, a guideline's, its lines still at the head, and both reviews of the same branches by name or of the same commits | By the verifier, with or without `--verify`, one call for each 12 | Held: `findings`, `carried`. Refuted: `refuted`, dropped. Not judged: `findings`, unverified | New |
| As the row above, and it calls valid code a syntax error | By code, as "Limits" says | `misread`, never counted fixed | Not shown |
| Not found again, its lines still at the head, and not carried | No | `unchanged`, with its reason in `why_unchanged`; the report counts them | Unchanged |
| Its check did not run this time, or its file is outside the scope | Not compared | Nowhere, and never counted fixed | Not shown |
| This review has a hole | Not compared | Nothing counted fixed | Not shown |

An earlier review's own unchanged finding is carried and checked again as its kept ones are. A finding already in the
files before the change, `old_findings`, is the base's, listed apart, and the TUI's Old tier: it is never counted fixed
or unchanged, and one found again is `seen`. A claim that the earlier review set aside, `misread`, was no open point:
the next finding on its line is `new`. An earlier finding that quotes a line the change deleted is counted fixed once no
check finds it again, since the head no longer holds that line.

`why_unchanged` names one reason, the one the carry acted on:

| `why_unchanged` | When |
|---|---|
| A rule found it. A rule gives the same answer on the same code, so no model checks it again. | A rule's finding. One not found again means its code, a setting or the rule changed. |
| Its lines are no longer in the change, so no finding is kept on them. | After a new commit, the base holds the lines, or the change's diff no longer does. |
| This review and the earlier one read other commits, and their branches do not match by name. | Other commits, and a head or base named by `HEAD`, a commit, `main~1` or another branch. |
| A review of staged files carries no earlier finding, since the index changes with no commit. | A review under `--staged`. |
| The earlier report names no commits it read, so no finding of it is matched. | An earlier report that names no commits, as one edited by hand. |
| The earlier report cannot give it back whole, as after an edit by hand. | A finding edited past the report's form. |

## Limits

| What | Limit | Where |
|---|---|---|
| One file's diff a guideline reads, unless `diff_cap` or `--diff-cap` names another | 90,000 characters | `collect/diff.py`, `DIFF_CAP_CHARS` |
| One Python file's diff read within the function around each hunk, past which it is read as git prints it | 16,000 characters | `collect/diff.py`, `WIDEN_CAP_CHARS` |
| All the diffs the guidelines read | 250,000 characters | `collect/change.py`, `BLOCK_CAP_CHARS` |
| The most complex functions the health section names | 5 | `core/health.py`, `WORST_SHOWN` |
| The findings the table under the verdict shows, the most severe first | 30 | `deliver/report.py`, `TABLE_ROWS` |
| The comment for the branch's author, the most severe points first and the rest counted | 60,000 characters | `deliver/report.py`, `COMMENT_MAX_CHARS` |
| The other readings of one point's lines the comment names, the rest counted | 5 | `deliver/report.py`, `ALSO_SHOWN` |
| Each name in the file names `--comment` and `--handoff` make, repository and branches alike | 40 characters | `review.py`, `COMMENT_NAME_CHARS` |
| Python source files parsed before maintainability is graded | 10 | `core/health.py`, `FILES_AT_LEAST` |
| One thread of a pull request the hand-off quotes, its comments together, and its file's path, each cut past it | 4,000 characters | `deliver/threads.py`, `THREAD_MAX_CHARS` |
| The open threads of a pull request the hand-off quotes, and apart the decided ones, the rest of each counted | 50 | `deliver/threads.py`, `THREADS_SHOWN` |
| One comment's author's name the hand-off names, cut past it | 80 characters | `deliver/threads.py`, `AUTHOR_MAX_CHARS` |
| The work items a pull request links the hand-off quotes, the rest counted | 10 | `deliver/work_items.py`, `WORK_ITEMS_SHOWN` |
| One work item the hand-off quotes, its title and its text together, cut past it | 6,000 characters | `deliver/work_items.py`, `WORK_ITEM_MAX_CHARS` |
| The claims the checklist lists and a model labels, in order, the rest counted | 40 | `core/intent.py`, `CLAIMS_MAX` |
| One claim, cut past it | 400 characters | `core/intent.py`, `CLAIM_MAX_CHARS` |
| The changed files the checklist is told it is not shown, the rest counted | 20 | `core/intent.py`, `UNSEEN_SHOWN` |
| How often a person at a terminal is told what the review still waits on | 10 seconds | `review.py`, `HEARTBEAT_SECONDS` |
| Ignored files the chat verdict names; it counts the rest | 20 | `judge/agents.py`, `IGNORED_NAMED` |
| The steps the blast radius takes in all, one for each cycle of imports a walk reaches: past them, a radius is not counted, and says so | 2,000,000 steps | `core/blast.py`, `RADIUS_STEPS` |
| One file at the head the rules and the radius read, and one file `--try` reads | 1,000,000 bytes | `collect/git.py`, `MAX_FILE_BYTES` |
| The start of a file a link names in which a NUL makes it binary, as git reads one | 8,000 bytes | `collect/git.py`, `BINARY_BYTES` |
| The head's Python files read for the tree rules and the radius, the changed ones first, then, past it, those that name a function, class or module the change touched, in all; every link at the head, the changed ones first, read to follow a changed link, in all; and the changed files' texts, in all | 20,000,000 bytes | `collect/git.py`, `MAX_TREE_BYTES` |
| The links one symbolic link is followed through, as Linux follows them: past them, it names no file | 40 links | `core/paths.py`, `LINK_HOPS` |
| The parts of a path a review follows its links through, in all: past them, a link not yet followed is a hole for a rule that reads it whole and for each line rule | 2,000,000 parts | `core/paths.py`, `LINK_STEPS` |
| One git call | 30 seconds | `collect/git.py`, `GIT_TIMEOUT_S` |
| One ruff run | 60 seconds | `collect/ruff.py`, `RUFF_TIMEOUT_S` |
| One pyrefly run | 60 seconds | `collect/pyrefly.py`, `PYREFLY_TIMEOUT_S` |
| Pyrefly's answer the rules read: past it, none of it is read, a hole | 64,000,000 bytes | `collect/pyrefly.py`, `PYREFLY_ANSWER_MAX_BYTES` |
| The findings one ruff run names that the rules read: past them, a hole | 500,000 findings | `collect/ruff.py`, `RUFF_FINDINGS_MAX` |
| One model call, every retry Copilot's client makes of it included, and a reply asked for again | 180 seconds | `judge/config.py`, `REQUEST_TIMEOUT_S` |
| A model's own reply it is shown again, where it did not fit its schema | 20,000 characters | `judge/config.py`, `AGAIN_MAX_CHARS` |
| One try for the short-lived key each Copilot call is sent with, LiteLLM trying several times | 10 seconds | `judge/config.py`, `KEY_TIMEOUT_S` |
| One answer of GitHub's to `adk-review-login` | 30 seconds | `login.py`, `ANSWER_TIMEOUT_S` |
| Copilot's model list, `--list-models` | 30 seconds | `judge/config.py`, `MODELS_TIMEOUT_S` |
| The longest wait a rate limit's header is read as naming, past which the report names none | 604,800 seconds | `judge/plugins.py`, `WAIT_MAX_S` |
| One run of the guidelines, or of the verifiers | 600 seconds | `judge/config.py`, `RUN_DEADLINE_S` |
| Model calls in flight at once | 3 | `judge/config.py`, `CONCURRENCY` |
| The radius a guideline is shown | 20,000 characters | `judge/agents.py`, `BLAST_CAP_CHARS` |
| The uses of what the change touched a guideline is shown beside the radius, and a verifier beside the change: a function's, a method's and a class's, those shown with their lines before those named by file and line, then a constant's in the same order, then the tests of added functions; the cut takes the last first | 20,000 characters | `judge/agents.py`, `CALLERS_CAP_CHARS` |
| The uses of one changed definition a guideline is shown with the lines around them, the source's before the tests', a use from each file before a second | 3 | `collect/change.py`, `CALLS_SHOWN` |
| The lines shown around each of those uses, each way | 3 | `collect/change.py`, `CALL_CONTEXT` |
| The further uses of one changed definition a guideline is shown by file and line alone | 10 | `collect/codemap.py`, `USES_LISTED` |
| The calls one step further a guideline is shown for one changed definition, outside tests: the calls into a definition that uses it, by file and line | 5 | `collect/codemap.py`, `FURTHER_SHOWN` |
| The test files a guideline is shown by name as reaching one definition the change touched or added | 10 | `collect/codemap.py`, `TESTS_NAMED` |
| The definitions the change calls or overrides a guideline is shown after those calls, and a verifier | 12,000 characters | `judge/agents.py`, `CALLEES_CAP_CHARS` |
| The definitions the change calls or overrides a guideline is shown, in the order the change first calls each, the source's calls before the tests' | 8 | `collect/change.py`, `CALLEES_SHOWN` |
| The lines shown of each of those definitions, from its first | 20 | `collect/change.py`, `CALLEE_LINES` |
| Every check's findings chat's verdict reads, grounded and decided; and one call's findings a verifier judges under `--verify`, a finding past it kept and named unjudged | 20,000 characters | `judge/agents.py`, `FINDINGS_CAP_CHARS` |
| The findings one verifier call judges once a second file joins it: a file past it alone is a call of its own | 12 | `judge/verify.py`, `CHUNK_FINDINGS_MAX` |
| A rule's reason a verifier reads, its cut named | 200 characters | `judge/verify.py`, `RULE_REASON_MAX_CHARS` |
| The change one verifier call reads once a second file joins it, each file's part once or the whole change | 40,000 characters | `judge/verify.py`, `CHUNK_CAP_CHARS` |
| The changed-files list a model reads in chat | 20,000 characters | `judge/tools.py`, `LISTED_MAX_CHARS` |
| A tool's findings listed for one file by a rule that names ruff or pyrefly, or pyrefly over the radius; the rest are counted in one finding | 50 | `judge/rule_helpers/diagnostics.py`, `PER_FILE` |
| A finding's evidence in the report | 400 characters | `core/text.py`, `EVIDENCE_MAX_CHARS` |
| A reason in the report: why a check failed, a verifier's word, a provider's error, a dropped finding's file as a model wrote it | 400 characters | `core/text.py`, `REASON_MAX_CHARS` |
| A finding's title, as a model wrote it | 300 characters | `core/text.py`, `TITLE_MAX_CHARS` |
| A finding's change, as a model wrote it | 1,200 characters | `core/text.py`, `SUGGESTION_MAX_CHARS` |
| The places a finding's change is read for Python run into its words, each a line's start, just after a `: ` or a statement's keyword before one | 20 | `core/verdict.py`, `CODE_STARTS_MAX` |
| A finding's reason, as a model wrote it | 800 characters | `core/text.py`, `WHY_MAX_CHARS` |
| A finding's corrected code, as a model wrote it | 1,200 characters | `core/text.py`, `CODE_MAX_CHARS` |
| Ruff's own reason a ruff finding gives, from ruff's page for its code, cut between its sentences | 600 characters | `collect/ruff.py`, `RUFF_REASON_MAX_CHARS` |

A file past a guideline's cap is named under "not read", and the review ends in exit 3: a hole, never "nothing
found". `--path` narrows a review to fit. A file past all the diffs the guidelines read names the `--path` of the
planned run that reads it, one that fits. A branch too large for one run is reviewed in parts, each with its own
verdict: its dry run prints them, ready to copy, the guidelines a part at a time, then the rules over the whole change.
Each part is named in the fewer flags: its own folders as `--path`, or what it leaves out as `--path-exclude`, the other
parts and any changed file no part names, a skipped one aside. On a tie it keeps `--path`. Under the default profile
they read so:

```
adk-review <repo> --head <branch> --base develop --dry-run
adk-review <repo> --head <branch> --base develop --check guideline.security --check guideline.tests --check guideline.complexity --path-exclude=tests --comment
adk-review <repo> --head <branch> --base develop --check guideline.security --check guideline.tests --check guideline.complexity --path=tests --comment
adk-review <repo> --head <branch> --base develop --profile default-rules --comment
```

A file that holds a private key is shown to no model: its header or footer on a line of its own, as a key file, a YAML
block or a Python string holds one, a Python string of the header or the footer and its line break alone, as a key
joined from strings is written, a PuTTY key's header, or a key in base64 opening a line or wrapped over lines after a
name, as a dotenv value holds one. A notebook's cell is read as the code it holds. A diff shows three lines around each
change, so a change beside a key, or inside one, would show lines of it that no redaction can tell for a key's. Where a
guideline runs, the file is named under "not read", and the review ends in exit 3. The rules still read it, and a review
with no guideline names no hole for it. In every review, a rule's finding there names its line and withholds its quote,
and `--verify` asks no verifier of it. Move the key out of the file, which is best, since a key belongs in a secret
store, or add the file to the skip list:

```
adk-review <repo> --head <branch> --base main --skip config/deploy.yaml
```

A change that removes a key from a file is named the same way, since a guideline reads what a change deletes, and its
note says to rotate the key: the git history still holds it, so anyone who can read the repository can read the key.

A key written another way is not told apart: in a string that holds more than its header, in a list joined at run
time, or in base64 that does not open a line. Nor is a key in a file past the 1,000,000 bytes above, which is read by
its diff alone. Of such a key, the redaction hides what it reads as one: a header, the key's lines and a footer that a
diff shows together, none of them in quotes, or base64 on one line.

The review plans the parts itself, before any model call, from what each file takes of the diffs the guidelines read: a
folder whole where it fits, else its folders and files one level down. `--dry-run` prints each run as a command to copy:
this review's guidelines alone, with its repository, branches, globs and a `--diff-cap` it was given, since the plan is
made at that cap. Then it prints one run of the review's rules over the whole change, in the review's own `--path`, with
no model call: the rules read files no part reads, a skip-listed lockfile or a README, and each rule's finding is
reported once. Give each run any other flag the review had, but no `--path`, `--profile`, `--check` or `--pull-request`,
since no run there labels the claims, nor `--work-items` where the checklist alone read them and no `--handoff` quotes
them, as the plan says, and give each its own `--json`, `--junit`, `--comment` or `--handoff` file. A `--max-tokens`
ceiling holds for each run alone, so parts spend up to that much each. Each part's guidelines are told how many changed
files lie outside its folders, so a test there is no test missing. A review prints the same before its first model call.
At a terminal it asks whether to go on, and a stop is exit 2; a pipeline goes on, and the files it cannot read are a
hole, exit 3.

Or leave a folder's files to the rules, as the skip list does: `--skip "tests/**/testing_tools/**"`. With no guideline
on, a cut is no hole: the cap is the guidelines' limit, and the rules read every added line.

A changed file's diff is read whole, whatever its size: a file past `MAX_FILE_BYTES` is still read as far as its diff
shows it. That costs memory about 25 times the file's size. Measured: a branch adding a 112 MB Python file took 22.5 s
and 2.9 GB before the review ended in exit 3. The pre-push hook read the commit again: 3.3 s and 2.2 GB at its peak.
GitHub refuses a file over 100 MB. `--path` narrows a review by hand around a large file.
A review that changes a Python file other than a test parses the head's Python files, up to `MAX_TREE_BYTES`, at
about 33 bytes of memory a byte of source. Measured over a million lines, LiteLLM's and pydantic's: 0.8 to 0.9 GB at
the review's peak, two pyrefly runs of about 0.4 GB each beside it, and 1.7 GB under `--all`. Size a pipeline's
runner for it.

The checks that read code as a syntax tree read it with the Python the reviewer runs on: `callers`, `broken-uses`,
`private-patch`, `tests-offline`, `cognitive-complexity`, `sensitive-logging`, `cors-credentials`,
`client-error-as-500`, the import graph `radius-types` and the blast radius follow, and the health section. They leave
out a file that Python does not parse. A real syntax error is still named, by `lint`, as `invalid-syntax`, a major. But
ruff's parser knows a newer Python's syntax, so a file written for one, as a `lazy import` is for 3.15 on a reviewer run
on 3.14, is no syntax error to `lint`: no check that parses names it, and no hole says so. The line rules, ruff's rules
and pyrefly's still read it, but `lint` cannot weigh there a string ruff names as a possible password, S105 to S107, and
keeps it as a major.

`lint` names an undefined name, F821, only where the Python the reviewer runs on has none by it, whatever
`requires-python` says. A class named in an annotation above its own end runs on 3.14, so `lint` does not name it, and
it is a `NameError` on 3.13. It fails on 3.14 too where a decorator reads the annotation as the module loads, as
`singledispatch`'s `register` does. Run the project's own tests on each Python it supports.

`callers` reads a function or a class defined directly at a module's top. It skips one defined under an `if`, a
`with`, a loop or a `try` there: measured over six projects, 11 of their 3,442 Python files define one so.
`radius-types` still names a call that no longer fits such a function, and the guidelines are shown its callers.
`callers` reads no error that a test expects. It names a call that no longer fits under
`with pytest.raises(TypeError):`, and a removed name under `with pytest.raises(AttributeError):`, though the test
passes. `broken-uses` leaves such a call alone, and names such a use only on a line that the change left alone.

`radius-types` reads a copy of the project's Python files, written into the system's temporary folder. Where the system
refuses to write one that the change touches or that imports what it touches, the rule is a hole, exit 3, and names it.
Windows refuses a path past 260 characters unless its long paths are on. Set `TMPDIR` to a folder that exists and has a
short path, `C:\t`, and run the review again. The report does not say so where a file that the change touches imports a
refused one: the calls between them go unchecked. A file is left out, and the report does not say so, where its path
holds another sign than a letter, a digit, `_`, `-`, a dot or a space, as `a~b.py`, or a name Windows keeps for a
device, as `aux.py`: rename it to have it read.

`named-secrets` names a value under `credentials` or a key by its kind, `private_key`, `signing_key` or `access_key`,
only where it has a key's own shape: 20 characters or more that change between capitals, letters and digits. A path or
plain words there is no finding, but the redaction hides it where it stands in one of the forms below.

A key of a vendor's own shape is found and hidden wherever it stands on one line. So are a password in a URL,
`redis://:...@host`, and, where it holds a digit, an `Authorization` header's token or a secret in a URL's query,
`?api_key=...`. Any other password, token or secret is read in these forms alone:

- in quotes after its name, on one line, 6 characters or more: `password = "..."`;
- the same after a name in quotes that code sets, `config["SECRET_KEY"] = "..."`;
- the same as the default of a read of the environment, `os.getenv("DB_PASSWORD", "...")` or
  `os.environ.get("DB_PASSWORD") or "..."`;
- without quotes, alone on its line after its name, 8 characters or more with a digit among them and no space, quote,
  bracket or `#`: `DB_PASSWORD=...` or `DB_PASSWORD: ...`.

The forms in quotes are read in a notebook's cell too, where JSON writes each `"` of the code as `\"`. So they are in
JSON inside a string, `"{\"password\": \"...\"}"`.

A form's message can read as a password: `"Required"`, given to `"password"` in a dictionary, is a finding. Say
`password` or `passwords` in the message, `"Passwords do not match"`, and it is a label: `named-secrets` names none, and
`lint` only one with no space, `"password_required"`, as a minor. In the second and the third form, `named-secrets`
takes several words for a message, and any value with a letter outside ASCII, so it names neither
`errors["password"] = "This field is required"` nor `os.getenv("DB_PASSWORD", "Not Set")`. It names an app password as
Google writes one, `abcd efgh ijkl mnop`, and misses any other password or passphrase of several words, `"Correct
Horse"`, or with such a letter there. It misses a token with a space in it too, `"Bearer ..."`, where the name says
password as well, `password_reset_token`. `lint` names each of these in the second form, a message too, where ruff's
S105 reads it: in Python, in a string and not in bytes, and under `db_password` and not under `dbPassword`.

`PWD` is ODBC's name for a password and the shell's for its folder. The second and the third form do not read it, nor
`OLDPWD`: `os.environ["PWD"] = "/usr/src/app"` is no finding of `named-secrets`, though ruff's S105 makes it one of
`lint`. The other two read it: `"/usr/src/app"`, given to `"PWD"` in a dictionary, is a finding, and so is
`/usr/src/app1`, given to `PWD` in a YAML file.

In any other form no finding names it, and a model can read it. Common ones, with the line to write instead where one is
read:

- with no digit, `DB_PASSWORD=correcthorsebattery`: write `DB_PASSWORD="..."`;
- with a comment or a command after it, `DB_PASSWORD=... # prod`: write `DB_PASSWORD="..." # prod`;
- inside a sentence, a pull request's too, `set DB_PASSWORD=... first`: write `set DB_PASSWORD="..." first`;
- as an item of a YAML list, `- password: ...`: write `- password: "..."`;
- as an item of a Docker Compose list, `- DB_PASSWORD=...`: write `DB_PASSWORD: ...`;
- without quotes in a notebook's cell, `%env DB_PASSWORD=...`: write `os.environ["DB_PASSWORD"] = "..."`;
- on a Dockerfile's `ENV` line after another pair, `ENV A=1 DB_PASSWORD=...`: write `ENV A=1 DB_PASSWORD="..."`;
- on an `ENV` line that ends in a backslash, `ENV DB_PASSWORD=... \`: write `ENV DB_PASSWORD="..." \`;
- on an `ENV` line with no `=`, `ENV DB_PASSWORD ...`: write `ENV DB_PASSWORD=...`;
- as the default of any other call, `config("DB_PASSWORD", default="...")`, `settings.get("DB_PASSWORD", "...")`,
  `Field(default="...")` or `add_argument("--password", default="...")`;
- as an argument or a member with no name of its own, `SecretStr("...")`, `setenv("DB_PASSWORD", "...")` or
  `auth=("admin", "...")`;
- after a name that ends in a digit, `db_password2 = "..."`: write `db_password_2 = "..."`;
- opening with `$`, `%`, `{` or `<`, which reads as a template, in quotes too: `password = "$..."`, and a Docker Compose
  default, `DB_PASSWORD: ${DB_PASSWORD:-...}`;
- in triple quotes, `password = """..."""`, or split over lines;
- after Ruby's or PHP's `=>`, `'password' => '...'`, or a Makefile's spaced `:=`, `PASSWORD := ...`;
- in words that hold the other quote, `password = "my dog's ..."`;
- past a quote of its own kind behind a backslash, `password = "my\"..."`: write `password = 'my"...'`;
- after a prompt's text that ends in the name and a colon, `ask("Password: ", "...")`.

A guideline also reads code beside the change: the lines around a call, and each function the change calls, every line
behind its number. A password without quotes is not hidden there. Python holds one only in a string of several lines:
write it in quotes there too.

Where several folders hold a module or a package of one name, as two services that each hold a package `app` do, an
import reads the copy in a folder above the importing file, as Python runs it, and only where exactly one folder above
holds one. Where none does or two do, which copy runs turns on how the file is run, and no copy is picked: `callers`
names no call through that import. Nor is one picked where a package on the way may extend its `__path__`, as
`pkgutil.extend_path` lets it, or names `__path__` at all, or was not read. Where the importing file's own copy is a
regular package, a submodule it lacks is missing, as Python finds it, though another copy holds one: a module moved in
one service is named where that service still imports it. `radius-types` reads each such folder with itself first among
the folders pyrefly searches. A module that one folder alone holds is read as that folder's from any file, since a
configuration the reviewer does not read may put the folder on the path. So where one of two services renames its
package whole, an import of the old name reads the other service's copy, and `callers` names it only where that copy
lacks the name.

The code map, which `broken-uses` reads and which shows the guidelines who uses what the change touched, reads the
project's own configuration where it says which folders a file imports from: pytest's `pythonpath`, a packaged project's
install roots (setuptools', hatch's, poetry's and uv_build's settings, else `src` where it holds Python), and a uv
workspace's members, in `pyproject.toml`, `setup.cfg`, `setup.py`, `tox.ini`, `pytest.ini`, `pytest.toml`, `.pytest.ini`
or `.pytest.toml`. It reads
each as the merge base holds it, as text, and never runs one: a branch cannot change how its own imports are read for
its review, not even by deleting or moving the file. So a branch that moves its source folder and updates the
configuration to match is read by the old one. Each import of the moved code is then named as broken, though the
project's tests still run. Such a finding is false where the new configuration puts the moved folder on the path. A
folder no configuration puts on the path is not guessed: where a test imports `payments.charge` from a `src` folder, and
the project is not packaged and sets no `pythonpath`, the import reads as one from outside the project, and a break
through it is not named. Where codegraph fails, `broken-uses` is a hole, exit 3, and the guidelines are shown the calls
the reviewer's own reading finds, which reads a call through a type hint naming two classes as a call of each. From the
map, a call through such a hint, `bill: Billing | Card`, is shown as one that may run either class's method. codegraph
follows no such hint on a function's return, an attribute or a module variable. Nor does it follow a name bound two
ways, such as an import with a fallback, `except ImportError: helper = None`: a call of it is shown to no guideline.
A constant set in two places, one in each arm of an `if`, is read at the first alone: a change of the second shows no
reader. Nor does a change of a line that builds one up later, `APPS += [...]` or `APPS.append(...)`. Code moved to a new
file names the tests that reach it, but no line left alone that uses it. A name the file defined before and now imports
from a file the change left alone shows no user either, nor does an attribute turned into a method. A test file named as
reaching a function may replace that function with a mock, or reach a method only through a call on its base class,
which may run another class's. One not named may still reach it, through a call codegraph cannot follow. A change that
only adds Python files, and `--all`, build no map: the guidelines are then shown no constant's readers and no test that
reaches a function.

The workflow rules, `pinned-actions` and `script-injection`, read a workflow line by line, as YAML is written: a key
with its value on its line, or on the line under it, plain or as a block. A spelling written only to hide the value
passes them: a quoted escape, a tag such as `!!str`, or an anchor. YAML reads each as the same value, and the workflow
is still in the diff, for a person and the guidelines. In an Azure pipeline, `azure-pipelines*.yml` or a file in the
`.azure-pipelines` folder, `script-injection` names a commit's message pasted into a script with macro syntax,
`$(Build.SourceVersionMessage)`: a squash merge makes a pull request's title that message. A pipeline under another
path, a branch's name, and a task's input other than a script are not read there. In a GitHub workflow it names
`allow-unsafe-pr-checkout: true` under every trigger, though the line acts under `pull_request_target` and
`workflow_run` alone: a reusable workflow gets its trigger from its caller. `reviewer-instructions` reads an order
wrapped over lines from the line the change added: an order the base began on a line the change kept, and the change
ends, is not named. `cognitive-complexity` weighs a function against the one of its name its file held: a function moved
in from another file reads as new, and so does one renamed or moved and edited in one change. Where a change adds or
removes a function of a name the file holds more than one of, a property's setter, a hard one beside a hard one is not
named. `sensitive-logging` names a value on a line the change added: one under a call whose first line alone changed is
not named, nor one logged through `print` or passed through a call on its way, other than a string's own `format`. A sum
of two counts named as credentials are, `max_token + used_token`, is named: `+` joins strings too. `cors-credentials`
reads one class, Starlette's `CORSMiddleware`, which is FastAPI's too, and only what its call spells out: `*`, and a
pattern that fits every address, `allow_origin_regex=".*"` or `"https?://.*"`. It does not name a list or a pattern held
by a name or read from a setting, nor a pattern that is open in another way, nor another framework's setting.
`client-error-as-500` reads the `HTTPException` of FastAPI and Starlette, where both statuses are written out and the
5xx is all the handler answers. It does not name a status that a variable holds, an error that an inner `try` catches
and raises again, a handler that may also `return` an answer or raise another error, nor another framework's error,
Flask's `abort(404)` among them.

A guideline is a model's reading, and it misses defects. It names a plain defect often: on five planted misuses of a
helper, three runs each on `gpt-4.1`, `guideline.correctness` named 12 of 15. It rarely names a defect that one certain
input or order of events shows. Measured on eight changes to this project that held nine real defects, one run each on
`gpt-4.1`, it named none of the nine. So a report with no finding is no proof that a change is correct. Keep your tests
and a person's review, most of all for code that reads text or paths, and for code that handles a failed call.

A guideline can also call code a syntax error that Python 3.14 runs. Measured on a clean change that holds
`except KeyError, ValueError:`, with no brackets, three reviews on `gpt-4.1`: each guideline called the line a syntax
error, nine of nine. Code sets this one claim aside: a major or a blocker whose title names the syntax, and whose
corrected code only puts brackets around the types, in a file Python compiles. The report names each one. It is never at
the bar, it is no hole, and the comment and the hand-off leave it out. In a project that supports an older Python, the
claim can be true. Run `ruff check` in the project's folder to find out: it reads `requires-python` and names each such
line. Every other false claim stays a finding: one about other code, one whose corrected code is missing, ends on
another line than its quote or is indented in another way, and one about a clause that a string or a comment of the file
holds too. `lint` names a real syntax error as `invalid-syntax`, so look for that before you change the line.

`guideline.requirements` is a model's reading of the work items. Measured on six labelled changes, three runs each on
`gpt-4.1`, it named each line that went against a criterion, six of six. It rated a line that did only part of what a
criterion asks a major, three of three, never a minor. On the three changes that met their work items it named nothing
in eight of nine runs. In the ninth it named, as a major, a concern no criterion holds. Its findings are majors at
most, below the default bar, so alone it never fails a review.

`guideline.intent` checks what the change does of each claim a pull request makes. Code numbers the claims, and a model
labels each: done, partly done, not seen in the change, or unclear from the code, as a claim about a test run is. A done
or partly done claim names the diff lines that do it, one quote for each file, which code holds to the diff as it holds
a finding's quote, and to a line the change added or deleted. A done claim no quote bears out is unclear, and says why:
the diff does not hold the lines, they are lines the change left alone, or there is no quote. A partly done one stays
partly done, with the same reason beside its note, since the part not done is still to do. The model is told the name of
each changed file it is not shown, a README the scan leaves out, a file the skip list names and one outside `--path` or
under `--path-exclude` among them: a claim such a file could itself do is unclear, never not seen, and a claim about
code stays not seen. Measured live on Copilot, `gpt-4.1`, three runs of two labelled pull requests, the model called no
claim done that was not. The report and the JSON list every claim. The comment and the hand-off list each claim not seen
or partly done, and the hand-off asks its agent to finish one only where the code does not do it yet, then how to check
the work. All four say where the checklist could not be made, as where no file of the change was shown to a model, how
many claims were past the cap, how many the model gave no label, which are not checked, and which text no model was
shown. The checklist never decides the verdict: it is not measured yet, and code the change left alone can do a claim
the change does not show. A review too large for one run runs no checklist in its parts: each part holds part of the
change. Where the whole review goes on, the checklist reads what the guidelines are shown, and each file cut from that
is named under "not read", a hole, exit 3. To check a pull request, give its file with the profile `full`, or the
checklist alone:

```bash
az repos pr show --id 12 > pr.json        # Azure DevOps' answer, in the clone; or GitHub's: gh pr view 12 --json title,body > pr.json
uv run adk-review <repo> --base main --check guideline.intent --pull-request pr.json --dry-run   # the claims, no call
uv run adk-review <repo> --base main --check guideline.intent --pull-request pr.json
uv run adk-review <repo> --base main --profile full --pull-request pr.json --work-items items.json
```

## Before a push

`adk-review-push`, installed beside `adk-review`, is a git pre-push hook. To install it, run these lines in the
repository to guard, in any shell git brings (Git Bash on Windows):

    hooks="$(git rev-parse --path-format=absolute --git-path hooks)"
    mkdir -p "$hooks"
    [ ! -e "$hooks/pre-push" ] || grep -q adk-review-push "$hooks/pre-push" ||
      mv "$hooks/pre-push" "$hooks/pre-push.before-adk-review"
    cat > "$hooks/pre-push" <<'HOOK'
    #!/bin/sh
    lines="$(cat)"
    printf '%s\n' "$lines" | adk-review-push "$@" || exit
    before="$(dirname "$0")/pre-push.before-adk-review"
    if [ -x "$before" ]; then printf '%s\n' "$lines" | "$before" "$@"; fi
    HOOK
    chmod +x "$hooks/pre-push"

They write the hook where git reads it: `.git/hooks`, unless `core.hooksPath` names another folder, and from a linked
worktree its main repository's. A pre-push hook already there, Git LFS's say, is kept beside it as
`pre-push.before-adk-review` and runs after the review passes, given git's lines too: replaced, Git LFS's would upload
no stored file, and a clone could not fetch one. Run again over their own hook, the lines change nothing; over one
another tool wrote since, they keep that one in place of the first. A tool that manages hooks may write that folder
anew, husky at each install, this one's hook with it: add the line `adk-review-push "$@"` to the pre-push hook it runs
instead. Git passes over a hook it cannot run, and over one in a folder it does not read, and the push goes unreviewed.
A tool that runs hooks for git must hand this one git's lines on its standard input: given none, it reads a push that
sends nothing.

A repository that uses pre-commit names the hook `adk-review` from this repository's `.pre-commit-hooks.yaml`
instead, at a pinned commit, with pre-commit's pre-push hook installed (`pre-commit install --hook-type pre-push`); it
runs the same command, and takes no `args:`, which stop every push. pre-commit installs the reviewer with the Python
pre-commit itself runs on where that is 3.14, else with the `python3.14` on `PATH`, as the hook names it,
`language_version: python3.14`: the reviewer needs 3.14. With none, the install fails, and so does the push.

For each ref a push sends, the hook asks git which commits the remote does not hold yet and reviews them as one change
with `default-rules`, against the commit they grow from on the remote's side, or with `--all` where the remote holds
none of their history. Those rules read the whole head only where the change alters the parameters of a function that
was there before, removes a name a module defined, or moves or removes a module, for `rule.callers`, which holds every
call to the function and every file that still takes the name or imports the module, wherever it modifies, moves or
removes a Python file, a test among them, for `rule.broken-uses`, and wherever it touches
one other than a test, for `rule.radius-types`, which runs pyrefly over the head and the
base, and sets a type error on a line the change kept against the base's own line for it, as the diff numbers that line;
in a file the change itself edited, where a line may have moved, an error gone from one line and found on another of the
same text is read as moved, never as new: measured, a push's review took 0.6 s more on this repository; on ADK's 815
files, 0.9 s more where `rule.callers` read the head anyway and 1.8 s where it did not; on litellm's 2,776, 2.4 s and
4.9 s; and where a push only adds Python files, which `rule.radius-types` reads for a call with arguments its function
does not take and a coroutine never awaited, 0.15 s on this repository and 2.2 s on ADK; where the rule is about to
name a missing name, pyrefly reads the head again, with every system's names, in 0.7 s on ADK and 6.4 s on litellm;
under `--all`, which has no base, it reads the
head and names nothing, 4.5 s more on ADK under `default-rules`. Otherwise, where a push adds only tests or files
other than Python, they read the changed files alone: a name a line of a new test takes from a module that does not
define it is named where a review reads the head, as one with a guideline does, and not by this hook. A merge grows from more than one: the change is reviewed against each, and passes when one review
passes, since a line the remote holds nowhere is new to every one of them; where every
review stops, the push stops only on what all of them found, since what one side brings the remote holds already, or
where one review's reasons were cut in its JSON or named none; what all of them found is listed after the report, which
is one side's. A review interrupted, Ctrl-C's 130 or a job's 143, or one
that wrote no report, stops the push at once, and an interrupted one ends the hook with its own code and one sentence.
Then the rules `push-history` names, the credential rules `secrets` and `named-secrets`, read each of those commits as
it was made, and what each says, a pushed tag's words too, those of each tag it was made of, and those of a signed tag a
merge carries in its own header: a credential one commit adds and a later one takes out stops the push, though the
change as a whole no longer holds it. A merge is read for the lines its own resolution wrote, which neither side
holds. A commit is read line by line, so the profile names line rules alone, and a commit
a push sends under two names, a branch and its tag, is reviewed and read once. Any exit but 0 stops the push and prints
why; so does a `git` the hook cannot find, or a line from git it cannot read. A push that sends nothing new, or commits
that change nothing, says nothing, and so does a push to this repository itself, `git push . a:b`, which sends nothing
off the machine. Through pre-commit by hand, `pre-commit run adk-review --hook-stage pre-push --from-ref A --to-ref B`
reviews that range and its commits, and with neither ref, the whole project at `HEAD`. Run alone at a terminal, the hook
says what it is, exit 2. `git push --no-verify` skips it, and every pre-push hook with it: where Git LFS's runs after
this one, its files go unsent, so follow such a push with `git lfs push <remote> <branch>`, or a clone cannot fetch
them.

A made-up key in a test stops the push too: no shape tells it from a real one. Build it from parts, as
`"ghp_" + "x" * 36`, and rewrite the commit that first held it whole, since the hook reads each commit.

What the hook cannot see, or stops on:

- pre-commit reads git's lines itself and hands its hook one ref: the first not deleted, passing over a new ref whose
  commits the remote already holds. A push of several refs is reviewed whole by git's own hook alone.
- In a commit before the last, only a credential stops the push, or a file no rule can read, a binary one or a Git LFS
  pointer, whose file Git LFS's own hook uploads, unless `[review] skip` names it. A file a commit moves is read whole
  there, as one it adds.
- The remote's branches are as this clone last fetched them: one deleted or rewritten there, or held by the server a
  changed URL named before, still counts as held here, so fetch before a push that follows a rewrite or a new URL, and
  let a fetch prune deleted ones (`git config fetch.prune true`). Where git says the remote holds no branch this clone
  last saw there, the push stops until `git fetch --prune` brings the clone's picture back to the remote's. With a
  `pushurl` naming a server apart from the one fetched, no fetch could, so the push does not stop, and what the fetched
  server holds counts as held on the other. Pushed to a URL rather than a remote's name, no branch of it is known here,
  and a new ref is reviewed as a whole project.
- A fork's branch grown from its upstream's newer commits sends those commits to the fork too, and a credential in them
  stops the push, though no rebase of yours can change them: sync the fork with its upstream on the server, run
  `git fetch`, and push again, as the hook's own words say.
- A file under a folder `[review] third_party` names is read in no commit: a credential there passes, and still
  passes where a merge moves the file out, since a merge's file a side brought is that side's. A file `scan`
  leaves out is read there by the credential rules alone, and a binary one is no hole.
- A file no rule can read — one binary before or after the change, as git reads a text in UTF-16, a submodule, a Git
  LFS pointer, whose content is stored elsewhere — is a hole and stops the push, unless `[review] skip` in
  `config.toml` names it. A push reads each commit it sends: save a new UTF-16 text as UTF-8 in the commit that added
  it, with `git commit --amend`, or `git rebase -i` for an older one. Where the change saves as UTF-8 one that the
  target branch holds, check it by hand, name it in `[review] skip` for that push, and remove it from there after: the
  push still reads each commit it sends for a credential, which `--no-verify` leaves out. A review reads each file as
  its commit holds it, or the index under `--staged`: a Git LFS file as its pointer, whatever is checked out. Name it
  in the skip list, as the shipped list names images and fonts ("Configuration" above): then the report names it as
  skipped, and it stops nothing. A `-diff` or `binary` mark in `.gitattributes`, which a project sets on a
  lockfile or a generated file to keep its diff off a page, hides nothing from a review: name a generated file in the
  skip list, and the rules alone read it. A submodule's `ignore = all` hides nothing either. Only the clone's own
  `.git/info/attributes`, which no branch can write, still counts. A text file past the size limits above, a lock file
  say, is read as far as its diff shows it, which is all `reviewer-instructions` reads; a Python file past them is a
  hole for `lint`, `pitfalls` and `encoding-declaration`, which read a file whole, and stops the push.
- A symbolic link is read as the file it runs, followed a part at a time as a system follows it, through links to
  folders and links to links. A path out of the repository is read as coming back in, at every depth the repository
  could lie at: through the checkout's own folder, by whatever name a clone gave it, or into a copy deployed from the
  top of the file system, at `/app` say. A name spelled in another case or Unicode form than git holds it is read as a
  file system blind to them finds it, as macOS's and Windows' are. One naming anything inside a submodule, a name such a
  system finds more than one spelling of, more than one file as where a copy lies decides, or one whose way could not be
  followed, is a hole for a rule that reads it whole and for each line rule, which reads its lines, and stops the push;
  so is one whose file was not read, past the size limits or a blob a partial clone lacks. One naming a binary file or a
  Git LFS pointer is named not read, as that file is, and stops the push, unless `[review] skip` names the link. A link
  of a kind `scan` leaves out is read by the credential rules as its own path, and stops nothing. One naming no file, a
  folder outside any submodule say, holds nothing to run, and stops nothing. Known limits: `steering-files` does not
  name a link that makes another folder an agent's own, `.claude` say, nor the files in that folder; a link to a file
  the same change adds past the size limits is a hole, though that file's own lines were read; a `.py` link is parsed
  under its own name by no tree rule and counted by no blast radius, even one to a `.py` file.
- A repository with no `.git` folder of its own, a bare one or one used through `--git-dir`, and a tag of a tree or a
  blob, stop the push: the hook reviews a working tree's commits.

## Before a commit

`adk-review-commit`, installed beside `adk-review`, is a git pre-commit hook: what a commit holds, reviewed with
`default-rules`, no model and no key, before git writes it, so a key in a file never enters even this clone's history;
one in the commit's message does, since git writes the message after the hook runs, and only the push hook reads it.
To install the commit hook, run these lines in the repository to guard, in any shell git brings (Git Bash on Windows):

    hooks="$(git rev-parse --path-format=absolute --git-path hooks)"
    mkdir -p "$hooks"
    [ ! -e "$hooks/pre-commit" ] || grep -q adk-review-commit "$hooks/pre-commit" ||
      mv "$hooks/pre-commit" "$hooks/pre-commit.before-adk-review"
    cat > "$hooks/pre-commit" <<'HOOK'
    #!/bin/sh
    before="$(dirname "$0")/pre-commit.before-adk-review"
    if [ -x "$before" ]; then "$before" "$@" || exit; fi
    adk-review-commit
    HOOK
    chmod +x "$hooks/pre-commit"

They write the hook where the pre-push hook's lines write theirs, and keep a pre-commit hook already there beside it as
`pre-commit.before-adk-review`, run first, so what it stages is reviewed too; one that fails stops the commit before the
review runs. The review reads the index git hands its hook, as `--staged` reads it, against `HEAD`, or the empty tree
before a first commit: `git commit -a` and `git commit <paths>` stage into an index of their own, and the review reads
that one. A merge committed after a conflict is reviewed against `HEAD` alone, so what the other branch brings is read
as its own, a credential a teammate pushed among it; the push hook weighs a merge against each side, and passes that
one. A commit that adds nothing to review, a message-only `--amend`, passes; any other exit but 0 stops the commit
and prints why, a file no rule can read among them. Ctrl-C or a job's SIGTERM, in the review or before it, ends the hook
as it ends the command: one sentence, and 130 or 143. `git commit --no-verify` skips it, as it skips any hook. It costs
what a push's review costs, at each commit. A repository that uses pre-commit names the hook `adk-review-commit` from
this repository's `.pre-commit-hooks.yaml`, with pre-commit's own hook installed (`pre-commit install`).

## Beside Copilot's code review

GitHub Copilot can review the same pull request. Run both, each for what it does best. This reviewer posts nothing, so
the pull request holds no comment twice unless you paste one.

| What to check | Who | Why |
|---|---|---|
| A commit and a push, before they leave your machine | This reviewer's two hooks, above | They call no model and need no key |
| Secrets, workflow scripts and lockfiles | This reviewer, with its default profile | Code decides, the same way each time. Copilot's review leaves some files out, lockfiles among them |
| A change to the files that instruct an agent | This reviewer, with `rules-only` or `full` | On GitHub, Copilot reads its instructions from the branch it reviews, so a branch can change them. In Azure Repos it reads them from the target branch alone, so a change to them counts once it is merged |
| The design, and how a change fits the whole repository | Copilot | It opens files as it reads. This reviewer's models get a capped view and no tool |

So let Copilot review the pull request, and run every rule in the pipeline, with no model call:

    adk-review . --head feature/x --base main --profile rules-only

Before you paste a comment that `--comment` wrote, leave out each point Copilot already made.

On GitHub, Copilot's review also reads the instruction files written for its coding agent. To keep a file under
`.github/instructions/` from the review, say so at its top:

    ---
    applyTo: "**/*.py"
    excludeAgent: "code-review"
    ---

GitHub changes these facts, so read its own pages for the current ones:
[what Copilot leaves out](https://docs.github.com/en/copilot/reference/review-excluded-files),
[where it reads instructions](https://docs.github.com/en/copilot/tutorials/use-custom-instructions) and
[`excludeAgent`](https://docs.github.com/en/copilot/how-tos/configure-custom-instructions/add-repository-instructions).
For Azure Repos, read Microsoft's page:
[where Copilot reads instructions there](https://learn.microsoft.com/en-us/azure/devops/repos/git/configure-copilot-code-review-instructions).

## More

- How a review runs, the layout and the design: `README.md` beside this file.
- In a pipeline: "In a pipeline" in `README.md`, a recipe tried on a simulated checkout.
- Your own checks: "Write a rule" and "Write a guideline" in `README.md`.
