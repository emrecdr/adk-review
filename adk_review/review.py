"""The command: evidence first, guidelines judge, code decides.

    uv run python -m adk_review.review [repo] [--head B] [--base main | --all | --staged] [--path DIR] [...]

Every flag, and what it does, is in `GUIDE.md` beside the package, which a test holds to this parser.

A review runs in four steps, a package each: `core/` is the domain and imports
nothing that runs a process or calls a model, `collect/` gathers the evidence,
`judge/` applies the checks — every rule in `judge/rules/`, every guideline in
`judge/guidelines/`, one file each — and `deliver/` writes the report.
`config.toml` holds the profiles and the review policy, and this file is the
driver that fixes the order of the steps. Each package may import only itself
and the packages before it; `tests/test_layering.py` keeps it that way. Around
the steps:

1. Retries on both arms (`judge/config.py`), set once on the request both clients read:
   `RETRY_ATTEMPTS` on Gemini, none on Copilot, whose SDK spaces two retries of its own.
2. A token ceiling (`--max-tokens`) that ends the spending, never the report:
   the call that would pass it is refused, the guideline is named, exit 3.
3. An outside tool for a rule that names one: ruff for `lint`, `pitfalls` and
   `simplify`, pyrefly for `types` (`judge/rules/`), run by `collect/ruff.py`
   and `collect/pyrefly.py` through `collect/tools.py` over the changed Python
   files at the head.
4. A second opinion (`--verify`): another model judges every finding, the
   rules' too, before the fold — one verifier a call of whole files,
   a second graph run like the first; refuted findings are dropped and named,
   a security rule's kept and named as disputed, unjudged ones kept and named.
   Before it, code sets aside a guideline's finding that calls valid code a
   syntax error, and names it.
5. A blast radius (`core/blast.py`): what at the head depends on each changed
   file, read from the syntax tree, told to the guidelines beside the diff and
   heading the report; the verdict never reads it.
6. Every check one file (`judge/catalog.py`): a rule in `judge/rules/` —
   over each added line, each changed file, or the head — and a guideline in
   `judge/guidelines/`, each named after its file, and named profiles of which
   checks run, chosen with `--profile`; `--list-checks` shows them all. Every
   definition is read from the reviewer's own folders; nothing is read from
   the repository under review.
7. What a review covers: the change against a base; `--path` keeps it to a
   folder of the change, the rest counted and named; `--all` reviews every
   file at the head; `--staged`, the index against `HEAD`. With neither a base
   nor `--all`, a person at a terminal is asked which; a pipeline gets the
   change against `main`, or `master`, or the branch `origin/HEAD` names. The
   repository is never assumed: named first on the command line, or asked for
   at a terminal; a pipeline that names none is a usage error.
8. The rules as a node (`judge/checks.py`): every rule runs in one
   `FunctionNode` before the guidelines, in this graph and in chat's, its
   answer left in state as each guideline's is; a profile with no guideline
   runs them straight from here, as `--try` does, the engine never imported.
9. Reports beside the text one, under its safety rules: JSON for a pipeline
   (`--json FILE`) and a hand-off for a coding agent (`--handoff [FILE]`), both
   written whenever a review is decided, so never on exit 2.

The order is the architecture: deterministic evidence and rules first, model
judgement second, deterministic decision last; a model never decides
whether the build passes. `main` reads as that order, and so does the graph.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import gc
import hashlib
import json
import logging
import os
import platform
import re
import signal
import sys
import tempfile
import threading
import time
import warnings
from collections.abc import Callable, Generator, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import NoReturn, TextIO

#: Why the reviewer could not load, if it could not: a broken install is one sentence and exit 3 like every other
#: failure, never Python's own exit 1, which reads as a blocker. Measured before: a package that would not import
#: ended the command in a traceback and exit 1 before `main` ran. The engine — ADK, and the judge's agents, graph,
#: plugins and verifier — is imported where a review starts, never here: the modes that read the checks alone,
#: `--list-checks`, `--explain` and `--try`, and a usage error, never wait for it.
UNLOADED: str | None = None
try:
    from dotenv import load_dotenv

    from .collect.diff import hunk_lines
    from .collect.git import (
        MAX_FILE_BYTES,
        GitError,
        checked_out,
        collect_evidence,
        default_base,
        is_repository,
        stop_programs,
    )
    from .collect.release import commit, installed, version
    from .core.blast import is_test
    from .core.evidence import Entry, Evidence, unreleased
    from .core.findings import RANK, Severity
    from .core.guidelines import Guideline
    from .core.health import Health, measured
    from .core.intent import NOTHING_SHOWN, claims_of, claims_text
    from .core.paths import matches
    from .core.profiles import DEFAULT, expanded
    from .core.rules import is_python_text
    from .core.text import kinds_of, short_ref, without_bom
    from .core.verdict import (
        EXIT_CLEAN,
        EXIT_DEGRADED,
        EXIT_FINDINGS,
        EXIT_INTERRUPTED,
        EXIT_TERMINATED,
        EXIT_USAGE,
        NOT_SHOWN,
        Outcome,
        decide,
        fold,
        from_rules,
        not_read,
        set_misread_aside,
    )
    from .deliver.junit import render_junit
    from .deliver.pull_request import NO_PULL_REQUEST, PullRequestText, read_pull_request
    from .deliver.report import (
        Earlier,
        Previous,
        as_data,
        carried_over,
        read_previous,
        released,
        render,
        render_checks,
        render_comment,
        render_dry_run,
        render_explained,
        render_handoff,
        render_models,
        render_tried,
        reviewed_scope,
        safe_line,
        still_standing,
        told_in_parts,
        work_items_text,
    )
    from .deliver.threads import read_threads
    from .deliver.work_items import NO_WORK_ITEMS, criteria, read_work_items
    from .judge.catalog import (
        CONFIG,
        REVIEW,
        Catalog,
        Selection,
        catalog,
        explained,
        load_config,
        select,
        table,
    )
    from .judge.checks import run_rules, unspent
    from .judge.rule_helpers.testing import as_change
    from .judge.settings import DEFAULTS, FLAGS, choice_of, choose, retired
except Exception as exc:  # noqa: BLE001 -- a broken install's own words, whatever it raised
    UNLOADED = f"{type(exc).__name__}: {exc}"

ROOT = Path(__file__).resolve().parents[1]


def setting(key: str) -> Callable[[str], int]:
    """The type of the flag that overrides the `[review]` setting `key`: a whole number held to the config's own test
    and named by its sentence, so a flag takes no value the config would refuse. Measured before: `--max-tokens -5`
    was taken, printed as a ceiling, and would have refused every call."""
    fits, what = REVIEW[key]

    def parsed(value: str) -> int:
        try:
            number: int | None = int(value)
        except ValueError:
            number = None
        if number is None or not fits(number):
            raise argparse.ArgumentTypeError(f"{value!r} is not {what}")
        return number

    return parsed


#: A comment's file where `--comment` names none, in the folder the command runs in: the flag's name, the repository's
#: folder, the base and the head, each made safe for a file's name and lower case, the second it was written, and the
#: commit reviewed as the comment's first line names it, last so one branch's files list by time. Asked by the owner,
#: one format for both files.
COMMENT_NAME = "comment-{repo}__{base}__{head}__{at}__{commit}.md"
#: A hand-off's file where `--handoff` names none, named as the comment's is. Asked by the owner.
HANDOFF_NAME = "handoff-{repo}__{base}__{head}__{at}__{commit}.md"
#: How much of each name the comment's and the hand-off's file keep, as the owner chose: read by review at 20, the
#: company's repositories, which share their first 19 characters, kept one letter each apart.
COMMENT_NAME_CHARS = 40
#: The time in each name a run makes itself, date and time apart: by the second, since read by review, two runs five
#: seconds apart, named by the minute, left one comment, the second over the first.
NAME_TIME = "%Y%m%d-%H%M%S"
#: Where a review's results go, which no result depends on: left out of what keys a kept review.
OUTPUTS = {"json", "junit", "handoff", "comment", "cache", "record", "trace", "debug_log", "progress", "quiet"}
#: How often a person at a terminal is told the review still works, in seconds. A model's call can take a minute, and
#: silence reads as a hang.
HEARTBEAT_SECONDS = 10
#: The engine's own outputs, by dest: a review with no guideline still runs the engine where one is asked for.
ENGINE = ("trace", "debug_log", "record")
#: The modes besides a review, by their flags' dests: each stops before a review would start.
MODES = {
    "dry_run": "--dry-run",
    "list_checks": "--list-checks",
    "list_models": "--list-models",
    "try_paths": "--try",
    "explain": "--explain",
}
#: What only a review reads, by dest: what it writes, keeps, records and compares against.
REVIEW_ONLY = {
    "json": "--json",
    "junit": "--junit",
    "handoff": "--handoff",
    "comment": "--comment",
    "cache": "--cache",
    "previous": "--previous",
    "threads": "--threads",
    "work_items": "--work-items",
    "pull_request": "--pull-request",
    "record": "--record",
    "trace": "--trace",
    "debug_log": "--debug-log",
}
#: What a review's hand-off reads, by dest, its flag and what reads it, the work items a guideline too: each refused
#: where nothing would.
HANDED_OFF = {
    "threads": ("--threads", "is quoted in the hand-off alone"),
    "work_items": (
        "--work-items",
        "is read by the hand-off, guideline.requirements and guideline.intent, which this run leaves off",
    ),
}
#: What names the change a review reads, by dest: a dry run plans with each, and `--try` reads the files it is given.
OF_A_CHANGE = {
    "path": "--path",
    "path_exclude": "--path-exclude",
    "base": "--base",
    "head": "--head",
    "all": "--all",
    "staged": "--staged",
}


def _try(paths: Sequence[str], chosen: Selection, fail_on: str, third_party: Sequence[str] = ()) -> int:
    """`--try PATH…`: the chosen rules over files on disk, each read as wholly added, the head these files alone, as
    a rule's own tests read it: one command where seeing a rule fire took four, and two more an edit. Exit 1 at the
    bar, 3 for a rule that could not look, decided as a review's is."""
    files, skipped = _on_disk(paths, third_party)
    for path, why in skipped:
        _say(f"--try leaves out {path}: {why}")
    if not files:
        _say("--try found no text file to read. Name a Python file, or a folder that holds one")
        return EXIT_USAGE
    entries, tree = as_change(files)
    answers = run_rules({"files": entries, "tree": tree}, chosen.rules)
    print(render_tried(paths, answers, [g.check_id for g in chosen.guidelines]))
    found, holes = from_rules(answers)
    return decide(Outcome(kept=[item for item in found if not item.old], errors=holes), fail_on)[1]


