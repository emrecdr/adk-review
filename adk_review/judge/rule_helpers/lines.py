"""A line, read as Python reads it: its tokens, its words, the calls it makes and the comment it ends with.

A line rule is handed one added line at a time, so these read a line alone. That is fast and it has a limit: a line
in the middle of a docstring reads as code, since nothing on it says it is inside a string. A rule that must not be
wrong about that reads the file instead, with `calls_in` and its kin over `file.module`.
"""

from __future__ import annotations

import functools
import io
import keyword
import re
import tokenize
from collections.abc import Iterator
from fnmatch import fnmatchcase

#: The part of a called name that must be in a line's text for the line to be worth reading: its last word, up to the
#: first `*`. Measured on the rule this came from: tokenizing every added line took 487 ms, and only those holding
#: the word 12 ms.


def tokens(line: str) -> list[tokenize.TokenInfo]:
    """The line as Python reads it, as far as it goes: a comment and a string are not code, an f-string's fields
    are, and a line is often a fragment, an open bracket or the middle of a docstring, whose tokens stop there."""
    found: list[tokenize.TokenInfo] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(line.strip() + "\n").readline):
            found.append(token)  # noqa: PERF402 -- one at a time: what was read before a TokenError is kept
    except tokenize.TokenError, SyntaxError:
        pass
    return found


def words(line: str) -> list[str]:
    """The line's names, numbers and operators in order, as written: `except :  # all` is `["except", ":"]`. No
    comment and no string is among them, so a word in either is not code."""
    return [token.string for token in tokens(line) if token.type in (tokenize.NAME, tokenize.NUMBER, tokenize.OP)]


def calls(line: str, *names: str) -> bool:
    """Whether `line` calls a function one of `names` names, each as the call is written and `*` for anything.
    `print` is `print(x)`: never `fingerprint(x)`, a comment, a string, the definition `def print(` or the method
    `out.print(x)`, which is `*.print`. `pdb.set_trace` is that dotted name; `*.execute` is a method of that name on
    anything."""
    if not any(_last_word(name) in line for name in names):  # the cheap question first
        return False
    code = [token.string if token.type in (tokenize.NAME, tokenize.OP) else "" for token in tokens(line)]
    return any(fnmatchcase(called, name) for called in _called(code) for name in names)


def comment_of(line: str) -> str:
    """The comment `line` ends with, its `#` included; empty where it has none. A `#` inside a string is no
    comment."""
    if "#" not in line:
        return ""
    return next((token.string for token in tokens(line) if token.type == tokenize.COMMENT), "")


#: The widest line a person writes: wider is generated, a minified bundle or data, where a name says nothing of who
#: chose its value, so every value there is weighed as a machine's.
WRITTEN_MAX_CHARS = 1_000
#: What a password of words may hold and a form's message does not: a digit, `@` or `$` beside a letter, as one that
#: stands for a letter is, `Tr0ub4dor`, or a number of four digits, as a year is. Measured: 98% of the messages that
#: Django, Django REST framework and WTForms hold in twenty languages have neither, and 895 of the 896 about a password,
#: a required field or a length.
_NO_MESSAGE = re.compile(r"[^\W\d_][\d@$]|[\d@$][^\W\d_]|\d{4}")
#: The name a value is given to, the last before it, and the quote that closes that name where it stands in quotes:
#: `errors["password"] = "`, `os.getenv("PWD", default="`, `os.getenv("PWD") or "`. Whole, as `DB_PWD` is not `PWD`.
_GIVEN_TO = re.compile(
    r"""(?<![\w.-])([\w.-]++)(["']?)[^\w"']*+(?:(?:or|default)\b[^\w"']*+)?(?:[bfru]{0,2}["'])?\Z""", re.IGNORECASE
)


def no_password(value: str, line: str) -> bool:
    """Whether `value`, as `line` gives it to a name that says a password, is none a person chose: a form's message,
    words that open with a capital behind a name in quotes, `errors["password"] = "This field is required"`, or a path
    under the shell's own `PWD`. Read by review, and reproduced: each was a blocker. Measured over 13,037 files, public
    applications and installed packages: 44 values of words stood behind a password's name in quotes, the 31 that open
    with a capital each a message, and 10 of the others a password, as Google writes one for an app, `abcd efgh ijkl
    mnop`. Read by the next review: words that open with a capital, asked nothing more, let go a random password that
    holds a blank. A generated line is not read: searched once a value, it took the square."""
    message = value[:1].isupper() and " " in value.strip() and not _NO_MESSAGE.search(value)
    if len(line) > WRITTEN_MAX_CHARS or not (message or value.startswith("/")):
        return False
    before, held, _after = line.partition(value)
    if not held or (given := _GIVEN_TO.search(before)) is None:
        return False
    name, closed = given.groups()
    return bool(closed) if message else name in ("PWD", "OLDPWD")


@functools.cache
def _last_word(name: str) -> str:
    """`pdb.set_trace` -> `set_trace`, `*.assert*` -> `assert`: what a line must hold to call the name at all. Cached:
    a rule asks for the same few names on every added line."""
    return re.split(r"[*?\[]", name.rpartition(".")[2], maxsplit=1)[0]


def _called(code: list[str]) -> Iterator[str]:
    """The name of each call among a line's tokens, dotted as written: `print`, `pdb.set_trace`, and `.get` for a
    method of something with no name (`client().get(`). `code` holds each name and operator, and an empty word where
    a string or a number stood, so nothing is read across one. A `def` or a `class` defines and calls nothing, and a
    keyword before a bracket (`if (`, `return (`) is no call."""
    for index, word in enumerate(code):
        if word != "(" or index == 0 or not _is_name(code[index - 1]):
            continue
        start = index - 1
        while start >= 2 and code[start - 1] == "." and _is_name(code[start - 2]):
            start -= 2
        before = code[start - 1] if start else ""
        if before in ("def", "class"):
            continue
        yield ("." if before == "." else "") + "".join(code[start:index])


def _is_name(word: str) -> bool:
    return word.isidentifier() and not keyword.iskeyword(word)
