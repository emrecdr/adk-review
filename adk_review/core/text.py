"""The string rules every group shares: whitespace flattened, lines numbered as git numbers them, and a cut that names
itself and never halves a credential.

Pure, and here rather than beside their first callers because both sides of
the model boundary use them: `collect` cuts a diff before a model reads it,
and `deliver` cuts a quote before a person does.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from .secrets import CREDENTIAL_REACH, spans

#: A reason is read by a person: a verifier's prose, a raw exception that escaped the engine; 400 characters say it.
REASON_MAX_CHARS = 400
#: A quote is read by a person, who has its file and line for the rest, or by the chat's verdict agent. A rule quotes
#: the whole added line, and a minified one ran to 200,000 characters. Cut after the scrub, so no cut halves a
#: credential past its pattern.
EVIDENCE_MAX_CHARS = 400
#: A finding's title and its change are a model's own words, read by a person and by the coding agent a hand-off is
#: for. Nothing capped them, and an injection that survives into one needs room: a title is one line, a change a few
#: sentences or a short snippet. Cut where the finding is made, so every reader reads the same. A title keeps 300:
#: reported by the owner, cut at 200 it lost what the issue was, a model's two short sentences past the cap.
TITLE_MAX_CHARS = 300
SUGGESTION_MAX_CHARS = 1_200
#: A finding's reason and its corrected code, a model's words too, cut as the change is: a reason
#: is two to four sentences, what is wrong, its cause and its result, the code the lines it fixes. Measured on
#: Copilot's gpt-4.1 over the demo's orders, two runs under `full`: nine reasons of 193 to 357 characters, 268 the
#: median, where a blocker's was 186 at most before; four sentences of 20 words with their names fit, and a model
#: that writes past 20, as one did there.
WHY_MAX_CHARS = 800
CODE_MAX_CHARS = 1_200


#: The byte-order mark some Windows editors open a file with, as a review takes it off the file's text. The first of two
#: stays: Python refuses the second, and lint names it. So does one before a Git LFS pointer, past blank lines: Git LFS
#: reads no pointer behind a mark, and checks the file out as it is written.
_BOM = re.compile(r"\ufeff(?!\ufeff|\s*+(?:version http|ext-\d))")


def without_bom(text: str) -> str:
    """A file's text without its byte-order mark, as Python's import reads it. Reproduced: its parser refuses the mark
    in a text, so each rule that reads a file's tree passed over a marked file in silence."""
    return text[1:] if _BOM.match(text) else text


#: The first line Databricks writes in a notebook kept as a `.py` source file.
DATABRICKS_MARK = "# Databricks notebook source"


def is_databricks_notebook(first_line: str) -> bool:
    """Whether a file whose first line is `first_line` is a Databricks notebook: that line the mark, a byte order mark
    before it aside. Databricks reads the mark on the first line alone, so a comment above it makes the file a plain
    module. Read by review: comments let in above the mark passed over a plain module's undefined `spark`."""
    return first_line.lstrip("\ufeff").strip() == DATABRICKS_MARK


#: The line that opens a cell of a notebook kept as Python source in Jupytext's and VS Code's percent format.
PERCENT_CELL = "# %%"
#: What opens a line IPython runs and Python cannot: a magic, `%pip` or `%run`, and a shell command, `!ls`.
IPYTHON_OPENERS = ("%", "!")


def notebook(text: str) -> bool:
    """Whether `text` is a notebook kept as Python source, whose cells IPython runs: a Databricks notebook, or one with
    a `# %%` cell."""
    lines = text.split("\n")
    return is_databricks_notebook(lines[0]) or any(line.startswith(PERCENT_CELL) for line in lines)


def set_aside(text: str, numbers: Iterable[int]) -> str:
    """`text` with each line of `numbers`, as git numbers them, an IPython line, set aside, and each line it continues
    onto with a closing backslash blank, so every line keeps its number. One at the left margin becomes a comment,
    which no block needs and no rule counts as a statement; one inside a block becomes `pass` at its indentation, so
    the block holds a statement still. Read by review: a comment in a block whose only line it was left the block
    empty, read as invalid syntax; `pass` at the margin was a statement above the imports, E402; and a line continued
    onto was left behind, its indentation unexpected."""
    rows = text.split("\n")
    for number in sorted(set(numbers)):
        if not 0 < number <= len(rows):
            continue
        row = rows[number - 1]
        at = len(row) - len(row.lstrip())
        rows[number - 1] = f"{row[:at]}pass" if at else f"#{row[1:]}"
        while row.rstrip().endswith("\\") and number < len(rows):
            row, rows[number] = rows[number], ""
            number += 1
    return "\n".join(rows)


