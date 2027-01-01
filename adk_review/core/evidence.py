"""What a review reads, as the collector hands it over: the evidence, and each changed file in it.

One dict, not a class, since ADK's session state and a kept review hold it as one, and the checks node lets go of
what no one reads after the rules by blanking keys, never by changing shape. Spelled here once, so each key is read
as it was written: measured before it was spelled, a key the checks node blanked after the rules was read by the
JSON report, and `added_at` came in to outlive it. `collect/git.py` gathers it, `collect/change.py` arranges it,
`judge/checks.py` runs the rules over it and lets go, `deliver/report.py` reads it last. Where there is nothing to
review, the collector answers a `Failure` in its place; the rules read the `Change` alone, which `--try` hands them
too.
"""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict

# For the type checker alone: `rules.py` reads `Entry` back, so an import here would make a cycle. Read a type's keys
# from `__required_keys__` and `__optional_keys__`: `__annotations__` evaluates these names, and fails.
if TYPE_CHECKING:
    from .blast import Blast
    from .rules import Diagnostic, Tree


class Entry(TypedDict):
    """One changed file: as git lists it, as the rules read it, as the guidelines are shown it, and as the report
    names it."""

    path: str  # repository-relative, as git spells it
    status: str  # A, M, D, R, C or T, as `diff-tree` letters it
    old: NotRequired[str]  # a renamed or copied file's former path, under R and C alone
    #: A Python file's text before the change, "" for one the change added, None where the collector read none
    before: NotRequired[str | None]
    #: For a uv lockfile, each package index over TLS the pyproject.toml or uv.toml beside it declares at the head
    indexes: NotRequired[tuple[str, ...]]
    diff: str | None  # its whole diff as git printed it, for the rules; None once the checks node let it go
    added: list[tuple[int, str]] | None  # each line the change added, numbered in the new file; None once let go
    added_at: frozenset[int]  # the added lines' numbers, kept for the report after `added` is let go
    quotable: list[list[tuple[int, str]]]  # the lines a guideline may quote, hunk by hunk; [] where none read it
    framing: list[str]  # the lines the fence puts around what the guidelines read, which a quote may run into
    unread: str  # why the guidelines could not read it whole, "" where they could
    cut: bool  # whether the guidelines' view of it is cut: at the diff cap, or past the block's
    text: str | None  # its text at the head, for the file rules; None where not read, or once let go
    #: Why its text was not read whole, a hole for a rule that reads it whole, and for a link the review reads one for
    #: each line rule too, until the file it names is read; None otherwise.
    unread_text: str | None
    target: NotRequired[str]  # the file a symbolic link names, whose text it holds, every line new under its name
    #: A symbolic link, known from the change's own mode: its lines are the file it names, which the line rules read
    #: as its text, and a hole for them where that file was not read or not followed; one of a kind `scan` leaves
    #: out is read as its own path. Read by review: marked only where the link was followed, one in a tree git could
    #: not list was read as its own path and approved.
    link: NotRequired[bool]
    shown: NotRequired[
        dict[int, str] | None
    ]  # the lines its diff shows, by number, where its text was not read; None once let go
    diagnostics: NotRequired[Sequence[Diagnostic]]  # an outside tool's, on the copy a rule naming the tool reads


#: Why a symbolic link the review reads is a hole, until the file it names is read as text.
LINK_UNREAD = "was not read as the file it names"


def entry(
    path: str,
    status: str,
    diff: str | None,
    added: list[tuple[int, str]],
    *,
    old: str | None = None,
    text: str | None = None,
    link: bool = False,
) -> Entry:
    """One changed file as it first stands, before the guidelines' view and the head's text are added: every key
    spelled once, `added_at` derived once. Measured before it was spelled: the collector and `--try` each built the
    dict by hand, and a key added to one went missing from the other."""
    made: Entry = {
        "path": path,
        "status": status,
        "diff": diff,
        "added": added,
        "added_at": frozenset(number for number, _text in added),
        "quotable": [],
        "framing": [],
        "unread": "",
        "cut": False,
        "text": text,
        "unread_text": None,
        "before": "" if status == "A" else None,  # an added file held nothing; the collector reads the rest
    }
    if old is not None:
        made["old"] = old
    if link:
        made["link"] = True
    return made


def unreleased[T](value: T | None) -> T:
    """A file's diff or added lines, read while the evidence still holds them: the checks node lets go of both once
    the rules have read them, and a read after is a mistake named, never an empty answer read as nothing found."""
    if value is None:
        raise LookupError("read after the checks node let it go")
    return value


class Change(TypedDict):
    """What the rules read of the evidence: each changed file and the head's tree, as `--try` hands them its own."""

    files: list[Entry]  # each changed file, in path order
    tree: Tree | None  # the head as the tree rules read it; None where it could not be listed, or once let go
    unscanned: NotRequired[list[Entry]]  # the project's own files `scan` leaves out, for the credential rules alone
    base_texts: NotRequired[dict[str, str] | None]  # each modified Python file's base text, by its base path
    # `collect/codemap.py`'s CodeMap, why codegraph could not build one, or None where there is nothing to map: kept
    # from its first use to `_release`. Typed loosely, as `core` imports nothing of `collect`.
    codemap: NotRequired[object]


class Failure(TypedDict):
    """Why there is nothing to review, in the evidence's place."""

    status: Literal["error"]
    error_message: str  # one sentence, the command's exit 2
    rescope: NotRequired[bool]  # nothing to compare with the base: the command names the flags that rescope it
    narrowed: NotRequired[bool]  # nothing under the scope: the command names --path and --path-exclude


class Evidence(Change):
    """Everything the rules and the guidelines read, gathered in plain Python before any model runs."""

    status: Literal["success"]
    preflight: (
        dict  # the scope as `preflight` resolved it: the repository, the base and head, their shas, the merge base
    )
    diff: (
        str  # the block the guidelines read: a `### <path>` heading and a fenced diff per file, capped, each cut named
    )
    blast: Blast  # what at the head depends on each changed file, read beside the block, never inside it
    callers: NotRequired[str]  # each call into a function the change touched, from a file it left alone, with its lines
    callees: NotRequired[str]  # each definition an added line calls or overrides, outside the diff, with its lines
    whole: bool  # under --all: every file at the head is the change, diffed against the empty tree
    scope: list[str]  # the folders --path named, as git spells them; [] for the whole change
    exclude: NotRequired[list[str]]  # the folders and files --path-exclude named, as git spells them
    unmatched: NotRequired[list[str]]  # each of both that names no path the head or the change holds: misspelt
    #: Where the guidelines cannot read the change in one run, the runs that can, each the `--path` values one names;
    #: [] where it fits.
    parts: NotRequired[list[list[str]]]
    left_out: NotRequired[int]  # how many files the change keeps the guidelines' block left out, each a hole
    skipped: dict[str, str]  # the files the operator's skip list left to the rules, by path with the glob
    #: The changed files the review leaves out, by the config's scan and third_party: the credential rules still read
    #: the project's own among them, but for a binary one, and nothing reads another project's code.
    ignored: NotRequired[list[str]]
    untracked: list[str] | None  # under --staged, what git neither tracks nor ignores; None otherwise
    outside: list[str]  # the changed files that lay outside the scope, for the report to count and the checklist
    # The previous review's findings whose quoted lines stood in the head's text as the change was read, by
    # fingerprint, with the lines each stood on, first and last: the command asks it before the rules let the texts
    # go, and the report reads it.
    standing: NotRequired[dict[str, tuple[int, int]]]
