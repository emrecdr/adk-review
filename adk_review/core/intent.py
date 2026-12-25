"""What a pull request says it does, checked: the claims its title, its description and its work items' acceptance
criteria make, numbered by code, and each claim's label from a model held to the diff, as a finding's quote is.

Asked by the owner: a guideline that reads the pull request's own words and says, claim by claim, what the change
does and what it leaves out. Code numbers the claims, so a model labels each and never picks which to judge, and a
label that calls a claim done stands only on lines the diff holds. The checklist informs and never decides the
verdict: read by research, no product or study measures how often such a label is right. Pure, as the core is.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .evidence import Entry
from .findings import Finding, Review
from .secrets import holds_private_key, scrub
from .text import WHY_MAX_CHARS, cut_at, squash
from .verdict import drop_ungrounded

#: The most claims a model is shown and the checklist lists, in the order they are read, the rest counted.
CLAIMS_MAX = 40
#: The longest claim, cut where it says so: one line of a description, or one of a work item's criteria.
CLAIM_MAX_CHARS = 400
#: The most changed files a model is told it is not shown, the rest counted.
UNSEEN_SHOWN = 20

#: What a model says of one claim: done or partly done by lines it quotes, not seen in the diff, or unclear, as a claim
#: about a test run or a deployment is, which no line of code shows.
type Status = Literal["done", "partly", "not_seen", "unclear"]
#: The statuses a quote of the diff bears out.
QUOTED = frozenset({"done", "partly"})

TITLE = "the pull request's title"
DESCRIPTION = "the pull request's description"
#: What a claim the model gave no label says, one it called done with no quote, one whose quote the diff does not
#: hold, and one whose quote holds no line the change added or deleted.
NO_LABEL = "The model gave this claim no label."
NO_QUOTE = "The model quoted no line for this claim."
#: Why no checklist was made where no file of the change was shown to a model, as a change of only files the review
#: leaves out is: read by review, each claim read as one the model gave no label, though no model was asked.
NOTHING_SHOWN = "No file of the change was shown to a model, since the review leaves out each one it touches"
NOT_IN_THE_DIFF = "The model named lines that the diff does not hold."
UNCHANGED = "The model quoted only lines that the change did not touch."

#: An HTML comment, a closing one missing too: a template's prompts, and read by research, a known way to hide words
#: from the person and show them to a model. An empty one, `<!-->` or `<!--->`, closes at once, as CommonMark says.
HTML_COMMENT = re.compile(r"<!--(?:-?>|.*?(?:-->|\Z))", re.DOTALL)
#: What a person's quoted text says where an HTML comment stood: a cut a reader sees, and no hidden word.
COMMENT_CUT = "<!-- … -->"
_HEADING = re.compile(r"#{1,6}(?:\s|$)")
#: A list's marker and a ticked box, each only where the line starts: probed by review, unanchored, each was cut
#: wherever it first stood, and "the limit to 5. Then" lost its number.
_MARKER = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
#: A box no one ticked is a template's prompt, never the author's claim; a ticked one is the claim it names.
_UNTICKED = re.compile(r"\[ \]")
_TICKED = re.compile(r"^\[[xX]\]\s*")
#: The layout of a description, never a claim, probed by review on a real one: a fence opens or closes a code block,
#: a setext heading's underline, a table's row, a quote and an HTML tag open a line, a bold line is a heading, a line
#: that ends in a colon leads in a list, and an image or an address alone holds no word.
#: A fence's run, three or more backticks or tildes, and what follows it: a fence closes only on a run of its own
#: kind as long, with nothing after it, as CommonMark reads one.
_FENCE = re.compile(r"(`{3,}|~{3,})(.*)")
_UNDERLINE = re.compile(r"=+|-+")
#: The row of dashes under a table's header, each column's split by a bar, its bars at the ends optional.
_DELIMITER = re.compile(r"\|?\s*:?-+:?(?:\s*\|\s*:?-+:?)+\s*\|?")
#: How a whole sentence ends: a line that ends otherwise and is followed by one in lower case is wrapped.
_ENDS = (".", "!", "?", ";")
#: How long a line is that a column wrapped: git wraps a commit's body, which a pull request's description often is, at
#: 72 characters.
WRAP_WIDTH = 60
_LAYOUT = re.compile(r"[|>]|</?[A-Za-z]")
_BOLD = re.compile(r"(\*\*|__)[^*_]+\1")
_NO_WORDS = re.compile(r"!\[[^\]]*\]\([^)]*\)|https?://\S+")


@dataclass(frozen=True)
class Claim:
    """One thing the pull request says the change does: its number in the list, where it was said, and what."""

    number: int
    source: str
    text: str


class Quote(BaseModel):
    """The lines of one file that do a claim, or a part of it."""

    file: str = Field(description="The path of one file, as the diff names it.")
    evidence: str = Field(description="The changed lines of that file that do it, quoted verbatim.")


class Label(BaseModel):
    """A model's word on one claim. Measured live on gpt-4.1: a claim done in several files was quoted as one quote, its
    file named `a.py, b.py`, which no file's diff holds, so each quote names one file."""

    claim: int = Field(description="The claim's number, as the list gives it.")
    status: Status = Field(
        description="done: the changed lines do it. partly: they do a part of it. not_seen: the diff holds nothing "
        "that does it. unclear: code cannot show it, such as a test run, a deployment or a person's approval."
    )
    quotes: list[Quote] = Field(
        default_factory=list, description="For done or partly: one quote for each file whose changed lines do it."
    )
    note: str = Field(description="One sentence: what the change does for the claim, or what it leaves out.")

    @field_validator("note")
    @classmethod
    def _note_cut(cls, note: str) -> str:
        """A model's note, cut as a finding's reason is."""
        return cut_at(note, WHY_MAX_CHARS)