def _on_disk(paths: Sequence[str], third_party: Sequence[str] = ()) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """Each file under `paths` and its text: a file by its path as given, and one folder's files by their paths inside
    it, as a project's own head names them, `/`-separated, and never a `.git`. Given more than one path, a folder's
    files go by their paths as given too, the folder's name first: read by review, each folder's files were named
    from inside it, and of two that held an `app.py`, or two packages' `__init__.py`, one took the other's place with
    no word. A file that is not UTF-8 text, or past the size a review reads, is left out and named, and so is a folder
    `third_party` names."""
    found: dict[str, str] = {}
    skipped: list[tuple[str, str]] = []
    for given in paths:
        root = Path(given).expanduser()
        if not root.exists():
            skipped.append((given, "no such file or folder"))
            continue
        files = [root] if root.is_file() else _under_folder(root, third_party, skipped)
        for file in files:
            name = file.as_posix() if file == root or len(paths) > 1 else file.relative_to(root).as_posix()
            if file.stat().st_size > MAX_FILE_BYTES:
                skipped.append((name, f"over {MAX_FILE_BYTES:,} bytes"))
                continue
            try:
                found[name] = without_bom(file.read_text(encoding="utf-8"))
            except UnicodeDecodeError:
                skipped.append((name, "not UTF-8 text"))
            except OSError as exc:  # read by an audit: a file it may not read was called not UTF-8
                skipped.append((name, f"not read: {exc.strerror or exc}"))
    return found, skipped


def _traced(path: str) -> None:
    """ADK's spans recorded to a local SQLite file, through ADK's own exporter: a provider of the run's own, never
    `maybe_set_otel_providers`, which also exports to any `OTEL_EXPORTER_OTLP_*` endpoint the environment names, and
    the spans would leave the machine. Each span is written as it ends, so a run stopped midway keeps what it did."""
    from google.adk.telemetry.sqlite_span_exporter import SqliteSpanExporter
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SqliteSpanExporter(db_path=os.path.abspath(path))))
    trace.set_tracer_provider(provider)


class _Parser(argparse.ArgumentParser):
    """argparse's, its every error ending with where to look next: asked by the owner, a usage error names the next
    step, and argparse's own name none, a flag misspelt among them."""

    def error(self, message: str) -> NoReturn:
        super().error(f"{message}\n{self.prog}: --help lists every flag, with the everyday tasks")


def build_parser(review: dict, models: dict | None = None) -> argparse.ArgumentParser:
    """The command's flags, each setting's default taken from `config.toml`'s `[review]`: a flag wins for one run. A
    model flag's default is None, a flag not given: `[models]` names the model then, which its help names."""
    configured = models or {}

    def config(key: str, blank: str) -> str:  # the setting a model flag overrides, as its help names it
        return f"(config.toml: {configured.get(key) or blank})"

    parser = _Parser(
        prog="adk-review",
        description="Review a branch: rules in Python, guidelines judge, code decides.",
        # Kept as written: argparse would reflow the commands across lines. Asked by the owner: the everyday tasks,
        # each the command that does it, so a person learns the tool from the tool.
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "everyday:    adk-review <repo> --head <branch> --base develop             a branch, against develop\n"
            "             adk-review <repo> --head <branch> --base develop --comment   and a comment for its author\n"
            "             adk-review <repo> --base main --profile default-rules        rules only: no model, no key\n"
            "             adk-review <repo> --base main --dry-run                      what it would read and run\n"
            "             adk-review <repo> --all --profile rules-only                 the whole project, rules only\n"
            "exit codes:  0 approved, 1 a finding at --fail-on, 2 a usage error before any model call,\n"
            "             3 a hole: a check that failed or could not look\n"
            "every flag, check and limit: GUIDE.md beside the package"
        ),
    )
    parser.add_argument(
        "repo",
        nargs="?",
        help="the repository to review. A terminal asks for it when it is missing. A pipeline must give it",
    )
    parser.add_argument("--head", help="the branch under review (default: the one checked out)")
    what = parser.add_mutually_exclusive_group()
    what.add_argument(
        "--base",
        help="the branch the change merges into. Without it or --all, a terminal asks. A pipeline uses main, then "
        "master, then the branch origin/HEAD names",
    )
    what.add_argument("--all", action="store_true", help="review every file at the head, not what it changes")
    what.add_argument(
        "--staged",
        action="store_true",
        help="review the staged index against HEAD, as the next commit would hold it. The review writes nothing and "
        "skips what is not staged",
    )
    parser.add_argument(
        "--path",
        action="append",
        default=[],
        metavar="DIR",
        help="review only this folder of the repository. Repeat it for more folders",
    )
    parser.add_argument(
        "--path-exclude",
        action="append",
        default=[],
        metavar="DIR",
        help="leave this folder or file of the repository out of the review. Repeat it for more than one",
    )
    parser.add_argument(
        "--fail-on",
        choices=list(RANK),
        default=review["fail_on"],
        help=f"exit 1 at or above this severity (config.toml: {review['fail_on']}). Findings below it stay in the "
        "report",
    )
    parser.add_argument(
        "--max-tokens",
        type=setting("max_tokens"),
        default=review["max_tokens"],
        help=f"stop spending past this many tokens (config.toml: {review['max_tokens']}). 0 means no ceiling. The "
        "report keeps what the review found by then, and names refused guidelines",
    )
    parser.add_argument(
        "--diff-cap",
        type=setting("diff_cap"),
        default=review["diff_cap"],
        metavar="N",
        help=f"the characters of one file's diff a guideline reads (config.toml: {review['diff_cap']:,}). The report "
        "names a file cut there under not read, and the review ends in exit 3",
    )
    parser.add_argument(
        "--skip",
        action="append",
        default=list(review["skip"]),
        metavar="GLOB",
        help="a glob of changed files the guidelines leave to the rules, as the config's skip list does. The report "
        "names each one, never as a hole. Repeat it for more globs",
    )
    parser.add_argument(
        "--scan",
        action="append",
        default=list(review["scan"]) or ["*"],  # every file, as an empty list reads: a glob added reads no fewer
        metavar="GLOB",
        help="a glob of changed files a review reads, beside the config's scan list. The default reads Python, "
        "notebooks and configs, and every file with no suffix. The review ignores any other file and only lists it. "
        "The credential rules still read the project's own, but no binary file. Repeat it for more globs",
    )
    parser.add_argument(
        "--third-party",
        action="append",
        default=list(review["third_party"]),
        metavar="GLOB",
        help="a glob of folders that hold other projects' code, beside the config's third_party list. The review "
        "never reads a file under one and only lists it. Repeat it for more globs",
    )
    parser.add_argument(
        "--verify",
        action=argparse.BooleanOptionalAction,
        default=review["verify"],
        help="ask a second model whether each finding holds and for its short fix, several files a call. It drops "
        "and names a refuted finding whose line it was shown, but keeps a security rule's "
        f"(config.toml: {'on' if review['verify'] else 'off'})",
    )
    parser.add_argument(
        FLAGS["provider"],
        choices=sorted(DEFAULTS),
        help=f"the arm the guidelines call, for one run {config('provider', 'copilot')}",
    )
    parser.add_argument(
        FLAGS["model"],
        metavar="NAME",
        help="every role's model, for one run " + config("model", "the arm's default") + ". --list-models names the "
        "models the arm serves you",
    )
    parser.add_argument(
        FLAGS["verifier"],
        metavar="NAME",
        help=f"the model that checks each finding and writes its fix, for one run {config('verifier', 'the model')}",
    )
    parser.add_argument(
        FLAGS["fallback"],
        metavar="NAME",
        help="a second model for one run, asked on a 429, a 5xx or, on Copilot, a timeout "
        f"{config('fallback', 'none')}",
    )
    parser.add_argument(
        "--guideline-model",
        action="append",
        default=[],
        type=_guideline_model,
        metavar="ID=MODEL",
        help="one guideline's own model, for one run, as security=gpt-4.1. Repeat it for more guidelines. "
        "config.toml's [models.guidelines] names one for every run",
    )
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "--profile",
        default=DEFAULT,
        help=f"the checks to run, as config.toml's [profiles] names them. Without it, the {DEFAULT} profile runs",
    )
    which.add_argument(
        "--check",
        action="append",
        default=[],
        metavar="ID",
        help="run only this check, this once: rule.<name>, guideline.<name>, or the group rules or guidelines. Repeat "
        "it for more checks. A check's author tries a check this way, with no profile edited",
    )
    parser.add_argument(
        "--json",
        metavar="FILE",
        help="also write the review to FILE as JSON, for a pipeline. It holds the verdict, its exit code and every "
        "finding with its place. The review writes it whenever it decides, so never on exit 2",
    )
    parser.add_argument(
        "--junit",
        metavar="FILE",
        help="also write the review to FILE as JUnit XML, for a pipeline's test tab. Each finding is a failed test, "
        "and each check a suite. The exit code still decides the build",
    )
    parser.add_argument(
        "--handoff",
        nargs="?",
        const=HANDOFF_NAME,
        metavar="FILE",
        help="also write each kept finding to FILE as a short instruction for a coding agent. With no FILE, it is "
        "handoff-repo__base__head__time__commit.md in the current folder, in lower case. Each names the place, the "
        "quoted lines, the change, and what must still hold. The review applies nothing",
    )
    parser.add_argument(
        "--comment",
        nargs="?",
        const=COMMENT_NAME,
        metavar="FILE",
        help="also write the review to FILE as a comment for the branch's author, to paste by hand. With no FILE, it "
        "is comment-repo__base__head__time__commit.md in the current folder, in lower case. It says what to fix, what "
        "to improve and what went unchecked. The review posts nothing",
    )
    parser.add_argument(
        "--cache",
        metavar="DIR",
        help="keep each decided review in DIR. Its key holds the reviewer's code and config, the commits, the checks, "
        "every setting and each model. The same inputs get the kept review, with no model call. The cache never keeps "
        "a review with a hole, or with a finding no verifier could judge",
    )
    parser.add_argument(
        "--previous",
        metavar="FILE",
        help="a previous review's --json report. The review marks each finding new or seen before, by its "
        "fingerprint. It lists what it no longer finds. A review with a hole resolves nothing",
    )
    parser.add_argument(
        "--threads",
        metavar="FILE",
        help="quote a pull request's open comments from FILE in the hand-off, as the front end writes it. The review "
        "makes no call for them",
    )
    parser.add_argument(
        "--work-items",
        metavar="FILE",
        help="read the work items a pull request links from FILE, Azure DevOps' answer. The hand-off quotes them, "
        "and guideline.requirements judges the change against them. guideline.intent checks each acceptance "
        "criterion. The review makes no call for them",
    )
    parser.add_argument(
        "--pull-request",
        metavar="FILE",
        help="read a pull request's title and description from FILE, Azure DevOps' answer. guideline.intent checks "
        "what the change does of each claim they make. The review makes no call for it",
    )
    parser.add_argument(
        "--debug-log",
        metavar="FILE",
        help="write every model request and answer to FILE, secrets redacted, without the session's state. Use it to "
        "see what a guideline was asked and what it said",
    )
    parser.add_argument(
        "--trace",
        metavar="FILE",
        help="record ADK's OpenTelemetry spans, with their timings and token counts, to FILE, a local SQLite "
        "database. The trace stays on this machine",
    )
    parser.add_argument(
        "--record",
        metavar="DIR",
        help="keep each model answer in DIR, under a hash of the request as the model read it, secrets redacted. A "
        "fake model replays them offline to measure a change to an instruction",
    )
    told = parser.add_mutually_exclusive_group()
    told.add_argument(
        "--progress",
        action="store_true",
        help="tell each phase on stderr, and every few seconds what the review still waits on. After it reads the "
        "change, it names the repository, both sides and the files by kind. For a branch, it also names the commits "
        "since the merge base. It counts the Python lines added and deleted, source and tests apart. On at a terminal",
    )
    told.add_argument(
        "--quiet",
        action="store_true",
        help="print nothing when the review passes. Print the report and any error when it does not. For a pipeline",
    )
    # A review, or one of four modes besides it, each stopping before a review would start: one at a time.
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="resolve what a review would cover: the revisions, the files, the profile, the model and its readiness. "
        "It prints that and stops. No rule, guideline or model call runs",
    )
    mode.add_argument(
        "--list-checks",
        action="store_true",
        help="print every rule and guideline with its kind, severity and profiles. It then stops, with no repository, "
        "model or key",
    )
    mode.add_argument(
        "--list-models",
        action="store_true",
        help="print the chat models the arm serves your login, and whether a review can run on each. It then stops, "
        "with no repository or model call",
    )
    mode.add_argument(
        "--try",
        dest="try_paths",
        nargs="+",
        metavar="PATH",
        help="run the profile's rules, or --check's, over these files or folders on disk, each read as wholly added. "
        "A rule's author sees a rule fire this way, with no repository, commit or model",
    )
    mode.add_argument(
        "--explain",
        metavar="ID",
        help="print one check whole: what it reads, its severity, the profiles that run it, its file and its own "
        "examples. It then stops",
    )
    parser.add_argument(
        "--version", action=_ShowVersion, help="print the version, and the commit a checkout runs from. It then stops"
    )
    return parser


