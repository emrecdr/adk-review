"""Ruff over the changed Python files at the head commit, for a rule that names the codes it reads: its diagnostics.

The files, as the collector read them at the head commit, are written into a temporary directory; nothing runs from, or
writes into, the repository under review. Ruff runs `--isolated`, with the reading rule's own codes and nothing of the
reviewed repository's configuration, and `--ignore-noqa`, so a branch can neither configure nor silence the rule that
judges it. Ruff lints the texts the collector read and no more: a file not read whole is the reading rule's hole, as it
is every file rule's. What the diagnostics mean — a severity, a fix — is each rule's that names ruff: `lint`, `pitfalls`
and `simplify`.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
import sysconfig
import tempfile
import threading
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path, PurePath, PurePosixPath
from typing import NamedTuple

from ..core.evidence import Change, unreleased
from ..core.rules import Diagnostic, is_python_text
from ..core.text import CODE_MAX_CHARS, CUT_MARK, IPYTHON_OPENERS, lines_of, notebook, set_aside, squash
from .diff import base_line
from .git import on_path, started

RUFF_TIMEOUT_S = 60
#: Ruff's answer is read a finding at a time, and past this many none is: what it named past them is a hole. Measured
#: by review, three files of unary minus chains made ruff write 589 MB of JSON each, read whole: 90 s and 4.5 GB.
RUFF_FINDINGS_MAX = 500_000
#: The most characters of ruff's own reason for a code a finding gives, cut between its sentences: with the page's
#: address after it, it fits a finding's reason. Asked by the owner: a reason that was a link alone said nothing.
RUFF_REASON_MAX_CHARS = 600
#: A code block of ruff's page, from its opening fence to its closing one.
_FENCED = re.compile(r"^```.*?^```[ \t]*$", re.MULTILINE | re.DOTALL)
#: A sentence that leads into a code block, `For example:`, left with nothing to lead into once the block is out: from
#: a sentence's start alone. Read by a simplify pass, and measured: unanchored, it scanned from every character, 73 ms
#: of ruff's 977 pages, and 426 ms on one of 16,000 characters with no sentence's end.
_LEAD_IN = re.compile(r"(?:^|(?<=[.!?\x00]))[^.!?\x00]*:\s*\x00")
#: The longest run of whole sentences a reason holds.
_SENTENCES = re.compile(rf".{{0,{RUFF_REASON_MAX_CHARS - 1}}}[.!?](?=\s|$)", re.DOTALL)


#: Ruff's code for a name nothing defines.
UNDEFINED = "F821"
#: The most characters one command line that runs ruff holds, its program's path among them: Windows holds a command
#: line to 32,767. Read by an audit: every file's path on one line failed from about 2,230 Python files, and each rule
#: that reads ruff was named as one whose file could not be written.
ARGV_CHARS = 30_000


class _UnrunError(Exception):
    """Ruff could not start: its words are why."""


class _FloodError(Exception):
    """Ruff named more findings than `RUFF_FINDINGS_MAX`."""


class _UntakenError(Exception):
    """Ruff ran, and said a code it was given has no effect: what it said."""


#: How ruff says, on stderr and at exit 0, that it runs no check for a code it was given: one its release holds in
#: preview. Measured by review: ruff 0.16.0 answered `RUF071` so, and no finding read as none found.
_UNTAKEN = re.compile(r"Selection .* has no effect")


#: What breaks a row where ruff and pyrefly count one: a lone `\r` too, which git reads as within a line.
_ROW_BREAK = re.compile(r"\r\n?|\n")
#: How ruff ends the words of a count over its limit, the count first: "Too many arguments (6 > 5)", and C901's,
#: PLR0911's, PLR0912's and PLR0915's alike.
_COUNT = re.compile(r"\((\d+) > (\d+)\)$")


class Rows(NamedTuple):
    """A file's lines as git numbers them, and the git line each row a tool counts falls on: a tool counts a lone
    `\r` as a line's end, and git does not. Read by review: one put every finding below it a line past git's, and one
    on an added line was dropped."""

    lines: list[str]
    at: list[int]

    def place(self, row: int) -> tuple[int, str]:
        """A tool's `row` as `(git's line number, that line)`: past the file's end, the row itself and no line."""
        number = self.at[row - 1] if 0 < row <= len(self.at) else row
        return number, self.lines[number - 1] if 0 < number <= len(self.lines) else ""


def rows_of(text: str) -> Rows:
    """`text`'s lines as git numbers them, and the git line of each row a tool counts."""
    if "\r" not in text:  # each row a line: measured on litellm, the pattern's walk took 0.17 s, this 0.06
        return Rows(lines_of(text), list(range(1, text.count("\n") + 2)))
    at, line = [1], 1
    for found in _ROW_BREAK.finditer(text):
        line += "\n" in found.group()
        at.append(line)
    return Rows(lines_of(text), at)


def diagnose(
    evidence: Change, select: Sequence[str], ignore: Sequence[str], line_length: int | None = None
) -> dict[str, list[Diagnostic]] | str:
    """Ruff's diagnostics on the Python files the change touched, as the collector read them at the head, by path —
    or, as a string, why ruff could not look. `select` and `ignore` are the reading rule's own codes: ruff reads no
    other configuration; `line_length` the width it holds `E501` to, None for ruff's own."""
    ruff = beside() or on_path("ruff")  # by its full path: on Windows the current directory is searched first
    if ruff == "ruff":  # the name alone: found nowhere on PATH
        return "ruff is not on PATH. `uv run` puts the project's own there"
    texts = {
        f["path"]: f["text"]
        for f in evidence["files"]
        if f["text"] is not None and is_python_text(f["path"], f["text"])
    }
    if not texts:
        return {}
    try:
        return _known(
            evidence,
            _run(ruff, texts, select, ignore, line_length),
            lambda base: _run(ruff, base, select, ignore, line_length),
        )
    except _UnrunError as exc:
        return f"ruff could not run ({exc})"
    except OSError as exc:  # a disk that refuses the write: full, or read-only
        return f"a changed file could not be written to lint ({exc.strerror})"
    except _FloodError:
        return f"ruff named more than {RUFF_FINDINGS_MAX:,} findings, and those past them were not read"
    except _UntakenError as exc:  # another ruff than the reviewer's own, which `pyproject.toml` pins
        return f"this ruff runs no check for a code the rule selects ({exc}). `uv run` runs the project's own"
    except (ValueError, KeyError, IndexError, TypeError) as exc:  # an answer of another shape than ruff's JSON
        return f"ruff's answer could not be read ({type(exc).__name__})"
    except subprocess.CalledProcessError as exc:  # ruff's cause sits on no fixed line, so all it said goes, flat
        return f"ruff exited {exc.returncode}: {squash(exc.stderr) or 'no reason given'}"
    except subprocess.TimeoutExpired:
        return f"ruff did not answer within {RUFF_TIMEOUT_S} s"


def _known(
    evidence: Change,
    found: dict[str, list[Diagnostic]],
    linted: Callable[[dict[str, str]], dict[str, list[Diagnostic]]],
) -> dict[str, list[Diagnostic]]:
    """`found` with each diagnostic on a line the change did not add set against the base: `known` where the base held
    it too, the same code and words on its own line there, as the diff numbers both files, a count in them no higher,
    and not where the change made it. A line the change added is its own, whatever the base held, and only a file with
    a diagnostic elsewhere is linted at the base. Where the base was not read or could not be linted, `known` stays
    None, and `listed` counts those diagnostics with the change, at the bar, as before: "did not look" never reads as
    "not caused by this change". Read by review: ruff's words tell a shell call that "seems safe" from one an edit below
    its first line made unsafe. Asked by the owner: what a change causes is kept apart from what was already in the
    files it touched."""
    held = evidence.get("base_texts") or {}  # read by the collector, as the head's texts are: no git here
    added = {f["path"]: f.get("added_at", frozenset()) for f in evidence["files"]}
    diffs = {f["path"]: f.get("diff") for f in evidence["files"]}
    wanted = {
        f["path"]: base
        for f in evidence["files"]
        if f.get("status") != "A"
        and (base := f.get("old", f["path"])) in held
        and any(item.line not in added[f["path"]] for item in found.get(f["path"], ()))
    }
    if not wanted:
        return found
    try:
        before = linted({path: held[base] for path, base in wanted.items()})
    except OSError, ValueError, KeyError, IndexError, TypeError, _FloodError, subprocess.SubprocessError:
        return found  # not compared: each `known` stays None

    marked = dict(found)
    for path in wanted:
        marked[path] = _marked(before.get(path, []), found[path], added[path], base_line(unreleased(diffs[path])))
    return marked


def _marked(
    before: list[Diagnostic], found: list[Diagnostic], added: frozenset[int], base_line: Callable[[int], int]
) -> list[Diagnostic]:
    """One file's `found`, each on a line the change did not add marked `known` against the base's `before`: the same
    code and words on the base's own line for it, each base one matched once, a count in the words no higher. Read by
    review: a parameter removed from a function of seven turned "(7 > 5)" into "(6 > 5)" on the `def` line the change
    left alone, and the finding read as the change's own. Set against any base line of the same text, as before, a
    shell call the change made unsafe was filed as already there where it deleted a like call, and approved; and
    counts were weighed only where a file held one such line."""

    def words(item: Diagnostic) -> tuple[str, str]:
        return item.code, _COUNT.sub(r"(> \2)", item.message)

    def count(item: Diagnostic) -> int:
        return int(said[1]) if (said := _COUNT.search(item.message)) else 0

    held: dict[tuple[int, str, str], list[int]] = {}
    for item in before:
        held.setdefault((item.line, *words(item)), []).append(count(item))
    marked = []
    for item in found:
        if item.line not in added:
            counts = held.get((base_line(item.line), *words(item)), [])
            fits = [n for n in counts if n >= count(item)]
            if fits:
                counts.remove(min(fits))
            item = replace(item, known=bool(fits))
        marked.append(item)
    return marked


def _run(
    ruff: str, texts: dict[str, str], select: Sequence[str], ignore: Sequence[str], line_length: int | None
) -> dict[str, list[Diagnostic]]:
    """`_ruffed`, with a notebook kept as Python source read as IPython reads it. Reported by the owner on Databricks
    notebooks: ruff read each magic and shell command as invalid syntax, a major, and measured, with one such line in a
    file it ran no other check on it. In a file `notebook` names, the lines ruff could not parse that IPython runs are
    set aside, a comment at the left margin and `pass` inside a block, and ruff reads that file again; what it says
    on them, and on a block whose every line was one, is dropped. A
    `# MAGIC` line, the text of a Databricks cell, is no commented-out code. A module with no mark keeps its errors:
    Python cannot import it."""
    found = _ruffed(ruff, texts, select, ignore, line_length)
    aside = {path: lines for path, said in found.items() if (lines := _ipython(said)) and notebook(texts[path])}
    if aside:
        masked = {path: set_aside(texts[path], lines) for path, lines in aside.items()}
        again = _ruffed(ruff, masked, select, ignore, line_length)
        emptied = {path: _emptied(masked[path], lines) for path, lines in aside.items()}  # once a file: read by review
        found |= {
            path: [
                d
                for d in again.get(path, [])
                if d.line not in lines and not (d.line in emptied[path] and d.code in STAND_IN_CODES)
            ]
            for path, lines in aside.items()
        }
    return {
        path: [d for d in said if not (d.code == "ERA001" and d.source.lstrip().startswith("# MAGIC"))]
        for path, said in found.items()
    }


#: What ruff says of a block's header only because its body is the stand-in `pass`, measured under each tool's
#: selection: a loop variable unused, an `except` that passes, and its `as` name unused. Read by review: every code on
#: such a header was dropped, a bare `except`, E722, and a password default, S107, among them.
STAND_IN_CODES = frozenset({"B007", "S110", "F841"})


def _emptied(masked: str, aside: set[int]) -> set[int]:
    """The header of each block in `masked` whose every line is one of `aside`, an IPython line set aside as `pass`:
    what ruff says there of `STAND_IN_CODES` is of the stand-in. Read by review: a loop whose only line was
    `!echo {name}` was named B007, a major."""
    rows = masked.split("\n")

    def depth(row: str) -> int:
        return len(row) - len(row.lstrip())

    def code(row: str) -> bool:
        return bool(row.strip()) and not row.lstrip().startswith("#")

    headers = set()
    for number in sorted(aside):
        inner = depth(rows[number - 1])
        if not inner:
            continue
        header = next((n for n in range(number - 1, 0, -1) if code(rows[n - 1]) and depth(rows[n - 1]) < inner), 0)
        if not header or header in headers:
            continue
        outer, body = depth(rows[header - 1]), []
        for n in range(header + 1, len(rows) + 1):
            if code(rows[n - 1]):
                if depth(rows[n - 1]) <= outer:
                    break
                body.append(n)
        if all(n in aside for n in body):
            headers.add(header)
    return headers


def _ipython(said: Iterable[Diagnostic]) -> set[int]:
    """The lines ruff could not parse that open as IPython's own: a magic or a shell command. A `%` that continues an
    expression parses, so it is never among them."""
    return {d.line for d in said if d.code == "invalid-syntax" and d.source.lstrip().startswith(IPYTHON_OPENERS)}


#: FastAPI's functions that declare a route's parameter by its default, `db: Session = Depends(get_db)`: ruff names any
#: call there, B008 and RUF009, as one that runs once. Measured on 661 public files: 93 of `lint`'s majors were such.
DECLARES = tuple(
    f"fastapi.{name}" for name in ("Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security")
)


def _ruffed(
    ruff: str, texts: dict[str, str], select: Sequence[str], ignore: Sequence[str], line_length: int | None
) -> dict[str, list[Diagnostic]]:
    """Ruff over each file's text as it stands at the head, written into a temporary directory: its diagnostics by
    path, or it raises — ruff failing, or past its timeout — for `diagnose` to name. Under `--exit-zero` a diagnostic
    never fails ruff, so any other exit is a ruff that could not run."""
    # A folder that will not go is left to the system's own cleaning: measured on CI's Windows runner, another process
    # held a copy open after ruff had answered, and its removal failing was named as a file that could not be written.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        targets, sources = laid_out(tmp, texts)
        # Every file by name, never a folder: ruff's default excludes skipped a `.venv/` or `node_modules/` a branch
        # had changed, never a file it is named. `--ignore-noqa`: an inline noqa comment in the branch silenced it.
        # `--no-cache`: nothing is written beside the files, which Windows could hold open when the folder goes.
        argv = [ruff, "check", "--no-fix", "--no-cache", "--isolated", "--exit-zero", "--ignore-noqa"]
        argv += ["--output-format", "json-lines"]
        argv += ["--config", f"lint.flake8-bugbear.extend-immutable-calls={json.dumps(DECLARES)}"]
        chosen = ["--select", ",".join(select), *(["--ignore", ",".join(ignore)] if ignore else [])]
        chosen += ["--line-length", str(line_length)] if line_length else []
        # Closed before the folder goes, a reader that stopped early stopping ruff: measured on Windows, which deletes
        # no file a process holds open, the folder's removal failed under a ruff still running, and its error was named.
        with closing(_answers(_batches([*argv, *chosen], targets), tmp)) as answer:
            found = _parsed(answer, sources, lambda: explanations(ruff))
        if not any(d.code == UNDEFINED for said in found.values() for d in said):
            return found
        # Told no version, ruff reads an old Python, where a class named in an annotation above its own end is
        # undefined: such a name stays only where ruff says so too of the Python the reviewer runs on. Read by review:
        # told a version for every code, ruff called imports of litellm's that its annotations read unused.
        newer = ["--select", UNDEFINED, "--target-version", f"py{sys.version_info.major}{sys.version_info.minor}"]
        with closing(_answers(_batches([*argv, *newer], targets), tmp)) as answer:
            still = {path: {(d.line, d.column) for d in said} for path, said in _parsed(answer, sources).items()}
        return {
            path: [d for d in said if d.code != UNDEFINED or (d.line, d.column) in still.get(path, ())]
            for path, said in found.items()
        }


def _batches(argv: list[str], targets: Sequence[str]) -> Iterator[list[str]]:
    """`argv` with `targets` after it, as many command lines as `ARGV_CHARS` asks, each holding at least one. The
    index each file's folder carries names it in any batch, so the answers read back as one."""
    room, batch, used = ARGV_CHARS - len(" ".join(argv)), [], 0
    for target in targets:
        if batch and used + len(target) + 1 > room:
            yield [*argv, *batch]
            batch, used = [], 0
        batch.append(target)
        used += len(target) + 1
    if batch:
        yield [*argv, *batch]