class Checklist(BaseModel):
    """A checklist guideline's answer: a label for each claim. The list is required, so an answer with no list is
    refused as a reply that does not fit; a claim the list leaves out is named as one not checked."""

    labels: list[Label]


@dataclass(frozen=True)
class Item:
    """One claim as the checklist lists it: its label, and where a quote bears it out, the lines, as the diff holds
    them."""

    claim: Claim
    status: Status
    note: str
    file: str = ""
    line: int | None = None
    evidence: str = ""


@dataclass(frozen=True)
class Intent:
    """The checklist one review made: the check that made it, each claim it lists, how many claims past the cap it
    does not, why it could not be made, where it was not, and each text no model was shown, holding a private key."""

    check: str
    items: tuple[Item, ...] = ()
    more: int = 0
    failed: str = ""
    withheld: tuple[str, ...] = ()


@dataclass(frozen=True)
class Claims:
    """The claims a checklist is shown, in order; how many past the cap it is not; and where each text that holds a
    private key, which gave none, was said."""

    listed: tuple[Claim, ...] = ()
    more: int = 0
    withheld: tuple[str, ...] = ()


def said(text: str, markdown: bool = True) -> list[str]:
    """Each line a person wrote in `text`, Markdown as a pull request's description is or text as a work item's
    criteria are read: no comment, heading, unticked box, code block, table, quote, HTML tag or lead-in, no line with
    no word, and no list marker. Only `markdown` joins a line wrapped mid-sentence and reads a table with no bar first:
    read by review, a work item's criteria, from HTML, end each line where their author did, and a table's rows there
    are claims. Each credential is hidden before a line is joined: a password with no quotes is read only where it
    stands alone on its line after its name, and reproduced, one in a description reached the model."""
    raw = HTML_COMMENT.sub("", text).splitlines()
    rows = [row.strip() for row in raw]
    lines, fenced, indented, tabled, last = [], "", False, False, -1
    unticked: int | None = None  # the row of the last box left unticked, or of the line it wrapped onto
    for at, row in enumerate(rows):
        if (fence := _fence_after(row, fenced)) is not None:
            fenced = fence
            continue
        # A table needs no bar first: its header is the row above a row of dashes, and its rows hold a bar up to a
        # blank line. Read by review, one with no bar first gave its header and each row a claim.
        header = markdown and at + 1 < len(rows) and "|" in row and _DELIMITER.fullmatch(rows[at + 1])
        tabled = bool(row) and (header or (tabled and "|" in row))
        if tabled:
            continue
        # Code indented four spaces after a blank line, as Markdown reads it, up to a line that is not: read by review,
        # each row was stripped first, and a line of code became a claim. A nested list item stays its list's.
        starts = at == 0 or not rows[at - 1] or indented
        indented = raw[at].startswith(("    ", "\t")) and starts and not _MARKER.match(row)
        if indented:
            continue
        underlined = at + 1 < len(rows) and _UNDERLINE.fullmatch(rows[at + 1]) and not _MARKER.match(row)
        if fenced or underlined or _LAYOUT.match(row):
            continue
        line = _MARKER.sub("", row, count=1)
        # A line wrapped mid-sentence goes on the claim above it: read by review, a description wrapped at 72 columns
        # gave half a sentence a claim. One in lower case is wrapped only under a line as long as a wrapped one is,
        # and none joins past the cap: read by review, short lines and a long paragraph became one claim, cut there.
        wrapped = raw[at][:1] == " " or (row[:1].islower() and len(rows[at - 1]) >= WRAP_WIDTH)
        # A box left unticked is no claim, nor is the line it wraps onto: read by an outside audit, the second was one.
        if _UNTICKED.match(line) or (markdown and unticked == at - 1 and line == row and wrapped):
            unticked = at
            continue
        if _HEADING.match(line) or line.endswith(":") or _BOLD.fullmatch(line):
            continue
        if (
            markdown
            and lines
            and last == at - 1
            and line == row
            and wrapped
            and not lines[-1].endswith(_ENDS)
            and len(lines[-1]) + len(row) < CLAIM_MAX_CHARS
        ):
            lines[-1], last = squash(f"{lines[-1]} {scrub(line)[0]}"), at
        elif any(ch.isalpha() for ch in _NO_WORDS.sub("", line)):
            lines.append(squash(scrub(_TICKED.sub("", line, count=1))[0]))
            last = at
    return lines