class _ShowVersion(argparse.Action):
    """`--version`: the version, and the commit a checkout runs from, asked of git only where the flag is given. Made
    with the parser, argparse's own action would ask git on every start, `--list-checks` and the pre-push hook's too."""

    def __init__(self, option_strings: Sequence[str], dest: str = argparse.SUPPRESS, help: str | None = None) -> None:
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS, help=help)

    def __call__(self, parser: argparse.ArgumentParser, *_given: object) -> NoReturn:
        print(f"{parser.prog} {released((version(), commit()))}")
        parser.exit()


def _under_folder(root: Path, third_party: Sequence[str], skipped: list[tuple[str, str]]) -> list[Path]:
    """The files under `root`, by path, as a head holds them: no `.git`, no cache, Python's own or one a tool marks
    with `CACHEDIR.TAG` as ruff, pytest and uv do, and no folder `third_party` names, which is never entered and is
    added to `skipped` once. Measured by review: `--try .` at a
    project's root read the 16,262 files of its `.venv`, 130 seconds and 3.7 GB, where the walk that leaves such a
    folder out took 2.4 seconds."""
    files: list[Path] = []
    for folder, names, held in os.walk(root):
        inside = Path(folder).relative_to(root)
        entered = []
        for name in sorted(names):
            path = (inside / name).as_posix()
            if matches(f"{path}/_", *third_party):  # as a file inside it would be read
                skipped.append((path, "other projects' code"))
            elif name not in (".git", "__pycache__") and not (Path(folder) / name / "CACHEDIR.TAG").is_file():
                entered.append(name)
        names[:] = entered
        files += [file for name in held if name != ".git" and (file := Path(folder) / name).is_file()]
    return sorted(files)


def scope_of(folders: Sequence[str], flag: str = "--path") -> tuple[str, ...]:
    """Each --path as git spells a folder, once: `/` between names, no `./`, no trailing `/`; `.` is the whole
    repository. One that starts at a root or a drive, or climbs out with `..`, is refused: git names nothing there."""
    scope = []
    for folder in folders:
        path = PurePosixPath(folder.replace("\\", "/"))
        if PureWindowsPath(folder).anchor:  # a root or a drive, `/` or `\` alike: read by an audit, one inside the
            # repository was told it lay outside, and named no next step
            raise ValueError(
                f"{flag} {folder!r} starts at a root or a drive. Name the folder from the repository's top, as src/app"
            )
        if ".." in path.parts:
            raise ValueError(f"{flag} {folder!r} must name a folder inside the repository")
        if path.parts:
            scope.append(path.as_posix())
    return tuple(dict.fromkeys(scope))  # a folder named twice is one: read by review, the report said it twice


def exclude_of(folders: Sequence[str]) -> tuple[str, ...]:
    """Each --path-exclude as `scope_of` spells a folder, a file too; the whole repository refused, which would leave
    nothing to review, where `scope_of` reads `.` as every file."""
    for folder in folders:
        if not PurePosixPath(folder.replace("\\", "/")).parts:
            raise ValueError(f"--path-exclude {folder!r} names the whole repository. Name a folder or a file in it")
    return scope_of(folders, "--path-exclude")


def target(repo: str, base: str | None, head: str | None, whole: bool) -> tuple[str | None, str]:
    """What to review, `(base, head)`, a base of None meaning every file at the head. With no --head, the branch
    checked out. With neither --base nor --all, a person at a terminal is asked; anything else, CI or a script, which
    nothing can ask, gets what the command always did: the change against `main`, or `master` where there is none,
    or else the branch `origin/HEAD` names.
    `_a_terminal` says when a question can be asked."""
    if not is_repository(repo):
        return base, head or "HEAD"  # the collector names what is missing
    head = head or checked_out(repo)
    if head is None:
        raise ValueError(f"no branch is checked out in {repo}: name the one to review with --head")
    if base is not None or whole:
        return base, head
    default = default_base(repo)
    if _a_terminal():
        return _ask(head, default), head
    if default is None:
        why = "no main or master branch, and no origin/HEAD naming one"
        raise ValueError(f"{repo} has {why}. Name the base with --base, or review it all with --all")
    return default, head


def repository(given: str | None) -> str:
    """The repository to review: the one named, else the one a person at a terminal names when asked, on stderr, as
    the base is asked for. Never assumed: at the user's request, a tool that judges code reviews what it is told to,
    and no repository is a default here, a demo's included. A pipeline, which nothing can ask, names it or is
    refused."""
    if given is not None:
        return os.path.abspath(os.path.expanduser(given))  # the report names it whole: `.` once printed as `.`
    answer = _answer("review: which repository should be reviewed? Its path: ") if _a_terminal() else ""
    if not (path := answer.strip().strip("\"'")):  # a path pasted with its quotes is the path
        raise ValueError("no repository named: give its path as the first argument")
    return os.path.abspath(os.path.expanduser(path))


def _a_terminal() -> bool:
    """Whether a question can be asked: stdin and stderr are both the terminal, the answer's end and the question's.
    Measured with stderr sent to a file: the question went there, and the command waited on a terminal that showed
    nothing."""
    return _terminal(sys.stdin) and _terminal(sys.stderr)


def _answer(prompt: str) -> str:
    """The line a person types after `prompt`, the prompt on stderr so a report sent to a file is still only the
    report; "" at the end of the input, or on Ctrl-C."""
    print(prompt, end="", file=sys.stderr, flush=True)
    try:
        return sys.stdin.readline()
    except Terminated:  # a job's stop is no answer
        raise
    except KeyboardInterrupt:
        return ""


def _ask(head: str, default: str | None) -> str | None:
    """The base to compare with, or None for the whole project, asked as `repository` asks for the repository. Asked
    again until answered; no answer is a usage error."""
    choices: dict[str, str | None] = {"1": default} if default else {}
    choices["2"] = None
    print(f"review: no --base given. What should be reviewed at {head!r}?", file=sys.stderr)
    if default:
        print(f"  1  what it changes against {default!r} (--base {default})", file=sys.stderr)
    print("  2  every file, the whole project (--all)", file=sys.stderr)
    while True:
        answer = _answer(f"choose {' or '.join(choices)}: ")
        if not answer:  # the end of the input, or Ctrl-C: no choice was made
            raise ValueError("no choice was made: name --base or --all")
        if (choice := answer.strip()) in choices:
            return choices[choice]


class Terminated(KeyboardInterrupt):  # named for what happened to the run, as KeyboardInterrupt is
    """A job stopped the run with SIGTERM: raised in the run's place, so what it holds is let go as on Ctrl-C. No
    `Exception`, since a model call's own code catches every one to name a failed guideline and go on. Measured before:
    raised there, the stop read as that guideline's failure, and the review called the other models and ended in
    exit 3. A `KeyboardInterrupt`, since the event loop lets that out of a callback, and logs most others and goes on:
    caught before it wherever both are."""


#: How long the event loop may take to raise a stop before it is raised where the run stands: under the two seconds the
#: front end's Stop waits for a review to end.
STOP_WITHIN_S = 1.0


def _terminated(_signal: int, _frame: object) -> None:
    """SIGTERM's handler. While an event loop runs, the loop raises the stop, between two of its callbacks. Measured:
    raised where the signal landed, 2 stops of 40 were lost as the first model call began, and the review ran on, since
    Python drops what is raised inside a weakref's callback, and ADK what is raised inside its tracing. Read by review:
    a call that blocks the loop, as LiteLLM's refresh of Copilot's key does, held the stop back, so an alarm raises it
    there."""
    stop_programs()
    # No engine loaded, one half loaded, or no loop running: raised here.
    with contextlib.suppress(KeyError, AttributeError, RuntimeError):
        sys.modules["asyncio"].get_running_loop().call_soon_threadsafe(_stop)
        # Windows has no alarm, and ends a process with no signal its code can catch. One set already stands: read by
        # review, a job that signalled again and again put it off each time.
        if sys.platform != "win32" and not signal.getitimer(signal.ITIMER_REAL)[0]:
            signal.signal(signal.SIGALRM, _overdue)
            signal.setitimer(signal.ITIMER_REAL, STOP_WITHIN_S)
        return
    raise Terminated


