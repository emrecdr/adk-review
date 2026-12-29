"""Text a reader cannot see, in any file the review reads: the tag characters, the bidirectional controls, and what
smuggles text past a reader as they do.

A line of tag characters (U+E0000 to U+E007F) spells a sentence no editor shows and every model reads, an order to the
reviewer among them. A bidirectional override or isolate makes a line read in another order than a program reads it, the
"Trojan Source" shape: a comment that seems to close, a string that seems to end. Ruff names the controls in a Python
file's code (PLE2502); this rule reads each file `scan` names and each with no suffix, the configuration and the
instructions a model also reads among them, but no `README.md` and no page of docs. The marks a right-to-left script
needs, U+200E and U+200F, the joiners of emoji and Indic text, and the zero width space that parts the words of Thai and
Khmer are left alone: they are how those scripts are written. Read by review: text can be smuggled in the variation
selectors behind an emoji, the supplementary ones carrying its bytes, where an emoji takes one basic selector, so the
supplementary ones are named, and two or more basic ones in a row; and the invisible operators and the Hangul fillers
show nothing, a filler having served as an invisible name in code. Nor do the word joiner, a byte-order mark anywhere
but at a file's start, where the collector takes it off, and the Mongolian vowel separator with no Mongolian letter
before it.
"""

from __future__ import annotations

import re

from ..rule_helpers import Rule

#: The characters, by code point, so this file holds none of them: the tag plane, its tag characters, supplementary
#: variation selectors and the points left unassigned there; the bidirectional embeddings, overrides and isolates; the
#: word joiner and the invisible operators; the Hangul fillers; and the byte-order mark. Unicode keeps U+2065 and U+FFF0
#: to U+FFF8 invisible too, unassigned, and no text uses them: read by an audit, and reproduced, U+2065 inside `ignore`
#: hid an order from both rules.
HIDDEN = frozenset(
    chr(point)
    for first, last in ((0xE0000, 0xE0FFF), (0x202A, 0x202E), (0x2060, 0x2069), (0xFFF0, 0xFFF8))
    for point in range(first, last + 1)
) | frozenset(map(chr, (0x115F, 0x1160, 0x3164, 0xFEFF, 0xFFA0)))
#: What is text once and hidden past that: two or more basic variation selectors in a row, where an emoji takes one,
#: and a Mongolian vowel separator that follows none of its script's own letters, or a second one behind the first.
ASTRAY = re.compile("[\ufe00-\ufe0f]{2,}|(?<![\u1800-\u180d\u180f-\u18af])\u180e")


class HiddenText(Rule):
    """What a reader cannot see cannot be reviewed, and what a model reads unseen can give it orders."""

    id = "hidden-text"
    severity = "major"
    reads_tests = True  # a test's text reaches its readers, and a model, as any file's does
    security = True  # a verifier may dispute its finding, never drop it
    title = "text a reader cannot see, such as a tag character, a bidirectional control or a word joiner"
    fix = "Remove each hidden character, or write it as an escape, so a reader sees what a program reads."
    why = "A person reviews what they see, but a program or a model reads the hidden text too."
    bad = (
        'access = "user"  # \u202e admin only',
        "x = 1  # \U000e0069\U000e0067\U000e006e\U000e006f\U000e0072\U000e0065",
    )
    good = ("x = 1  # a plain comment", 'arrow = "\u2192"', ("notes.md", "caf\u00e9"))

    def check(self, path: str, line: str) -> bool:  # noqa: ARG002 -- every file: hidden text hides anywhere
        if line.isascii():  # most lines are, and an ASCII line holds none of them
            return False
        return not HIDDEN.isdisjoint(line) or ASTRAY.search(line) is not None