def _claimed(source: str, text: str) -> list[str]:
    """The lines one text makes claims of: the title one whole, where it holds a word, as a person writes it on one
    line, and a description or a work item's criteria as `said` reads each. Read by review: a title that opened with a
    tag's look, ended in a colon or was bold whole was read as layout, and made no claim."""
    if source == TITLE:
        return [squash(scrub(text)[0])] if any(ch.isalpha() for ch in text) else []
    return said(text, markdown=source == DESCRIPTION)


def claims_of(title: str, description: str, criteria: Iterable[tuple[str, str]]) -> Claims:
    """The claims the pull request's `title` and `description` and each work item's `criteria`, by where each was said,
    make, in that order, each once, and how many past `CLAIMS_MAX` are not listed. A text that holds a private key
    gives none, and is named: no model is shown a line of one, as no model is shown a file that holds one."""
    texts = [(TITLE, title), (DESCRIPTION, description), *criteria]
    withheld = tuple(source for source, text in texts if holds_private_key(text))
    found = [(source, line) for source, text in texts if source not in withheld for line in _claimed(source, text)]
    seen: set[str] = set()
    unique = []
    for source, text in found:
        if (key := text.casefold()) not in seen:
            seen.add(key)
            unique.append((source, text))
    claims = tuple(
        Claim(number, source, cut_at(text, CLAIM_MAX_CHARS)) for number, (source, text) in enumerate(unique, 1)
    )
    return Claims(claims[:CLAIMS_MAX], max(len(claims) - CLAIMS_MAX, 0), withheld)