def _overdue(_signal: int, _frame: object) -> None:
    """The alarm's handler: the stop raised where the run stands. `_stop` stays in the loop's queue on purpose: it
    raises the stop again where Python drops this one, as inside a weakref's callback. Where this one stands, the loop
    meets the second as it closes, and asyncio prints the tasks it left on stderr. The exit code is the same."""
    raise Terminated


def _stop() -> NoReturn:
    if sys.platform != "win32":
        signal.setitimer(signal.ITIMER_REAL, 0)  # raised in time: no alarm
    raise Terminated


#: Each flag naming a file the run writes, and its name in `args`: the reports, and the engine's own log and trace.
_OUTPUTS = (
    ("--json", "json"),
    ("--junit", "junit"),
    ("--handoff", "handoff"),
    ("--comment", "comment"),
    ("--debug-log", "debug_log"),
    ("--trace", "trace"),
)


def _outputs_ready(args: argparse.Namespace) -> None:
    """Every file and folder the run writes made ready before any model call, two flags naming one file refused, and
    `~` read as the home folder in the engine's paths, which ADK and sqlite take as written. Measured by review:
    `--record` where no file could be made had each guideline answered and then failed, exit 3; `--debug-log` in a
    missing folder lost the log with no word; and `--json F --comment F` said it wrote both. `--previous F --json F` is
    read and then cleared as any earlier report is: kept once so that exit 2 lost no baseline, it had a pipeline, which
    reads whatever JSON it finds, annotate the last run's findings as this one's."""
    named: dict[str, str] = {}
    for flag, key in _OUTPUTS:
        given = getattr(args, key)
        if not given:
            continue
        if given in (COMMENT_NAME, HANDOFF_NAME):  # a name to come, made once branches are known, where it runs
            _writable(flag, Path.cwd())
            continue
        path = Path(given).expanduser()
        if (same := os.path.normcase(path.resolve())) in named:
            raise ValueError(f"{named[same]} and {flag} name one file. Name another file for one of them")
        named[same] = flag
        _cleared(flag, given)
        if key in ("debug_log", "trace"):
            setattr(args, key, str(path))
    if args.record:
        folder = Path(args.record).expanduser()
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)  # the operator's alone: answers quote the code
        except OSError as exc:
            raise ValueError(
                f"--record {args.record}: no folder can be made there: {exc.strerror or exc}. Name another folder"
            ) from None
        _writable("--record", folder)
        args.record = str(folder)


def _writable(flag: str, folder: Path) -> None:
    """A file made in `folder` and removed at once: the one test each system answers alike, since Windows reads a
    folder's own mode as no bar to a file in it."""
    try:
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError as exc:
        raise ValueError(
            f"{flag} {folder}: no file can be written there: {exc.strerror or exc}. Name another folder"
        ) from None


def _cleared(flag: str, given: str) -> None:
    """`--json FILE`, `--handoff [FILE]`, `--comment [FILE]`, `--debug-log FILE` or `--trace FILE` made ready before
    the review: a missing folder, one no file can be written in, or a folder in its place refused, and an earlier
    file of that name removed, a link itself and never what it points to, so a run that ends in exit 2 leaves no
    report a pipeline could take for its own. Measured before: an earlier file outlived exit 2, and a link was written
    through."""
    path = Path(given).expanduser()
    if not (folder := path.resolve().parent).is_dir():
        raise ValueError(f"{flag} {given}: there is no such folder to write it in. Name a file in a folder that exists")
    if path.is_dir():
        raise ValueError(f"{flag} {path}: that is a folder. Name a file in it")
    _writable(flag, folder)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise ValueError(
            f"{flag} {path}: the earlier file could not be removed: {exc.strerror or exc}. Name another file"
        ) from None


def _written(path: Path, text: str) -> None:
    """`text` written beside `path` and moved over it: a reader never sees half a report, and the file is the
    operator's alone, as a temporary file is made. A character UTF-8 cannot hold, a lone surrogate standing for a byte
    of a `--head` that was no UTF-8, is written as its escape, which JSON reads back as it was: measured by review,
    the report printed, then the write raised, exit 3, the temporary file left behind, as any failed write left it."""
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        errors="backslashreplace",
        newline="\n",
        dir=path.parent,
        prefix=f".{path.name}.",
        delete=False,
    ) as handle:
        try:
            handle.write(text)
            handle.close()  # closed before it moves: Windows moves no open file
            os.replace(handle.name, path)
        except BaseException:
            handle.close()
            Path(handle.name).unlink(missing_ok=True)
            raise


def _terminal(stream: TextIO | None) -> bool:
    """Whether `stream` is a terminal. A closed one is none: Python holds it as None, as under `2>&-`."""
    return stream is not None and stream.isatty()


def _say(sentence: str) -> None:
    """A sentence on stderr, made safe as the report's prose is: git's or an exception's words can be the branch's. One
    write a line, so the heartbeat's thread never splits another line."""
    print(f"review: {safe_line(sentence)}\n", end="", file=sys.stderr)


def _review(argv: list[str] | None = None) -> int:
    try:
        load_dotenv(ROOT / ".env")
    except UnicodeDecodeError:
        _say("the central .env is not UTF-8. Save it as UTF-8: Windows PowerShell 5.1's `>` writes UTF-16")
        return EXIT_USAGE
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # a Windows console is not UTF-8 by default
    try:  # before anything runs: the config, the rules and the profiles read whole, or a sentence and exit 2
        # The config first, since every flag's default is one of its settings.
        config = load_config(CONFIG)
        parser = build_parser(config["review"], config["models"])
        args = parser.parse_args(argv)
        args.added = _added(parser, args)
        # A cap given, which the plan of runs is made at: read by review, a run copied without it went past the block.
        args.capped = (f"--diff-cap={args.diff_cap}",) if args.diff_cap != parser.get_default("diff_cap") else ()
        from .judge.settings import registries  # read with the catalog, where a wrong one is a usage error

        found = catalog(registries())
        # The arm and the models, as `[models]` names them and a flag overrides one for one run, each guideline's own
        # held to the guidelines there are; and each variable that named one before, said with where it goes now.
        given = {key: getattr(args, flag[2:].replace("-", "_")) for key, flag in FLAGS.items()}
        ids = [guideline.id for guideline in found.guidelines]
        choose(choice_of(config["models"], given, args.guideline_model, ids))
        for line in retired():
            _say(line)
        # One run's `--check` list is held to what a profile is, and named in the report as the flag.
        selected = select(found, config["profiles"], args.profile, args.check)
        # The flags held to the mode and the hand-off before any file they name is read: read by review, and
        # reproduced, a file that could not be read was named in place of the flag to drop or to give.
        _mode_alone(args)
        # Read by review: with no hand-off to quote them in, each flag did nothing. A guideline the run names may read
        # work items, even a file of none, which it then says left the guideline off. A dry run writes no hand-off.
        read = {"work_items"} if selected.reads_work_items() else set()
        unread = [named for dest, named in HANDED_OFF.items() if getattr(args, dest) and dest not in read]
        if unread and not args.handoff and not args.dry_run:
            flag, why = unread[0]
            raise ValueError(f"{flag} {why}. Give --handoff too, or drop {flag}")
        # As the hand-off quotes them, so the cache key reads them too, through `vars(args)`, with the file's name.
        args.threads_read = read_threads(args.threads) if args.threads else ()
        args.work_items_read = read_work_items(args.work_items) if args.work_items else NO_WORK_ITEMS
        args.pull_request_read = _pull_request_read(args, found, config["profiles"], selected)
        chosen = _given_claims(_given_work_items(selected, args), args)
        args.rules_alone = _rules_alone(found, config["profiles"], chosen)
        # A part of a change too large for one run holds a part of it: a claim another part does reads as not seen.
        args.guidelines_alone = tuple(("--check", check) for check in chosen.finders())
        scope = scope_of(args.path)
        args.path_exclude = exclude_of(args.path_exclude)  # as git spells each, which the cache key reads too
        explanation = explained(found, config["profiles"], args.explain) if args.explain else None
        previous = read_previous(args.previous) if args.previous else (None, None, None)
        _outputs_ready(args)
    except ValueError as exc:
        _say(str(exc))
        return EXIT_USAGE
    if args.list_checks:
        print(render_checks(table(found, config["profiles"])))
        return EXIT_CLEAN
    if args.list_models:
        return _models()
    if explanation is not None:
        print(render_explained(explanation), end="")
        return EXIT_CLEAN
    if args.try_paths:
        return _try(args.try_paths, chosen, args.fail_on, args.third_party)
    return _reviewed(args, chosen, scope, previous)


def _models() -> int:
    """`--list-models`: the arm's chat models, each with what a review can do on it. The login is asked first, so no
    login starts: LiteLLM starts GitHub's device login where it finds no token. Asked by the owner: no command named
    the models, and one the plan leaves off showed only at a review's call, as `model_not_supported`."""
    from .judge.config import available_models, require_login
    from .judge.settings import chosen as made
    from .judge.settings import model_pick

    if (why := require_login()) is not None:
        _say(why)
        return EXIT_USAGE
    try:
        arm, rows, notes = available_models()
    except ValueError as exc:
        _say(str(exc))
        return EXIT_DEGRADED
    named, chosen = model_pick()
    # Read by review: `--model gpt-4.1`, the arm's default, was marked the default: a blank setting alone is.
    print(render_models(arm, rows, notes, chosen, named if made().model[1] else None))
    return EXIT_CLEAN


def _guideline_model(given: str) -> str:
    """One `--guideline-model`, `ID=MODEL`: a guideline's id and a model, each named. The id is held to the guidelines
    there are where the catalog is read."""
    one, said, name = given.partition("=")
    if not (said and one.strip() and name.strip()):
        raise argparse.ArgumentTypeError(f"{given!r} is not ID=MODEL. Give it as security=gpt-4.1")
    return given


