"""Azure DevOps as the front end reads and writes it, with no call made here: a pull request's address, a finding's
links, the comment drafted from a finding, and the thread it is posted as. `azure_client.py` makes the calls.

Every part of a link comes from the address the person pasted, the report's own commit and the diff's own path, each
encoded once: no text a model wrote goes into a URL. The login's token is sent to the hosts this file reads and to no
other, so an address on any other host is refused here, before a token is asked for."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

from adk_review.collect.git import OBJECT_ID
from adk_review.core.text import as_words, fence
from adk_review.core.verdict import fix_parts
from adk_review.deliver.report import prose

from .findings import FindingRow

#: Azure DevOps Services' host, and its older one with the organization as its first label.
_HOST = "dev.azure.com"
_OLD_HOST = re.compile(r"[a-z0-9][a-z0-9-]*\.visualstudio\.com")
#: A pull request's number as its address spells it: ASCII digits, since `str.isdigit` takes any script's.
_NUMBER = re.compile(r"[1-9][0-9]{0,9}")

#: A comment's last line, which finds it again: the check and the finding's identity across reviews. Plain words and
#: no HTML, which Azure DevOps renders in wiki pages alone; read wherever it stands in a comment, since the person
#: may frame it as they like.
MARK = re.compile(r"adk-review, [\w.-]+, finding ([0-9a-f]{16})")
#: A fence opens a code block in a comment, and closes the one it stands in.
_FENCE = "```"
#: What opens a block the pull request's author applies with one click: it replaces the lines its comment stands on.
SUGGESTION = f"{_FENCE}suggestion"
_NOT_ONE = (
    "This is not a pull request's address. "
    "Paste one like https://dev.azure.com/<organization>/<project>/_git/<repository>/pullrequest/<number>."
)
_SERVER = " Azure DevOps Server is not read yet."


def _quoted(name: str) -> str:
    """One part of an address, encoded once and whole: a `/`, a `#` or a `&` in it opens no other part."""
    return quote(name, safe="")


@dataclass(frozen=True)
class PullRequest:
    """A pull request of Azure DevOps Services, as its address names it: each name decoded, and encoded once where an
    address is built from it."""

    #: The organization's root: `https://dev.azure.com/contoso`, or `https://contoso.visualstudio.com`.
    origin: str
    project: str
    repository: str
    number: int

    @property
    def repository_web(self) -> str:
        """The repository's page."""
        return f"{self.origin}/{_quoted(self.project)}/_git/{_quoted(self.repository)}"

    @property
    def web(self) -> str:
        """The pull request's page: what the state keeps, never the text a person pasted."""
        return f"{self.repository_web}/pullrequest/{self.number}"

    def project_api(self, *tail: str) -> str:
        """The REST address of what `tail` names under the pull request's project, with no query: its work items."""
        return "/".join((self.origin, _quoted(self.project), "_apis", *tail))

    def api(self, *tail: str) -> str:
        """The REST address of the pull request, or of what `tail` names under it, with no query."""
        parts = (self.origin, _quoted(self.project), "_apis/git/repositories", _quoted(self.repository))
        return "/".join((*parts, "pullRequests", str(self.number), *tail))

    def names(self) -> tuple[str, str, str]:
        """Its organization, project and repository, as `remote_names` reads a clone's address: in lower case, since
        Azure DevOps reads names whatever their case."""
        host = urlsplit(self.origin).hostname or ""
        organization = host.split(".")[0] if _OLD_HOST.fullmatch(host) else self.origin.rstrip("/").rpartition("/")[2]
        return unquote(organization).lower(), self.project.lower(), self.repository.lower()


#: A clone's address over SSH, as Azure DevOps writes it: `git@ssh.dev.azure.com:v3/org/project/repo`, its older host
#: `org@vs-ssh.visualstudio.com`, and the same as a URL, `ssh://git@ssh.dev.azure.com/v3/org/project/repo`.
_SSH = re.compile(
    r"(?:ssh://)?[^@/\s]+@(?:ssh\.dev\.azure\.com|vs-ssh\.visualstudio\.com)(?::\d+)?[:/]v3/([^/]+)/([^/]+)/([^/]+?)/?",
    re.IGNORECASE,
)