def _answers(lines: Iterable[list[str]], cwd: str) -> Generator[str]:
    """Ruff's answer over each command line in turn, one ruff at a time, and `_UnrunError` for one that cannot
    start, never a file that could not be written."""
    for argv in lines:
        try:
            with closing(_ruff(argv, cwd)) as answer:
                yield from answer
        except OSError as exc:
            raise _UnrunError(exc.strerror or type(exc).__name__) from exc


def laid_out(folder: str, texts: dict[str, str]) -> tuple[list[str], dict[str, Rows]]:
    """Each file written into `folder`, and the names a tool is given for them, with each file's lines as ruff and
    pyrefly count them, by path: ruff's, and `collect/pyrefly.py`'s."""
    sources: dict[str, Rows] = {}
    targets = []
    for index, (path, text) in enumerate(texts.items()):
        # Each in a folder of its own, under a name of the rule's own, never the branch's: `x.py` beside
        # `X.py/y.py` collided on a case-insensitive disk, `../../x.py` was written outside the folder, and
        # Windows holds no `nul.py`, `a:b.py` or control character. Ruff, `--isolated`, reads only the name
        # `__init__.py` and a stub's suffix from a file's path, so those are kept.
        name = "__init__.py" if PurePosixPath(path).name == "__init__.py" else "module" + _suffix(path)
        target = f"{index}/{name}"
        written = Path(folder, target)
        written.parent.mkdir()
        written.write_text(text, encoding="utf-8", newline="")
        targets.append(target)
        # Rows where a tool counts them, never `str.splitlines`, which breaks at a form feed or U+2028 too: measured,
        # the quote after one was the line above ruff's. Each is placed on git's line, which a lone `\r` breaks not.
        sources[path] = rows_of(text)
    return targets, sources