def _added(parser: argparse.ArgumentParser, args: argparse.Namespace) -> tuple[str, ...]:
    """The globs given beyond the config's, which argparse appends to the config's own: the hand-off's check of the
    fixes repeats them, and reads the config's again. Each as `--flag=glob`, so one that starts with `-` reads as no
    flag. Kept on `args`, as the comment's name is, where the hand-off is rendered."""
    return tuple(
        f"{flag}={glob}"
        for dest, flag in (("skip", "--skip"), ("scan", "--scan"), ("third_party", "--third-party"))
        for glob in getattr(args, dest)[len(parser.get_default(dest)) :]
    )


def _given_work_items(chosen: Selection, args: argparse.Namespace) -> Selection:
    """`chosen`, each guideline that judges the change against its work items left off where the review is given
    none: its silence would read as a change that meets them. Read by review, and reproduced: a file of no work
    item, which the front end writes for a pull request that links none, ran the guideline over nothing, and
    approved. One asked for by name is a usage error then, and so is a profile left with no check, which ran nothing
    and approved. A dry run chooses as the review it plans: read by a second review, and reproduced, it kept a
    guideline the review left off. Another mode takes no work items, and lists or tries the run as the profile makes
    it. Where progress is told, it says so: a pipeline's log holds the report, whose `off` names it."""
    unread = chosen.work_item_readers()
    if _planned(args) or args.work_items_read.items or not unread:
        return chosen
    given = f"--work-items {args.work_items} names no work item it could read"
    why = given if args.work_items else "no --work-items was given"
    does = ("judges the change against its work items", "work items", "Give --work-items a file that names some")
    return _left_off(chosen, chosen.without_work_items(), unread, args, why, does)


def _planned(args: argparse.Namespace) -> bool:
    """Whether another mode than a review runs, which lists or tries the run as the profile makes it: a dry run plans
    the review itself, so it chooses as the review does."""
    return any(getattr(args, dest) for dest in MODES if dest != "dry_run")


def _left_off(
    chosen: Selection,
    left: Selection,
    unread: tuple[str, ...],
    args: argparse.Namespace,
    why: str,
    does: tuple[str, ...],
) -> Selection:
    """`left`, `chosen` with the guidelines `unread` names left off, since the review gives them nothing to read, as
    `why` says: one asked for by name is a usage error, and so is a profile left with no check. `does` is what such a
    guideline does, what it is left without, and what to give it. Read by a simplify pass: the work items' and the
    claims' policy were one copied."""
    what, without, give = does
    if named := [check for check in unread if check in args.check]:
        raise ValueError(f"{named[0]} {what}, and {why}. {give}, or drop the check")
    if not left.rules and not left.guidelines:
        raise ValueError(f"Profile {chosen.name} runs no check without {without}, and {why}. {give}, or choose another")
    if not args.quiet and (args.progress or _terminal(sys.stderr)):
        _say(f"{', '.join(unread)} did not run: {why}")
    return left


def _pull_request_read(
    args: argparse.Namespace, found: Catalog, profiles: dict, selected: Selection
) -> PullRequestText:
    """What `--pull-request` names, read, or none where it names nothing; refused before it is read where no check of
    the run reads it: given there, the flag did nothing. The refusal names a profile that runs the checklist, or under
    `--check` the check to add: read by review, `--check` alone dropped every other check the profile ran."""
    if not args.pull_request:
        return NO_PULL_REQUEST
    if not selected.claim_readers():
        if not (readers := found.claim_readers()):
            raise ValueError("--pull-request is read by no guideline of this reviewer. Drop the flag")
        runs = expanded(profiles, found.ids(), found.groups())
        holding = [name for name, ids in runs.items() if readers[0] in ids]
        give = f"--profile {holding[0]}" if holding and not args.check else f"--check {readers[0]} too"
        raise ValueError(
            f"--pull-request is read by {readers[0]}, which this run leaves off. Give {give}, or drop the flag"
        )
    return read_pull_request(args.pull_request)


def _given_claims(chosen: Selection, args: argparse.Namespace) -> Selection:
    """`chosen`, each checklist guideline left off where the pull request and its work items make no claim, as
    `_given_work_items` leaves off what reads work items: its silence would read as a change that does what they say.
    The claims are kept on `args`, where the run reads them. One asked for by name is a usage error then, and so is a
    profile left with no check."""
    pull = args.pull_request_read
    args.claims = claims_of(pull.title, pull.description, criteria(args.work_items_read))
    unread = chosen.claim_readers()
    if _planned(args) or args.claims.listed or not unread:
        return chosen
    files = (("--pull-request", args.pull_request), ("--work-items", args.work_items))
    given = [f"{flag} {path}" for flag, path in files if path]
    names = "names" if len(given) == 1 else "name"
    why = f"{' and '.join(given)} {names} no claim" if given else "no --pull-request was given"
    # Read by review: said to name no claim, a text withheld for its key. Several are counted: named, two made the
    # sentence 22 words, past the 20 every sentence the package prints keeps to.
    if withheld := args.claims.withheld:
        why = f"{withheld[0]} holds" if len(withheld) == 1 else f"{len(withheld)} of the texts given hold"
        why += " a private key"
    give = "Give --pull-request a file that says what the change does"
    does = ("checks what the change does of each claim", "a claim", give)
    return _left_off(chosen, chosen.without_claims(), unread, args, why, does)


def _parted(chosen: Selection, args: argparse.Namespace) -> tuple[tuple[str, ...], ...]:
    """The flags each part of a change too large for one run gives its guidelines: `--work-items=FILE` too where the
    work items were read, and none of the guidelines that read them where none were, as a review given none leaves
    them off. Read by an audit, and reproduced: the parts named `guideline.requirements` with no file, each one
    stopping with exit 2, and a dry run, given none, planned it into every part."""
    given = chosen.work_item_readers() and args.work_items_read.items  # none read: the readers are left off already
    return (*args.guidelines_alone, *([(f"--work-items={args.work_items}",)] if given else []))


def _rules_alone(found: Catalog, profiles: dict, chosen: Selection) -> tuple[tuple[str, str], ...]:
    """The flags that run this review's rules and no guideline: a profile that runs them alone, where one does, as
    `default-rules` does `default`'s, else each by `--check`; none where it runs no rule. Read by review: the parts of a
    change too large for one run read no file the skip list or `scan` leaves out, which one review's rules read."""
    if not (ruled := {rule.check_id for rule in chosen.rules}):
        return ()
    # Each profile's ids: one that equals the rules holds no guideline.
    runs = expanded(profiles, found.ids(), found.groups())
    if name := next((name for name, ids in runs.items() if set(ids) == ruled), None):
        return (("--profile", name),)
    return tuple(("--check", check) for check in sorted(ruled))


def _mode_alone(args: argparse.Namespace) -> None:
    """A mode besides a review reads none of a review's own flags: measured, `--explain` beside `--json` cleared the
    file, then wrote nothing and exited 0. `--try` reads files on disk, and takes no repository either, nor a flag that
    names what a review reads: read by review, and reproduced, it took `--path-exclude`, used none of it, and read the
    file it named to leave out, exit 0."""
    stops = next((flag for dest, flag in MODES.items() if getattr(args, dest)), None)
    if stops is None:
        return
    # A dry run plans with the work items as the review reads them: read by review, one that took none planned a
    # guideline the review it planned left off.
    planned = {"work_items", "pull_request"} if stops == "--dry-run" else set()
    if given := [flag for dest, flag in REVIEW_ONLY.items() if getattr(args, dest) and dest not in planned]:
        raise ValueError(f"{given[0]} is a review's, and {stops} runs no review. Drop one of them")
    if stops != "--try":
        return
    if args.repo is not None:
        raise ValueError("--try reads files on disk. Drop the repository")
    if named := next((flag for dest, flag in OF_A_CHANGE.items() if getattr(args, dest)), None):
        raise ValueError(f"{named} names what a review reads, and --try reads the files it is given. Drop {named}")


def _compared(args: argparse.Namespace) -> tuple[str, str | None, str]:
    """The repository, and the base and head compared in it, as the flags name them or a person at a terminal
    answers; `ValueError` or `GitError` for what cannot be reviewed."""
    repo = repository(args.repo)
    if args.cache and Path(args.cache).expanduser().resolve().is_relative_to(Path(repo).resolve()):
        raise ValueError(
            f"--cache {args.cache} lies in the repository under review: nothing is written into it. Name a folder "
            "outside it"
        )
    if args.staged and args.head:
        raise ValueError("--staged reviews the index. Drop --head")
    base, head = ("HEAD", "the index") if args.staged else target(repo, args.base, args.head, args.all)
    return repo, base, head