def remote_names(url: str, *, folded: bool = True) -> tuple[str, str, str] | None:
    """The organization, project and repository a clone's address names, in lower case, or None for an address of no
    Azure DevOps repository: what a remote is matched to a pull request by, with no call made. A project of the
    repository's own name may be left out of an address over HTTPS, as Azure DevOps leaves it out. Not `folded`, each
    as the address spells it, what a call names."""
    text = url.strip()
    if (ssh := _SSH.fullmatch(text)) is not None:
        organization, project, repository = (unquote(name) for name in ssh.groups())
    else:
        try:
            parts = urlsplit(text)
        except ValueError:
            return None
        host = (parts.hostname or "").lower()
        names = [unquote(name) for name in parts.path.strip("/").split("/")]
        if parts.scheme.lower() != "https" or "_git" not in [name.lower() for name in names]:
            return None
        at = [name.lower() for name in names].index("_git")
        before, after = names[:at], names[at + 1 :]
        if host == _HOST and before:
            organization, before = before[0], before[1:]
        elif _OLD_HOST.fullmatch(host):
            organization = host.split(".")[0]
            before = before[1:] if before and before[0].lower() == "defaultcollection" else before
        else:
            return None
        if len(after) == 2 and after[0].lower() in ("_optimized", "_full"):  # a clone of limited refs, or all of them
            after = after[1:]
        if len(after) != 1 or len(before) > 1:
            return None
        repository = after[0]
        project = before[0] if before else _bare(repository)
    names = (organization, project, _bare(repository))
    return (names[0].lower(), names[1].lower(), names[2].lower()) if folded else names


def parse_pr_url(text: str) -> PullRequest:
    """The pull request a pasted address names, or a `ValueError` whose text says what to paste. The refusal never
    repeats the paste: a clone's address can hold a token before its host."""
    try:
        parts = urlsplit(text.strip())
        plain = parts.scheme == "https" and parts.username is None and parts.password is None and parts.port is None
    except ValueError:  # a port that is no number, a bracket that closes nothing
        raise ValueError(_NOT_ONE) from None
    host = (parts.hostname or "").lower()
    names = [unquote(part) for part in parts.path.strip("/").split("/")]
    marks = [index for index, name in enumerate(names) if name.lower() == "_git"]
    ours = host == _HOST or _OLD_HOST.fullmatch(host) is not None
    if not plain or not ours or len(marks) != 1 or any(_no_name(name) for name in names):
        raise ValueError(_NOT_ONE + (_SERVER if plain and not ours and marks else ""))
    before, after = names[: marks[0]], names[marks[0] + 1 :]
    if len(after) != 3 or after[1].lower() != "pullrequest" or not _NUMBER.fullmatch(after[2]):
        raise ValueError(_NOT_ONE)
    if host == _HOST:
        if not before:
            raise ValueError(_NOT_ONE)
        origin, before = f"https://{_HOST}/{_quoted(before[0])}", before[1:]
    else:
        origin = f"https://{host}"
        before = before[1:] if before and before[0].lower() == "defaultcollection" else before
    if len(before) > 1:
        raise ValueError(_NOT_ONE)
    return PullRequest(origin, before[0] if before else after[0], after[0], int(after[2]))


def _bare(repository: str) -> str:
    """A repository's name without the `.git` a clone's address may end it with, in any case."""
    return repository[:-4] if repository.lower().endswith(".git") else repository


@dataclass(frozen=True)
class Listed:
    """One active pull request a project lists: the pull request, its title and author as people wrote them, when it
    was made, and whether it is a draft."""

    pr: PullRequest
    title: str
    author: str
    created: str
    draft: bool


def _no_name(name: str) -> bool:
    """Whether a part of an address's path is none Azure DevOps gives a project or a repository."""
    return name in ("", ".", "..") or "/" in name or "\\" in name or not name.isprintable()


def line_link(pr: PullRequest, commit: str, path: str, span: tuple[int, int] | None = None) -> str:
    """The repository's file view at `commit` with lines `span`, first and last, chosen whole: the range ends where
    the next line starts, as the page's own links end one. With no span, the file whole: what a finding that names no
    line opens, where the person chooses it. The commit is pinned, since a branch moves with its next push, and its
    lines with it."""
    if not OBJECT_ID.fullmatch(commit):
        raise ValueError("no link: a commit is 40 or 64 hex digits")
    lines = "" if span is None else f"{_lines(*span)}&"
    return f"{pr.repository_web}?path={_path(path)}&version=GC{commit}&{lines}_a=contents"


