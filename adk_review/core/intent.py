"""What a pull request says it does, checked: the claims its title, its description and its work items' acceptance
criteria make, numbered by code, and each claim's label from a model held to the diff, as a finding's quote is.

Asked by the owner: a guideline that reads the pull request's own words and says, claim by claim, what the change
does and what it leaves out. Code numbers the claims, so a model labels each and never picks which to judge, and a
label that calls a claim done stands only on lines the diff holds. The checklist informs and never decides the
verdict: read by research, no product or study measures how often such a label is right. Pure, as the core is.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .findings import Finding, Review
from .secrets import holds_private_key
from .text import WHY_MAX_CHARS, cut_at, squash
from .verdict import drop_ungrounded

#: The most claims a model is shown and the checklist lists, in the order they are read, the rest counted.
CLAIMS_MAX = 40
#: The longest claim, cut where it says so: one line of a description, or one of a work item's criteria.
CLAIM_MAX_CHARS = 400

#: What a model says of one claim: done or partly done by lines it quotes, not seen in the diff, or unclear, as a claim
#: about a test run or a deployment is, which no line of code shows.
type Status = Literal["done", "partly", "not_seen", "unclear"]
#: The statuses a quote of the diff bears out.
QUOTED = frozenset({"done", "partly"})

TITLE = "the pull request's title"
DESCRIPTION = "the pull request's description"
#: What a claim the model gave no label says, and one whose quote the diff does not hold.
NO_LABEL = "The model gave this claim no label."
NOT_IN_THE_DIFF = "The model named lines that the diff does not hold."

#: An HTML comment, a closing one missing too: a template's prompts, and read by research, a known way to hide words
#: from the person and show them to a model.
_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_HEADING = re.compile(r"#{1,6}(?:\s|$)")
_MARKER = re.compile(r"(?:[-*+]|\d+[.)])\s+")
#: A box no one ticked is a template's prompt, never the author's claim; a ticked one is the claim it names.
_UNTICKED = re.compile(r"\[ \]")
_TICKED = re.compile(r"\[[xX]\]\s*")


@dataclass(frozen=True)
class Claim:
    """One thing the pull request says the change does: its number in the list, where it was said, and what."""

    number: int
    source: str
    text: str


class Label(BaseModel):
    """A model's word on one claim."""

    claim: int = Field(description="The claim's number, as the list gives it.")
    status: Status = Field(
        description="done: the changed lines do it. partly: they do a part of it. not_seen: the diff holds nothing "
        "that does it. unclear: code cannot show it, such as a test run, a deployment or a person's approval."
    )
    file: str = Field(default="", description="For done or partly: the path of the file whose lines are quoted.")
    evidence: str = Field(default="", description="For done or partly: the diff lines that do it, quoted verbatim.")
    note: str = Field(description="One sentence: what the change does for the claim, or what it leaves out.")

    @field_validator("note")
    @classmethod
    def _note_cut(cls, note: str) -> str:
        """A model's note, cut as a finding's reason is."""
        return cut_at(note, WHY_MAX_CHARS)


class Checklist(BaseModel):
    """A checklist guideline's answer: a label for each claim. The list is required, so an answer that names none is
    refused as a reply that does not fit."""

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
    does not, and why it could not be made, where it was not."""

    check: str
    items: tuple[Item, ...] = ()
    more: int = 0
    failed: str = ""


def said(text: str) -> list[str]:
    """Each line a person wrote in `text`, Markdown as a pull request's description is or text as a work item's
    criteria are read: no comment, heading, unticked box or line with no letter, and no list marker."""
    lines = []
    for raw in _COMMENT.sub("", text).splitlines():
        line = _MARKER.sub("", raw.strip(), count=1)
        if _HEADING.match(line) or _UNTICKED.match(line) or not any(ch.isalpha() for ch in line):
            continue
        lines.append(squash(_TICKED.sub("", line, count=1)))
    return lines


def claims_of(title: str, description: str, criteria: Iterable[tuple[str, str]]) -> tuple[tuple[Claim, ...], int]:
    """The claims the pull request's `title` and `description` and each work item's `criteria`, by where each was said,
    make, in that order, each once, and how many past `CLAIMS_MAX` are not listed. A text that holds a private key
    gives none: no model is shown a line of one, as no model is shown a file that holds one."""
    texts = [(TITLE, title), (DESCRIPTION, description), *criteria]
    found = [
        (source, line)
        for source, text in texts
        if not holds_private_key(text)
        for line in (said(text)[:1] if source == TITLE else said(text))
    ]
    seen: set[str] = set()
    unique = []
    for source, text in found:
        if (key := text.casefold()) not in seen:
            seen.add(key)
            unique.append((source, text))
    claims = tuple(
        Claim(number, source, cut_at(text, CLAIM_MAX_CHARS)) for number, (source, text) in enumerate(unique, 1)
    )
    return claims[:CLAIMS_MAX], max(len(claims) - CLAIMS_MAX, 0)


def claims_text(claims: Sequence[Claim], more: int) -> str:
    """The claims as a model reads them, one a line by its number and where it was said, and the count past the cap."""
    lines = [f"{claim.number}. ({claim.source}) {claim.text}" for claim in claims]
    if more:
        lines.append(f"{more} more claim{'s are' if more > 1 else ' is'} not shown.")
    return "\n".join(lines)


def checked(
    claims: Sequence[Claim],
    checklist: Checklist,
    quotable: Mapping[str, list[list[tuple[int, str]]]],
    framing: Mapping[str, Sequence[str]],
) -> list[Item]:
    """Each claim in order with the model's first label for it, a quote of done or partly held to its file's diff as a
    finding's is (`drop_ungrounded`): one the diff does not bear out is unclear, and says why, never done."""
    first: dict[int, Label] = {}
    for label in checklist.labels:
        first.setdefault(label.claim, label)
    items = []
    for claim in claims:
        label = first.get(claim.number)
        if label is None:
            items.append(Item(claim, "unclear", NO_LABEL))
        elif label.status not in QUOTED:
            items.append(Item(claim, label.status, label.note))
        elif placed := _placed(claim, label, quotable, framing):
            items.append(Item(claim, label.status, label.note, placed.file, placed.line, placed.evidence))
        else:
            items.append(Item(claim, "unclear", NOT_IN_THE_DIFF))
    return items


def _placed(
    claim: Claim,
    label: Label,
    quotable: Mapping[str, list[list[tuple[int, str]]]],
    framing: Mapping[str, Sequence[str]],
) -> Finding | None:
    """The label's quote as grounding places a finding's, its file the diff's and its evidence the lines as the diff
    holds them, or None where the diff does not bear it out."""
    if not label.evidence.strip():
        return None
    quoted = Finding(file=label.file, severity="minor", title=claim.text, evidence=label.evidence, suggestion="")
    kept, _dropped = drop_ungrounded(Review(findings=[quoted]), dict(quotable), framing)
    return kept[0][0] if kept else None