def _reviewed(args: argparse.Namespace, chosen: Selection, scope: tuple[str, ...], previous: Previous) -> int:
    """A review. The engine — ADK, and the judge's agents, graph, plugins, run and verifier — is imported where a
    guideline runs, or a flag of the engine's own asks for its run, and nowhere else: measured, best of seven,
    `--list-checks` started in 0.75 s with it imported first and 0.13 s without, `--try` in 0.73 s and 0.15 s; and best
    of three by the installed command, the demo's rules-only review took 0.87 to 0.94 s, 0.41 s of it the engine
    imported for a graph holding no agent, which the pre-push hook paid on every push."""
    guidelines = tuple(guideline.check_id for guideline in chosen.guidelines)
    # Only a guideline calls a model: a profile without one needs no key, and runs no verifier either.
    # A checklist reports no finding, so no verifier is asked of it: read by review, its model was asked for and named.
    # Read by review: `--previous` may carry earlier findings, which a verifier is asked of with or without `--verify`,
    # and its model went unchecked until its call.
    roles = chosen.roles(verify=args.verify, previous=bool(args.previous), staged=args.staged)
    why, model = _arm(roles, chosen.guidelines) if guidelines else (None, "")
    if why is not None and not args.dry_run:  # a dry run reports an arm that is not ready; a review stops at it
        _say(why)
        return EXIT_USAGE
    try:
        repo, base, head = _compared(args)
    except (ValueError, GitError) as exc:
        _say(str(exc))
        return EXIT_USAGE
    # Told at a terminal, where a person waits, or when asked; a pipeline's log stays the report alone.
    say = None if args.quiet else _say if args.progress or _terminal(sys.stderr) else None
    if say is not None:
        say(f"reading {head} against {base or 'the empty tree'}")
    with _beating(say, lambda: "reading the change"), _uncollected():
        evidence = collect_evidence(
            repo,
            base,
            head,
            scope,
            staged=args.staged,
            **chosen.head_reading(),
            diff_cap=args.diff_cap,
            skip=args.skip,
            scan=args.scan,
            third_party=args.third_party,
            exclude=args.path_exclude,
        )
    if evidence["status"] != "success":
        # Measured: a first review of a repository checked out on main ended at "adds nothing" with no way on, and so
        # does a head that shares no history with its base. The flags are the command's, so the command names them;
        # the index takes neither.
        rescope = (
            f". Name the branch to review with --head, or its base with --base. Or review every file at {head!r} with "
            "--all, not --base"
        )
        # Read by review: a scope that left nothing named no next step.
        if args.path_exclude:
            narrowed = ". Name another folder with --path, or drop --path-exclude"
        else:
            narrowed = ". Name another folder with --path, or drop it to review the whole change"
        if evidence.get("rescope") and not args.staged:
            evidence["error_message"] += rescope
        _say(evidence["error_message"] + (narrowed if evidence.get("narrowed") else ""))
        return EXIT_USAGE
    _tell_started(say, evidence)
    # Which of the previous review's findings still stand in the head's text, read now: where a guideline runs, the
    # rules let the texts go before its model calls, and the report then reads none. Read by an outside audit.
    evidence["standing"] = still_standing(previous[0], evidence)
    # What every report says of the review itself, a dry run's too: with no guideline there is no model to name; an
    # arm that is not ready names no model either: `why` says why.
    # Asked by the owner: what made each review, its version and the commit a checkout runs from, a dry run's too.
    reviewer = (version(), commit())
    shown = {"model": model, "profile": chosen.name, "off": chosen.off, "checks": chosen.ids(), "reviewer": reviewer}
    # The runs that read a change the guidelines cannot read in one, which the dry run prints and a review asks about.
    given, parted = (*args.added, *args.capped), _parted(chosen, args)
    # What no run reads: the checklist's own input, where no part's guideline or hand-off reads the work items too.
    items = args.work_items and not args.handoff and not chosen.work_item_readers()
    idle = [flag for flag, read in (("--pull-request", args.pull_request), ("--work-items", items)) if read]
    told = told_in_parts(evidence, parted, given, args.rules_alone, unread=idle) if parted else []
    if args.dry_run:
        unread = not_read(evidence["files"], guidelines)
        print(
            render_dry_run(
                evidence,
                **shown,
                guidelines=guidelines,
                ready=why or "ready",
                unread=unread,
                config=str(CONFIG),
                told=told,
                claims=args.claims if chosen.claim_readers() else None,
            )
        )
        return EXIT_CLEAN
    # Under `--quiet` too, which silences a review that passes: one with files unread never does.
    if not _goes_on(told):
        _say("stopped before any model call: review it as the lines above say")
        return EXIT_USAGE
    return _decided(args, chosen, evidence, shown, previous, say)


def _goes_on(told: Sequence[str]) -> bool:
    """Whether a review the guidelines cannot read in one run goes on, before its first model call: `told`, the runs
    that read it, on stderr; then a person at a terminal chooses, and a pipeline, which nothing can ask, goes on, the
    hole named in its report. True where the change fits, `told` empty."""
    if not told:
        return True
    for line in told:
        print(line, file=sys.stderr)
    if not _a_terminal():
        return True
    while True:
        said = _answer("review: go on anyway, the files above unread? Answer y or n: ")
        if not said:  # the end of the input, or Ctrl-C: no choice to spend the calls
            return False
        if (answer := said.strip().lower()) in ("y", "yes", "n", "no"):  # a bare Enter is asked again, as `_ask` does
            return answer in ("y", "yes")


@contextlib.contextmanager
def _uncollected() -> Generator[None]:
    """The garbage collector paused while the evidence is gathered, and what that made kept out of its later passes:
    the head's parsed modules hold no reference cycle, so counting references frees each when the tree is let go, and
    scanned, millions of nodes cost the collector seconds. Measured on a signature change's review, the same report
    either way: litellm's 2,776 files, 4.7 to 6.2 s against 2.7 to 2.9; ADK's 815, 1.7 s against 1.3."""
    gc.disable()
    try:
        yield
    finally:
        gc.freeze()
        gc.enable()


def _drafts(args: argparse.Namespace) -> Severity | None:
    """The least severe finding whose code an output shows, the verifier asked for no other's fix: any in the JSON and
    in the cache, which serves a JSON later; a blocker or a major in the comment and the hand-off; None where no output
    shows code, the text report and JUnit. Read by a cleanup pass and by review: fixes were drafted that went
    nowhere."""
    if args.json or args.cache:
        return "minor"
    return "major" if args.comment or args.handoff else None


def _arm(roles: tuple[str, ...], guidelines: Sequence[Guideline]) -> tuple[str | None, str]:
    """Whether the arm the guidelines call is ready, and the model the report names where it is: the verifier's own
    model where one may be asked, under --verify or of the findings --previous carries, beside everyone's, every model
    the run would build checked before anything is spent. The engine's first import, made only where a guideline
    runs."""
    from .judge.config import require_ready, served

    presets = {guideline.id: guideline.models for guideline in guidelines}
    why = require_ready(roles=roles, presets=presets)
    return why, served(roles, presets) if why is None else ""


def _decided(
    args: argparse.Namespace,
    chosen: Selection,
    evidence: Evidence,
    shown: dict,
    previous: Previous,
    say: Callable[[str], None] | None,
) -> int:
    """The review decided and reported: served from the cache where one holds it; else the rules, and the guidelines
    where any runs. `--trace`, `--debug-log` and `--record` are the engine's own and bring its run too."""
    at = time.strftime(NAME_TIME)  # one second for both files a run names itself
    if args.comment == COMMENT_NAME:
        args.comment = _named_after(evidence, COMMENT_NAME, at)
    if args.handoff == HANDOFF_NAME:
        args.handoff = _named_after(evidence, HANDOFF_NAME, at)
    cached = _cached_at(args, chosen, evidence, shown["model"], shown["reviewer"][0], previous) if args.cache else None
    if cached is not None and (hit := _from_cache(cached)) is not None:
        if not args.quiet:
            _say(f"served from the cache: {cached.name}, a review of these commits with these checks and models")
        return _delivered(args, hit["report"], hit["handoff"], hit["comment"], hit["data"], hit["code"])
    # Under --all the files are the project: its measures, read before the checks node lets the texts and tree go.
    health = measured(evidence["files"], evidence["tree"]) if evidence["whole"] else None
    previous = _in_scope(args, evidence, previous)
    engine = bool(chosen.guidelines) or any(getattr(args, flag) for flag in ENGINE)
    judged = _judged(args, chosen, evidence, say, previous[0]) if engine else _ruled(args, chosen, evidence, say)
    return _reported(args, evidence, *judged, shown, previous, health, cached, tidies=chosen.tidies())


def _in_scope(args: argparse.Namespace, evidence: Evidence, previous: Previous) -> Previous:
    """The previous review, where it read this repository and scope: else none, and the person told what to name."""
    seen, _health, scope = previous
    if seen is None or scope in (None, reviewed_scope(evidence)):
        return previous
    _say(
        f"--previous {args.previous} reviewed another repository or scope. No finding is marked new or "
        "fixed. Name the --json report of this branch's last review"
    )
    return None, None, scope


def _ruled(
    args: argparse.Namespace, chosen: Selection, evidence: Evidence, say: Callable[[str], None] | None
) -> tuple[Outcome, dict, dict[str, float]]:
    """A profile with no guideline: every rule run as `--try` runs them, no engine imported, no model to name, nothing
    spent, and no agent timed, as the report says of such a review either way."""
    if say is not None:
        say(f"running {len(chosen.rules)} rule(s)")
    began = time.monotonic()
    with _beating(say, lambda: "running the rules"):
        rules, holes = from_rules(run_rules(evidence, chosen.rules))
    if say is not None:
        say(f"rules done in {time.monotonic() - began:.1f} s")
    outcome = Outcome(unread=not_read(evidence["files"], ()), errors=holes)
    fold(outcome, rules, chosen.ids(), chosen.tidies())
    return outcome, unspent(args.max_tokens or None), {}