def squash(text: str) -> str:
    """`text` with every run of whitespace, newlines included, as one space."""
    return " ".join(text.split())


def lines_of(text: str) -> list[str]:
    """`text` as git numbers its lines, the numbers a diff's hunk headers and the report carry: broken at "\\n" alone,
    a CRLF one break. `str.splitlines` breaks at a form feed, U+2028 and six more besides, and measured, one form feed
    put every line after it one off, so a file rule read the wrong line and a directive hid from the rule that guards
    the guidelines."""
    lines = text.replace("\r\n", "\n").split("\n")
    return lines[:-1] if lines and lines[-1] == "" else lines


def backticks(text: str) -> int:
    """The longest run of backticks in `text`, 0 for none: a fence or a code span one longer is one the text's own
    backticks cannot close, for a diff the guidelines read and a quote the report prints alike."""
    return max((len(run) for run in re.findall(r"`+", text)), default=0)


#: What opens a Markdown block at a line's start: a heading, a quote, a list, a table, a break, HTML, a fence or a
#: link's definition, `[x]: url`. A code span or emphasis opens none, `` `x` `` or `*x*`: read by review, escaped, it
#: showed its marks.
_OPENS_A_BLOCK = re.compile(r"\s*(?:[#>|<+=\[-]|\d+[.)]|`(?=``)|~(?=~~)|[*_](?=\s|$)|\*(?=\*\*)|_(?=__))")


def as_words(text: str) -> str:
    """`text` read as words where it opens a Markdown line: the mark a heading, a quote, a list, a table, HTML, a fence
    or a link's definition opens with escaped, `\\#`, or the full stop after a list's number, `1\\.`. Read by review: a
    model's `## Tidy` after a change's code opened a heading in the comment and the hand-off, as a title with a line
    break once forged a verdict."""
    opened = _OPENS_A_BLOCK.match(text)
    if opened is None:
        return text
    at = opened.end() - 1
    return f"{text[:at]}\\{text[at:]}"


def fence(text: str) -> str:
    """A code fence longer than any run of backticks in `text`, three at least: measured, a markdown file's own fence
    of three, a context line of the change, closed the fence of three the change was written in."""
    return "`" * max(3, 1 + backticks(text))


#: How a cut names itself after what it kept: a reader of a capped text knows it is not whole.
CUT_MARK = "[… cut at "


def cut_at(text: str, limit: int, *, sep: str = " ") -> str:
    """`text` cut at `limit` characters with the cut named, as every cap in the reviewer names its cut, and never inside
    a credential: the cut moves to the start of one it would split, and names where it fell. Half a credential matches
    no shape, so no scrub after the cut would hide it: measured with the cut where the cap fell, 30 of an AWS secret's
    40 characters reached every guideline, and a cap a scrub did not follow sent 20 characters of a token.

    `sep` sits between the kept text and the marker, unless the text ends with it: a space inline, a newline after a
    block.
    """
    if len(text) <= limit:
        return text
    read = limit + CREDENTIAL_REACH
    found = spans(text[:read], cut=len(text) > read)  # one crossing the cut starts before it
    while straddled := [start for start, end in found if start < limit < end]:
        limit = min(straddled)
    kept = text[:limit]
    return f"{kept}{'' if kept.endswith(sep) else sep}{CUT_MARK}{limit:,} characters]"


def short_ref(ref: str) -> str:
    """A ref's name without the folder git keeps it in, as a person names it: a hand-off's check names a ref in full,
    and read by review, its folder took a file name's 20 characters and stood in a sentence where the name alone
    reads."""
    return re.sub(r"^refs/(heads|remotes|tags)/", "", ref)


#: What each of git's status letters says a change did to a file, in the order a summary names them.
KINDS = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed", "C": "copied", "T": "changed in type"}


def kinds_of(statuses: Iterable[str]) -> str:
    """How many files a change added, modified, deleted or renamed, by git's status letter for each: `2 added, 1
    deleted`, each kind it holds in that order, and any other letter, a conflict's say, counted as `other`."""
    counts = Counter(status[:1] for status in statuses)
    said = [f"{counts.pop(letter)} {kind}" for letter, kind in KINDS.items() if letter in counts]
    return ", ".join([*said, f"{counts.total()} other"] if counts else said)