def _ruff(argv: list[str], cwd: str) -> Generator[str]:
    """The one place ruff runs, as `git._run` is git's: each line it writes on stdout as it comes, then
    `CalledProcessError` for an exit that is not 0, `_UntakenError` where it says at exit 0 that a code it was given
    has no effect, or `TimeoutExpired`, a watch stopping it at `RUFF_TIMEOUT_S`. What it says on stderr goes to a
    file, so no pipe it fills can stop it. The caller's environment with every `RUFF_*` variable left out, as git's
    runs without `GIT_*`: measured, `RUFF_OUTPUT_FILE`, set for another step of a pipeline, sent the report to that
    file, and stdout read empty."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("RUFF_")}
    with (
        tempfile.TemporaryFile() as said,
        started(
            argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=said, encoding="utf-8", errors="replace"
        ) as running,
    ):
        late = threading.Event()
        watch = threading.Timer(RUFF_TIMEOUT_S, lambda: (late.set(), running.kill()))
        watch.start()
        try:
            yield from running.stdout or ()
        finally:  # a reader that stops early stops ruff too
            watch.cancel()
            if running.poll() is None:
                running.kill()
        code = running.wait()
        if late.is_set():
            raise subprocess.TimeoutExpired(argv, RUFF_TIMEOUT_S)
        said.seek(0)
        words = said.read().decode("utf-8", "replace")
        if code:
            raise subprocess.CalledProcessError(code, argv, stderr=words)
        if _UNTAKEN.search(words):
            raise _UntakenError(squash(words))


def _parsed(
    answer: Iterable[str], sources: dict[str, Rows], explained: Callable[[], Mapping[str, str]] | None = None
) -> dict[str, list[Diagnostic]]:
    """Ruff's answer read back, a line of JSON a finding: each under the path whose index names its folder, `sources`
    in the order `laid_out` numbered them, with the line it names as the file holds it; `ValueError`, `KeyError`,
    `IndexError` or `TypeError` for an answer of another shape, `_FloodError` past `RUFF_FINDINGS_MAX`. A finding keeps
    no more than a `Diagnostic` holds: of its fix's edits, the lines they leave where `_corrected` can say, and of the
    reasons `explained` gives, asked at the first finding alone, its code's. Each text said again is kept once."""
    paths = list(sources)
    found: dict[str, list[Diagnostic]] = {}
    texts: dict[str, str] = {}

    def once(text: str) -> str:
        return texts.setdefault(text, text)

    pages: Mapping[str, str] | None = None  # ruff's reasons, read at the first finding
    count = 0
    for text in answer:
        if not text.strip():
            continue
        if (count := count + 1) > RUFF_FINDINGS_MAX:
            raise _FloodError
        hit = json.loads(text)
        path = paths[int(PurePath(hit["filename"]).parts[-2])]  # `<index>/<name>`, however ruff spells the root
        row, line = sources[path].place(hit["location"]["row"])
        code = hit["code"] or "invalid-syntax"  # ruff 0.12.0 to 0.12.7 name a file that does not parse with null
        offered = hit.get("fix") or {}
        fix, label = offered.get("message"), offered.get("applicability")
        url = hit.get("url")
        # Ruff names where a finding ends, not its last character: one that ends at a row's first column ends with the
        # row above.
        end = hit.get("end_location") or hit["location"]
        last = end["row"] - 1 if end["row"] > hit["location"]["row"] and end.get("column") == 1 else end["row"]
        said = Diagnostic(
            row,
            line,
            once(code),
            once(hit["message"]),
            fix and once(fix),
            label and once(label),
            url and once(url),
            column=hit["location"].get("column"),
            last=sources[path].place(last)[0],
            corrected=_corrected(offered, sources[path], hit["location"]["row"], last),
            explained=(pages := pages if pages is not None else (explained() if explained else {})).get(code),
        )
        found.setdefault(path, []).append(said)
    return found