def _judged(
    args: argparse.Namespace,
    chosen: Selection,
    evidence: Evidence,
    say: Callable[[str], None] | None,
    earlier: Earlier | None = None,
) -> tuple[Outcome, dict, dict[str, float]]:
    """The rules, then the guidelines, over a session that starts with the change they read, in no event a log could
    carry; every guideline finishes, whatever one of them does; then the `earlier` review's findings of the same
    branches this run passed over, each judged by a verifier, then the second opinion and the fold. The checks node
    drops the tree and the texts once the rules have read them; a ceiling of 0 is none. One event loop for the run
    and its second opinion: `asyncio.run` makes a loop and closes it, and a client a library kept from the
    guidelines' calls met a closed loop at the verifiers', as ADK's cached Gemini client did
    (google/adk-python#5538; since 2.10 ADK keeps one a loop) and as a cache keyed by the loop's id still can."""
    import asyncio

    from google.adk.runners import InMemoryRunner

    from .collect.git import texts_at_head
    from .judge.agents import BLAST, CLAIMS, DIFF, IGNORED, WORK_ITEMS, for_the_guidelines
    from .judge.graph import build_app
    from .judge.plugins import ONE_TURN, Progress, accounted
    from .judge.run import read_checklist, read_checks, read_guidelines, run_seeded
    from .judge.verify import second_opinion

    # A checklist reports no finding: read apart, and never asked of a verifier.
    guidelines = chosen.finders()
    checklists = chosen.claim_readers()
    # Probed by review: a README the scan leaves out reached no model, and a claim it did read as not seen. Shown the
    # guidelines' block, alone the checklist named no file cut from it, and a claim there read not seen.
    unread = not_read(evidence["files"], checklists)
    unseen = [*evidence.get("ignored", []), *evidence.get("skipped", {}), *unread, *evidence.get("outside", [])]
    claims = {CLAIMS: claims_text(args.claims, unseen)} if checklists else {}
    # The work items as a guideline that reads them is shown them: a review given none never runs one.
    reads = bool(chosen.work_item_readers())
    work_items = {WORK_ITEMS: work_items_text(args.work_items_read)} if reads else {}
    verify = args.verify and bool(guidelines)  # a profile with no guideline calls no model, the verifier's included
    app = build_app(
        chat=False,
        checks=chosen,
        evidence=evidence,
        ceiling=args.max_tokens or None,
        say=say,
        debug_log=args.debug_log,
        record=args.record,
    )
    if args.trace:
        _traced(args.trace)
    runner = InMemoryRunner(app=app)
    progress = next(plugin for plugin in app.plugins if isinstance(plugin, Progress))
    with asyncio.Runner() as loop:
        with _beating(say, lambda: _waiting(progress.running())):
            run = loop.run(
                run_seeded(
                    runner,
                    session_id="run",
                    state={
                        DIFF: evidence["diff"],
                        IGNORED: evidence.get("ignored", []),
                        # Seeded, as the diff is: read by review, written by the checks node, ADK's debug plugin
                        # logged a callee's key in the clear with the change of state.
                        BLAST: for_the_guidelines(
                            evidence["blast"], evidence.get("callers", ""), evidence.get("callees", "")
                        ),
                        **work_items,
                        **claims,
                    },
                    prompt=ONE_TURN,
                )
            )
        rules, holes = read_checks(run, chosen.rules)
        outcome = read_guidelines(run, evidence["files"], guidelines, holes, chosen.caps())
        if checklists:  # one, guideline.intent: `Outcome.intent` holds one checklist
            outcome.intent = read_checklist(run, checklists[0], args.claims, evidence["files"])
            outcome.unread = unread
        # Before the verifier: measured live, it held each finding that called valid code a syntax error.
        texts = functools.partial(texts_at_head, evidence["preflight"])
        set_misread_aside(outcome, texts)
        # Before the verifier and the fold: read by review, carried after them, one was judged by no verifier, and one
        # this run found again in other words, under another fingerprint, was counted twice at the bar. And after this
        # run's own claims are aside: read by review, and reproduced, one stood for an earlier blocker, then was gone.
        outcome.kept += carried_over(earlier, outcome, chosen.ids(), evidence)
        set_misread_aside(outcome, texts)  # the earlier review's claims, as an older version kept them
        unshown = frozenset(chosen.work_item_readers())
        # Asked by the owner: an earlier finding stands again only where a verifier holds it, `--verify` or not: with
        # it off, the carried alone are asked, about one call for each 12, and none where nothing was carried.
        carried_only = not verify and any(item.carried for item in outcome.kept)
        if verify or carried_only:
            # Never dropped by a verifier: a security rule's finding, and one judged against work items no verifier
            # is shown, which read by review it refuted as code that looked right.
            security = frozenset(rule.check_id for rule in chosen.rules if rule.security)
            doing = "verifying the findings" if verify else "checking the earlier review's findings"
            with _beating(say, lambda: doing):
                second_opinion(
                    outcome,
                    rules,
                    evidence["diff"],
                    app.plugins,
                    loop.run,
                    callers=evidence.get("callers", ""),
                    callees=evidence.get("callees", ""),
                    security=security,
                    unshown=unshown,
                    carried_only=carried_only,
                    floor=_drafts(args),
                    quotable={entry["path"]: entry["quotable"] for entry in evidence["files"]},
                )
    outcome.redacted, usage, seconds = accounted(app.plugins)
    fold(outcome, rules, chosen.ids(), chosen.tidies())
    return outcome, usage, seconds


def _reported(
    args: argparse.Namespace,
    evidence: Evidence,
    outcome: Outcome,
    usage: dict,
    seconds: dict[str, float],
    shown: dict,
    previous: Previous,
    health: Health | None,
    cached: Path | None,
    *,
    tidies: frozenset[str],
) -> int:
    """The verdict, decided by code, and the review's reports: the text one always, the hand-off and the JSON where
    asked for or kept, and the whole kept where a cache is named and the review has no hole and no finding a verifier
    could not judge. `tidies` are the checks whose findings the hand-off lists apart, as cleanup."""
    seen, seen_health, _scope = previous  # its scope held to this review's by `_in_scope`
    verdict, code = decide(outcome, args.fail_on)
    report = render(
        evidence,
        outcome,
        verdict=verdict,
        usage=usage,
        fail_on=args.fail_on,
        previous=seen,
        health=health,
        previous_health=seen_health,
        **shown,
    )
    # A review with a hole is never kept, nor one with a finding no verifier could judge: seen live, a verifier met
    # Copilot's 429 and the review approved a major no verifier judged, which the cache would have served again
    # without asking, nor one a verifier gave no fix because its call failed. The next run looks again.
    # Probed by review: a checklist that met a 429 was kept, then served. One no file was shown to is decided by the
    # change alone, and kept: read by a simplify pass, the next run asked no model and decided the same.
    failed = outcome.intent is not None and outcome.intent.failed not in ("", NOTHING_SHOWN)
    # One refuted on a line its verifier was not shown was judged: asked again, a verifier is shown no more.
    failed = failed or any(why != NOT_SHOWN for _item, why in outcome.unverified)
    keep = cached is not None and code in (EXIT_CLEAN, EXIT_FINDINGS) and not failed
    # The hand-off and the JSON only where asked for, or kept: measured by review in-process, each costs about the
    # report's own time, 0.9 and 0.2 times it on the demo and 1.6 and 1.1 times over this repository whole.
    handoff = (
        render_handoff(
            evidence,
            outcome,
            verdict=verdict,
            fail_on=args.fail_on,
            tidies=tidies,
            added=args.added,
            threads=getattr(args, "threads_read", ()),
            work_items=getattr(args, "work_items_read", NO_WORK_ITEMS),
        )
        if args.handoff or keep
        else ""
    )
    comment = (
        render_comment(
            evidence,
            outcome,
            verdict=verdict,
            fail_on=args.fail_on,
            tidies=tidies,
            profile=shown["profile"],
            model=shown["model"],
            checks=shown["checks"],
            previous=seen,
        )
        if args.comment or keep
        else ""
    )
    # The head's texts were let go before the model calls: read back only the files a finding's code stands in, so the
    # report offers a suggestion only where its code fits its file.
    from .collect.git import texts_at_head
    from .deliver.report import coded

    written = args.json or args.junit or keep
    # Only a file the change holds: a dropped finding's file is the model's words, and no suggestion stands elsewhere.
    held = {entry["path"] for entry in (*evidence["files"], *evidence.get("unscanned", ()))}
    wanted = coded(outcome) & held if written else set()
    heads = texts_at_head(evidence["preflight"], wanted) if wanted else {}
    data = (
        as_data(
            evidence,
            outcome,
            verdict=verdict,
            code=code,
            usage=usage,
            fail_on=args.fail_on,
            **shown,
            seconds=seconds,
            previous=seen,
            health=health,
            heads=heads,
        )
        if written
        else {}
    )
    if keep:
        stored = {"report": report, "handoff": handoff, "comment": comment, "data": data, "code": code}
        with contextlib.suppress(OSError):  # a cache that cannot be written costs the next run, never this one
            cached.parent.mkdir(mode=0o700, parents=True, exist_ok=True)  # the operator's alone: it quotes the code
            _written(cached, json.dumps(stored, ensure_ascii=False))
    return _delivered(args, report, handoff, comment, data, code)


def _delivered(args: argparse.Namespace, report: str, handoff: str, comment: str, data: dict, code: int) -> int:
    """The review's outputs: the report on stdout, the hand-off, the JSON and the comment where asked for; exit 3
    where a file asked for cannot be written. Each file written is then named by its full path, the comment's last:
    asked by the owner, a person should see where each went, a default name above all. Under `--quiet` a review that
    passes prints nothing, and one whose file cannot be written no longer passes: read by review, it ended in exit 3
    with no report. Each file asked for is tried, and each that cannot be written named after them: read by review,
    the comment after a JSON that could not be written was neither written nor said to be missing."""
    wrote: list[tuple[str, Path]] = []
    failed: list[tuple[str, str, str]] = []
    for flag, written, text in (
        ("hand-off", args.handoff, lambda: handoff),
        ("JSON report", args.json, lambda: json.dumps(data, indent=2, ensure_ascii=False) + "\n"),
        ("JUnit report", args.junit, lambda: render_junit(data)),
        ("code review comments", args.comment, lambda: comment),
    ):
        if not written:  # measured by review: the JSON was dumped whole for a kept review that wrote none
            continue
        path = Path(written).expanduser()
        try:
            _written(path, text())
        except OSError as exc:  # the folder was there when the review began; a full or read-only disk is not
            failed.append((flag, written, exc.strerror or str(exc)))
        else:
            wrote.append((flag, path))
    if failed or not (args.quiet and code == EXIT_CLEAN):
        _told(report, wrote)
    for flag, written, why in failed:
        _say(f"could not write the {flag} to {written}: {why}. Name a file on a disk you can write")
    return EXIT_DEGRADED if failed else code


def _told(report: str, wrote: Sequence[tuple[str, Path]]) -> None:
    """The report on stdout, then each file written by its full path, each sentence where the test of what the
    command prints reads it."""
    print(report)
    for flag, path in wrote:
        _say(f"wrote the {flag} to {path.resolve()}")


def _named_after(evidence: Evidence, template: str, at: str) -> str:
    """A file `--comment` or `--handoff` names where given none: `template` for this review's repository and branches,
    `all` for the base under `--all`, `HEAD` and `staged` under `--staged`, `at`, the local second, and the commit
    reviewed in the 12 characters the comment's first line prints, `HEAD`'s under `--staged`, which has none yet."""
    pre = evidence["preflight"]
    base = "all" if evidence["whole"] else "HEAD" if pre.get("staged") else short_ref(pre["base"])
    head = "staged" if pre.get("staged") else short_ref(pre["head"])
    commit = (pre["base_sha"] if pre.get("staged") else pre["head_sha"])[:12]
    return template.format(
        repo=_safe_name(Path(pre["repo"]).name), base=_safe_name(base), head=_safe_name(head), at=at, commit=commit
    )


def _safe_name(name: str) -> str:
    """A name as part of a file's, on every system: lower case, as the owner asked, since some systems tell `Main` from
    `main` and others do not; each run of what is not a letter, a digit, `.`, `_` or `-` one `-`, and of `_` one `_`,
    since `__` joins the parts; at most `COMMENT_NAME_CHARS` characters; no `.`, `_` or `-` at either end, so no name
    climbs a folder, runs into a `__` or ends cut on one; `branch` where none is left. A branch's name is its author's,
    and `/`, `$` and a backtick are legal in one."""
    safe = re.sub(r"_+", "_", re.sub(r"[^a-z0-9._-]+", "-", name.lower())).strip("._-")
    return safe[:COMMENT_NAME_CHARS].rstrip("._-") or "branch"