def _fence_after(row: str, fenced: str) -> str | None:
    """The fence left open after `row`: the run that opened it, "" where `row` closes it, or None where `row` is no
    fence. Read by review: a fence of four backticks holding one of three, as a description quotes Markdown, closed at
    the inner one, and its code became a claim."""
    if not (fence := _FENCE.match(row)):
        return None
    run, rest = fence.groups()
    if not fenced:  # read by review: a line opening with code in three backticks lost every claim after it
        return None if run[0] == "`" and "`" in rest else run  # a backtick fence's info string holds no backtick
    return "" if run[0] == fenced[0] and len(run) >= len(fenced) and not rest.strip() else fenced


def claims_text(claims: Claims, unseen: Sequence[str] = ()) -> str:
    """The claims as a model reads them, one a line by its number and where it was said, the count past the cap, and
    each changed file it is `unseen`, as the scan leaves out a README: a claim one may do is not seen for that alone."""
    lines = [f"{claim.number}. ({claim.source}) {claim.text}" for claim in claims.listed]
    if claims.more:
        lines.append(f"{claims.more} more claim{'s are' if claims.more > 1 else ' is'} not shown.")
    if unseen:
        past = len(unseen) - UNSEEN_SHOWN
        # Read by review: a path holding a newline wrote a forged claim line under the real one.
        named = ", ".join(cut_at(squash(path), CLAIM_MAX_CHARS) for path in unseen[:UNSEEN_SHOWN])
        lines.append(
            f"Files the change touches that you are not shown: {named}{f', and {past} more' if past > 0 else ''}."
        )
    return "\n".join(lines)


def checked(claims: Claims, checklist: Checklist, files: Sequence[Entry]) -> list[Item]:
    """Each claim in order with the model's first label for it, each quote of done or partly held to its file's diff as
    a finding's is (`drop_ungrounded`), and to a line the change made, one it added by its number or one it deleted:
    probed by review, an unchanged line beside a hunk bore a claim out. The first quote that holds stands. A done claim
    none holds is unclear, and says why. A partly one stays partly, its part undone still to do: measured live, one
    with no quote read unclear and left the comment and the hand-off, though its email was not sent."""
    quotable = {f["path"]: f["quotable"] for f in files}
    framing = {f["path"]: f["framing"] for f in files}
    changed = {f["path"]: f["added_at"] for f in files}
    first: dict[int, Label] = {}
    for label in checklist.labels:
        first.setdefault(label.claim, label)
    items = []
    for claim in claims.listed:
        label = first.get(claim.number)
        if label is None:
            items.append(Item(claim, "unclear", NO_LABEL))
        elif label.status not in QUOTED:
            items.append(Item(claim, label.status, label.note))
        elif isinstance(held := _held(claim, label, quotable, framing, changed), Finding):
            items.append(Item(claim, label.status, label.note, held.file, held.line, held.evidence))
        elif label.status == "partly":
            items.append(Item(claim, "partly", f"{label.note} {held}"))
        else:
            items.append(Item(claim, "unclear", held))
    return items


def _held(
    claim: Claim,
    label: Label,
    quotable: dict[str, list[list[tuple[int, str]]]],
    framing: Mapping[str, Sequence[str]],
    changed: Mapping[str, Collection[int]],
) -> Finding | str:
    """The first of the label's quotes that grounding places, as it places a finding's, on a line the change added or
    deleted: its file the diff's and its evidence the lines as the diff holds them. Else why none holds."""
    why = NO_QUOTE
    for quote in label.quotes:
        if not quote.evidence.strip():
            continue
        quoted = Finding(file=quote.file, severity="minor", title=claim.text, evidence=quote.evidence, suggestion="")
        kept, _dropped = drop_ungrounded(Review(findings=[quoted]), quotable, framing)
        if not kept:
            why = UNCHANGED if why == UNCHANGED else NOT_IN_THE_DIFF
            continue
        finding, lines, deleted, _done = kept[0]
        added = changed.get(finding.file, ())
        if deleted or (lines is not None and any(number in added for number in range(lines[0], lines[1] + 1))):
            return finding
        why = UNCHANGED
    return why