def files_link(pr: PullRequest, path: str, span: tuple[int, int] | None = None) -> str:
    """The pull request's Files tab at `path`, scrolled to lines `span`, first and last, chosen whole on the new side,
    `type=2`, where a span is given. Asked by the owner: the tab opened at the file's top, and a big file hid the
    finding. Microsoft documents no parameter of that page: these are the ones its own copied links carry, measured
    in public pull requests from 2023 to 2026, the range ending where the next line starts, as `line_link`'s does."""
    link = f"{pr.web}?_a=files&path={_path(path)}"
    return link if span is None else f"{link}&{_lines(*span)}&type=2&lineStyle=plain"


def _lines(first: int, last: int) -> str:
    """Lines `first` to `last` chosen whole, as the pages' own copied links choose them: the range ends where the next
    line starts."""
    return f"line={first}&lineEnd={last + 1}&lineStartColumn=1&lineEndColumn=1"


def thread_link(pr: PullRequest, thread: int) -> str:
    """The pull request's page at one comment thread."""
    return f"{pr.web}?discussionId={thread}"


def rooted(path: str) -> str:
    """A repository's path as Azure DevOps names a file: from the root, with its `/`. One spelling for a link, a
    thread's place and the change it is looked up by, which must be the same file."""
    return "/" + path.lstrip("/")


def _path(path: str) -> str:
    """A repository's path as these pages take it: from the root, encoded whole."""
    return _quoted(rooted(path))


def mark(row: FindingRow) -> str:
    """The line that says a tool drafted the comment and finds it again, or nothing where `row` holds no identity
    `marked` could read back."""
    line = f"*adk-review, {row.check}, finding {row.fingerprint}*"
    return line if MARK.fullmatch(line[1:-1]) else ""


def marked(text: str) -> str | None:
    """The finding a comment's text is marked with, by its fingerprint, or None."""
    found = MARK.search(text)
    return found.group(1) if found else None


def posted_as(threads: Sequence[tuple[int, Sequence[str]]], fingerprint: str, text: str = "") -> int | None:
    """The thread that is this finding's already, among a pull request's live `threads`, each its number and its
    comments' words: one whose comment carries the finding's mark, anyone's, since a teammate's post of it is a
    duplicate too, or one that opens with the very words of `text`. Read by review: the person may take the mark
    out, and a post that arrived with no answer was then posted again. A reply that says the same is no thread of
    its own."""
    words = text.strip()
    for number, said in threads:
        marks = fingerprint and any(marked(one) == fingerprint for one in said)
        if marks or (words and said and said[0].strip() == words):
            return number
    return None


def suggests(row: FindingRow) -> bool:
    """Whether `row`'s corrected code is drafted as a `suggestion` block, which the author applies with one click:
    where the report says the code can stand on the finding's lines. Only the report knows: whether the change added
    each line, whether the quote holds a deleted one, and whether its own safety rules left the code the model's.
    Read by three reviews: guessed here from what the code looked like, each guess had a case it missed. A fence in
    the code would close the block early, which is this file's own to know. A finding on no line offers none: a
    comment on a whole file replaces no line, whatever a report edited by hand says."""
    return row.suggestable and not row.sample and row.span() is not None and _FENCE not in row.code


def suggestion_note(row: FindingRow) -> str:
    """What the editor says of the draft as it opened: that it holds a suggestion block, or why its code is only to
    read, where the screen knows why; nothing where the finding holds no code. Read by an outside audit: the draft fell
    back to code to read with no word why. Read by review: said as the draft opened, since an edit can change it, and
    never that the report refused, since a report older than the field says nothing."""
    if not row.code.strip():
        return ""
    if suggests(row):
        return "As drafted, the comment holds a suggestion block."
    if _FENCE in row.code:
        return "As drafted, its code is to read: a ``` fence in it would end a suggestion block early."
    if row.sample:
        return "As drafted, its code is an outline to read: fill in each `...` before you use it."
    if row.already_held:
        return "As drafted, its code is to read: the branch may already hold it."
    return "As drafted, its code is to read: the report does not offer it as a one-click suggestion."