def _corrected(fix: Mapping, rows: Rows, first: int, last: int) -> str | None:
    """Ruff's rows `first` to `last` as `fix`'s edits leave them: a finding's corrected code, ruff's own and no model's
    guess. None where an edit reaches past those rows, where a lone CR makes ruff's rows and git's lines differ there,
    where the edits leave no line, or where a fix holds none: a removal says what to do in its words alone. Its columns
    are characters, from 1, as Python counts them; an edit's end is past its last character."""
    edits = fix.get("edits")
    # A fix ruff labels safe alone: read by review, an unsafe one changed what code does, `== None` made `is None` for
    # a pandas object, and a display-only one hid the failure its rule names, each shown as the tool's own fix.
    if not edits or fix.get("applicability") != "safe" or not 0 < first <= last <= min(len(rows.at), len(rows.lines)):
        return None
    # One line's fix alone: read by the second review, and reproduced, a finding is placed on its first line, and code
    # over several was offered as a suggestion for that line alone.
    if first != last or (first == 1 and rows.lines[0].startswith("\ufeff")):  # ruff counts row 1 without a BOM
        return None
    lines = rows.lines[first - 1 : last]
    # Ruff's rows are git's lines there, with no lone CR inside one: read by review, the next row came with it. Past
    # the cap no fix is shown whole, and its edits are not made: measured, a 60,000-statement line took 3 s.
    if rows.at[first - 1 : last] != list(range(first, last + 1)) or any("\r" in line for line in lines):
        return None
    if sum(len(line) + 1 for line in lines) > 2 * CODE_MAX_CHARS:
        return None
    text = "".join(f"{line}\n" for line in lines)
    starts = [0, *itertools.accumulate(len(line) + 1 for line in lines)]

    def at(where: Mapping) -> int:
        row, column = where["row"], where["column"]
        if row == last + 1 and column == 1:
            return len(text)
        if not first <= row <= last or not 1 <= column <= len(lines[row - first]) + 1:
            raise ValueError(row)
        return starts[row - first] + column - 1

    try:
        spans = sorted(((at(e["location"]), at(e["end_location"]), str(e["content"])) for e in edits), reverse=True)
    except KeyError, TypeError, ValueError, IndexError:
        return None
    for start, end, content in spans:
        text = text[:start] + content + text[end:]
    fixed = text.removesuffix("\n")
    # Whole or none: read by a simplify pass, a fix past a finding's code cap was shown cut, as the tool's own fix. And
    # one no reader sees, a file's last newline, is none: read by review, it showed the line unchanged.
    seen = [line.rstrip() for line in fixed.rstrip("\n").split("\n")] != [line.rstrip() for line in lines]
    return fixed if fixed.strip() and seen and len(fixed) <= CODE_MAX_CHARS else None