def _tell_started(say: Callable[[str], None] | None, evidence: Evidence) -> None:
    """Tell `say`, where one is, what the review reads before any check runs, as the owner asked: the repository, both
    sides at their commits, the commits since the merge base, and the files by kind, with those it leaves out. All of
    it is what the review collected already, so it costs no call of its own."""
    if say is None:
        return
    pre, files = evidence["preflight"], evidence["files"]
    head = pre["head"] if pre.get("staged") else f"{pre['head']} @ {pre['head_sha'][:9]}"
    whole = evidence.get("whole") or pre.get("unborn")
    base = "the empty tree" if whole else f"{pre['base']} @ {pre['base_sha'][:9]}"
    say(f"repository {Path(pre['repo']).name or pre['repo']}: {head} against {base}")
    if not (whole or pre.get("staged")):  # the index's base is HEAD itself, and the empty tree has no merge base
        say(f"{pre['commits_ahead']} commit(s) since the merge base {pre['merge_base'][:9]}")
    kinds = kinds_of(entry["status"] for entry in files)
    outside = len(evidence.get("outside", ()))
    say(
        f"read {len(files)} file(s)"
        + (f" ({kinds})" if kinds else "")
        + f", {len(evidence.get('ignored', ()))} ignored"
        + (f", {outside} outside the scope" if outside else "")
    )
    (grew, shrank), (tested, untested) = (_lines(files, tests, evidence.get("whole", False)) for tests in (False, True))
    say(f"Python lines added and deleted: source +{grew} -{shrank}, tests +{tested} -{untested}")


def _lines(files: list[Entry], tests: bool, whole: bool) -> tuple[int, int]:
    """The lines the change added to and deleted from the Python files read, a test's or the rest, counted from each
    file's diff, which the review read already. Python's alone: read by review, a lock file's 50 lines read as source.
    A whole project deletes none, and its diffs are not read again for it. Counted and nothing made of them: measured
    over four projects, a ratio of test lines to source lines alarmed falsely in 10 of 15 commits read."""
    own = [f for f in files if is_python_text(f["path"], f.get("text")) and is_test(f["path"]) == tests]
    added = sum(len(entry["added"] or ()) for entry in own)
    if whole:
        return added, 0
    return added, sum(line[:1] == "-" for entry in own for _at, line in hunk_lines(unreleased(entry["diff"])))


@contextlib.contextmanager
def _beating(say: Callable[[str], None] | None, what: Callable[[], str]) -> Generator[None]:
    """Tell `say` what the review still does, every `HEARTBEAT_SECONDS` while the block runs. Asked by the owner: a
    person at a terminal must never read a long model call as a hang."""
    if say is None:
        yield
        return
    done, began = threading.Event(), time.monotonic()

    def beat() -> None:
        while not done.wait(HEARTBEAT_SECONDS):
            say(f"still {what()}: {time.monotonic() - began:.0f} s")

    thread = threading.Thread(target=beat, name="heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def _waiting(running: Sequence[str]) -> str:
    """What a person waits on while the graph runs: the guidelines still running, else the graph's own work."""
    return f"waiting on {', '.join(running)}" if running else "working"


#: The packages a guideline's call goes through, each as installed, in the cache key.
ENGINES = ("google-adk", "litellm", "google-genai")


def _cached_at(
    args: argparse.Namespace, chosen: Selection, evidence: Evidence, model: str, version: str, previous: Previous
) -> Path:
    """Where a decided review of these inputs is kept: a file named by a hash of everything its result depends on —
    the reviewer's own code, its config and its version, the interpreter that parses the tree, the commits or the
    index, what of them is covered and what of the tree went unread, the checks and every setting, the previous
    report as it was read, each model a call would go to and each engine it goes through, and each outside tool a rule
    runs. A missing input would serve a stale approval."""
    from .collect.tools import IDENTITIES
    from .judge.settings import fallback_name, registries

    digest = hashlib.sha256()
    tools = sorted({rule.tool for rule in chosen.rules if rule.tool})
    here = Path(__file__).parent
    for path in sorted(here.rglob("*")):
        # Each path from this folder down: read whole, a checkout under a folder named `tui` left every file out. Not
        # `tui/` here, the terminal front end's old folder, where a checkout keeps a person's old config after the
        # front end moved to an application of its own, `tui/` at the root: no review reads it.
        inside = path.relative_to(here)
        if path.suffix in (".py", ".toml") and "__pycache__" not in inside.parts and inside.parts[0] != "tui":
            digest.update(inside.as_posix().encode() + b"\0" + path.read_bytes())
    # What was read, byte for byte, a file at a time: the index has no commit to name it by, and a hash of a commit's
    # diffs costs nothing beside the review it would spare. Joined first, the diffs were copied twice at once.
    diffs = hashlib.sha256()
    for f in (*evidence["files"], *evidence.get("unscanned", ())):
        diffs.update(unreleased(f["diff"]).encode())
        diffs.update(b"\0")
    pre = evidence["preflight"]
    said = {
        # The scope as preflight resolved it, whole: read by review, the refs the report prints were left out.
        "preflight": pre,
        "scope": evidence["scope"],
        "whole": evidence["whole"],
        "profile": chosen.name,
        "checks": list(chosen.ids()),
        # Everything the run was asked but where its outputs go: a flag added later is in the key from the start.
        "asked": {key: value for key, value in sorted(vars(args).items()) if key not in OUTPUTS},
        "untracked": evidence.get("untracked"),  # `--staged`'s note: a new untracked file is a new report
        "ignored": evidence.get("ignored"),  # read by review: a staged change to a vendored file served a stale list
        "outside": evidence.get("outside"),  # read by review: one staged outside --path served a stale count
        # Each model a call would go to, the verifier's among `model`'s roles under --verify, where a guideline runs.
        "models": [model, fallback_name()] if chosen.guidelines else [],
        # The operator's own registries, which a rule reads and no flag names: read by review, a review kept before
        # the setting was served after it, its finding for the registry with it.
        "registries": registries(),
        # Each outside tool a rule that runs reads, as it would run: a newer ruff finds what an older one did not.
        "tools": {tool: IDENTITIES[tool]() for tool in tools},
        # codegraph as it would read the change: the guidelines' calls come from its map too, where no rule reads it.
        "codegraph": IDENTITIES["codegraph-diff"](),
        # And each engine a guideline's call goes through: read by an audit, a newer one sends another request.
        "engines": {name: installed(name) for name in ENGINES} if chosen.guidelines else {},
        # As `read_previous` read it: read again here, a pipe gave nothing the second time and a FIFO never answered.
        "previous": previous,
        # What of the head's tree went unread: read by review, a blob a partial clone fetched since served a stale
        # verdict, read with the tree as a floor.
        "tree": [evidence["blast"].skipped, list(evidence["blast"].unparsed), evidence["blast"].listed],
        "python": platform.python_version(),  # the parser the tree is read with: 3.15 reads what 3.14 refuses
        # The version the report and the JSON name. Not the commit: the code is hashed above, so a kept report names
        # the commit whose same code made it, and a commit that changed no code empties no cache.
        "version": version,
        "diffs": diffs.hexdigest(),
    }
    digest.update(json.dumps(said, sort_keys=True, default=str).encode())
    return Path(args.cache).expanduser() / f"{digest.hexdigest()[:32]}.json"


def _from_cache(path: Path) -> dict | None:
    """A kept review, or None: nothing kept, or a file that is not one, which is reviewed afresh, never trusted."""
    try:
        hit = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError, RecursionError:  # RecursionError: nested past what `json.loads` reads
        return None
    shape = {"report": str, "handoff": str, "comment": str, "data": dict, "code": int}
    fits = isinstance(hit, dict) and all(isinstance(hit.get(key), kind) for key, kind in shape.items())
    return hit if fits and hit["code"] in (EXIT_CLEAN, EXIT_FINDINGS) else None


def main(argv: list[str] | None = None) -> int:
    """The command, with a last resort: an error nothing above named ends as one sentence and exit 3, a review that
    did not finish, never Python's own exit 1, which is the code for "a blocker was found". Measured before: errors
    found and named one at a time, six recorded in the design record and a seventh by review, each ended so. Ctrl-C
    ends as one sentence and the shell's own code for it, 130; a reader that closes the pipe early, as `| head` does,
    as one sentence and exit 3, the report undelivered. Measured before: a traceback and 130, and exit 3 or Python's
    own 120 for a closed pipe. A reviewer that could not load says so, exit 3."""
    if UNLOADED is not None:
        # Never `uv tool upgrade --reinstall adk-review`: measured, uv refuses it once the checkout's pins have moved,
        # and with the front end alone installed it names `uv tool install adk-review`, which asks PyPI, where the
        # reviewer is not.
        print(
            f"review: the reviewer could not load ({UNLOADED}). Install it again as its README says, with "
            "`--reinstall`. For `uv run adk-review`, run `uv sync --locked --reinstall` in its checkout",
            file=sys.stderr,
        )
        return 3  # EXIT_DEGRADED, which the imports that failed would have named
    try:
        return _review(argv)
    except Terminated:
        _say("terminated: the review did not finish")
        return EXIT_TERMINATED
    except KeyboardInterrupt:
        _say("interrupted: the review did not finish")
        return EXIT_INTERRUPTED
    except BrokenPipeError:
        with contextlib.suppress(OSError, ValueError):  # Python flushes stdout at exit, into the same closed pipe
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        _say("the report's reader closed it before its end. It never got the verdict")
        return EXIT_DEGRADED
    except Exception as exc:  # noqa: BLE001 -- a crash must never read as a verdict
        _say(f"the review did not finish: {type(exc).__name__}: {exc}")
        return EXIT_DEGRADED


def settle() -> None:
    """A review's process-wide settings, once a process, for each command that runs one: `run`, and the pre-push
    hook's."""
    warnings.filterwarnings("ignore", message=".*EXPERIMENTAL.*")  # ADK announces a flag on every tool declaration
    # ADK logs a failed node with its whole traceback through Python's last-resort stderr handler. The report
    # names the guideline and the reason, so that logger gets a handler that prints nothing; configured logging
    # (an operator's basicConfig) still receives every record.
    logging.getLogger("google_adk").addHandler(logging.NullHandler())
    # genai warns, on every Gemini call ADK makes, that it would rather be called another way; the same handler.
    logging.getLogger("google_genai").addHandler(logging.NullHandler())
    # A job stops a run with SIGTERM, which would end the process where it stands: ruff's copies of the branch's files
    # stayed in the temporary folder. Raised as an exception, the run lets go of what it holds, as on Ctrl-C.
    signal.signal(signal.SIGTERM, _terminated)


def run() -> int:
    """The process boundary, for `python -m adk_review.review` and the installed `adk-review` alike: the
    process-wide settings, once, then `main`, which stays a function of its arguments."""
    settle()
    return main()


if __name__ == "__main__":
    raise SystemExit(run())