def draft(row: FindingRow) -> str:
    """The comment drafted from `row`'s own fields, for the person to edit: its severity and title, its reason, what
    to change, its corrected code, and its mark. Each line of prose is the reviewer's `prose`, so `@name`, `#12` and
    `!7` notify no one and link nothing. The code is drawn as the report holds it and never changed here: "Apply
    changes" writes it into the file."""
    parts = [f"**{prose(row.severity)}**: {prose(row.title) or prose(row.check)}"]
    if why := prose(row.why):
        parts.append(why)
    if fix := _suggested_fix(row.suggestion):
        parts.append(fix)
    if row.code.strip():  # a blank line that opens the code is the code's own: only what trails it goes
        parts.append(_block(row.code.rstrip("\n"), applies=suggests(row), sample=row.sample))
    if sign := mark(row):
        parts.append(sign)
    return "\n\n".join(parts)


def _suggested_fix(change: str) -> str:
    """The suggested fix as the draft holds it: its words after the label, each `prose`'s, and each piece of its code a
    fenced block naming its language, the fence longer than any backticks inside, which the pull request renders as
    code. Reported by the owner: an example's Python was one line of the sentence, in the draft and so in the post.
    Nothing where it says nothing."""
    blocks = ["Suggested fix:"]
    for part in fix_parts(change, python=False):  # the reviewer found the Python, and fenced it
        if part.code:
            ticks = fence(part.text)
            blocks.append(f"{ticks}{part.language}\n{part.text}\n{ticks}")
        elif not (words := prose(part.text)):
            continue
        elif len(blocks) == 1:
            blocks[0] += f" {words}"
        else:
            blocks.append(as_words(words))  # read by review: a model's `## Verdict` after a block opened a heading
    return "\n\n".join(blocks) if blocks != ["Suggested fix:"] else ""


def _block(code: str, *, applies: bool, sample: bool = False) -> str:
    """`code` as a block of a comment: one the author can apply, one to read, or, where it holds a fence itself,
    indented, which needs none. An outline is named as one."""
    if applies:
        return f"{SUGGESTION}\n{code}\n{_FENCE}"
    label = "Outline, not code to apply:" if sample else "Corrected code:"
    if _FENCE in code:
        return f"{label}\n\n" + "\n".join(f"    {line}" for line in code.split("\n"))
    return f"{label}\n\n{_FENCE}\n{code}\n{_FENCE}"


@dataclass(frozen=True)
class Place:
    """Where a comment goes: lines `first` to `last` of `path`, on the new side, and the last line's own text, which
    alone says where the place ends. With no line, `first` 0, the whole file: where a finding names no line and the
    person chose its file."""

    path: str
    first: int = 0
    last: int = 0
    last_line: str = ""


def thread_payload(text: str, place: Place, iteration: int, change: int) -> dict:
    """One comment as the thread it is posted as, at `place`, in the shape Microsoft's own sample sends. The place
    covers its lines whole: it ends one past the last line's last character, counted in UTF-16 units as Azure DevOps
    counts. A place that ends where it starts is empty, and "Apply changes" then puts a suggestion before the line
    and keeps the old one. Both sides of the iteration context name `iteration`: the change since the branches'
    common commit, which is what the review read."""
    end = len(place.last_line.removesuffix("\r").encode("utf-16-le")) // 2 + 1
    # The whole file, no position: the shape Azure DevOps answers for a thread on a file with no line, which
    # Microsoft's reference shows no sample of.
    lines = place.first >= 1
    return {
        "comments": [{"parentCommentId": 0, "content": text, "commentType": 1}],
        "status": 1,
        "threadContext": {
            "filePath": rooted(place.path),
            "leftFileStart": None,
            "leftFileEnd": None,
            "rightFileStart": {"line": place.first, "offset": 1} if lines else None,
            "rightFileEnd": {"line": place.last, "offset": end} if lines else None,
        },
        "pullRequestThreadContext": {
            "changeTrackingId": change,
            "iterationContext": {"firstComparingIteration": iteration, "secondComparingIteration": iteration},
        },
    }