def reason_of(page: str) -> str:
    """The "Why is this bad?" part of one of ruff's pages as plain sentences: its lines joined, its code blocks and the
    sentence that leads into each left out, cut between sentences at `RUFF_REASON_MAX_CHARS`; "" where the page holds
    none."""
    _, found, rest = page.partition("## Why is this bad?")
    if not found:
        return ""
    text = squash(_LEAD_IN.sub(" ", _FENCED.sub("\x00", rest.split("\n## ", 1)[0])).replace("\x00", " "))
    if len(text) <= RUFF_REASON_MAX_CHARS:
        return text
    whole = _SENTENCES.match(text)
    kept = whole.group() if whole else text[:RUFF_REASON_MAX_CHARS].rsplit(" ", 1)[0]
    return f"{kept} {CUT_MARK}{len(kept):,} characters]"  # read by review: a verifier reads it, and is told of the cut


#: Each ruff's reasons by code, by its path, kept once read: `explanations`' own.
_EXPLAINED: dict[str, dict[str, str]] = {}


def explanations(ruff: str) -> dict[str, str]:
    """Each code's reason as `reason_of` reads ruff's own page for it, from one `ruff rule --all` of the ruff that
    names the findings, read once a process, offline, a failure too. {} where ruff gives no pages: each finding then
    names the page's address alone, as before, and no check is a hole for it. Read by the second review: a ruff that
    could not answer was asked again for each run of ruff a review makes, each up to its timeout."""
    if (kept := _EXPLAINED.get(ruff)) is not None:
        return kept
    try:
        pages = json.loads("".join(_ruff([ruff, "rule", "--all", "--output-format", "json"], tempfile.gettempdir())))
    except OSError, subprocess.SubprocessError, _UntakenError, ValueError:
        return _EXPLAINED.setdefault(ruff, {})
    if not isinstance(pages, list):  # read by the suite: an answer of another shape made lint a rule that did not look
        return _EXPLAINED.setdefault(ruff, {})
    read = {
        page["code"]: why
        for page in pages
        if isinstance(page, dict)
        and isinstance(page.get("code"), str)
        and (why := reason_of(str(page.get("explanation") or "")))
    }
    return _EXPLAINED.setdefault(ruff, read)


def identity() -> str:
    """The ruff a review would run, as what its result depends on: its path and its own `--version`, or why it said
    none. Measured by review: a review `--cache` kept with one ruff was served after another that found a major in
    the change, its key the same."""
    ruff = beside() or on_path("ruff")
    if ruff == "ruff":  # found nowhere: the name alone is never run, which Windows seeks in the current folder first
        return "ruff: not on PATH"
    try:
        return f"{ruff} {''.join(_ruff([ruff, '--version'], tempfile.gettempdir())).strip()}"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"{ruff}: {type(exc).__name__}"


def beside() -> str | None:
    """The ruff installed with the reviewer, in its own interpreter's scripts folder: what an installed `adk-review`
    runs, its environment never activated, so never on PATH. None where there is none, and PATH is asked."""
    found = Path(sysconfig.get_path("scripts")) / ("ruff.exe" if os.name == "nt" else "ruff")
    return str(found) if found.is_file() else None


def _suffix(path: str) -> str:
    """The suffix ruff reads a copy of `path` under: a stub's own, since ruff holds a stub to a stub's rules, else
    `.py`, a `.pyw` file or a script with no suffix among them."""
    return ".pyi" if path.endswith(".pyi") else ".py"
