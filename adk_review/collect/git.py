"""Read-only git, gathered without a model.

Git runs as an argv list with a timeout, never through a shell, only with
verbs that read, decoded as UTF-8. `preflight` and `collect_evidence` answer
as envelopes, for the driver and the tools; the helpers between them return
bare values, for code. `collect_evidence` runs the same calls in plain Python
so the driver can gather everything the rules and the guidelines read
before any model is called, the `Evidence` that `core/evidence.py` spells;
what is decided from the diffs alone is `change.py`'s, and what a push sends,
commit by commit, `history.py`'s. Nothing here knows ADK: the model-facing
tools that wrap these live in `judge/tools.py`.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import os
import re
import shutil
import string
import subprocess
import tempfile
import tomllib
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Generator, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, NoReturn

from ..core.blast import Radius
from ..core.evidence import LINK_UNREAD, Entry, Evidence, Failure, unreleased
from ..core.paths import Links, UnfollowedError, in_review, in_scope, matches
from ..core.rules import PYTHON_SUFFIXES, Tree, is_python_text
from ..core.secrets import holds_private_key
from ..core.text import lines_of, without_bom
from .change import (
    BINARY_UNREAD,
    KEY_UNREAD,
    POINTER_UNREAD,
    lfs_pointer,
    no_change,
    pastable,
    pointer_text,
    radius,
    shown_to_guidelines,
    touched_names,
    widens,
)
from .diff import (
    BINARY,
    DIFF_CAP_CHARS,
    LINK_MODE,
    SUBMODULE_MODE,
    WIDEN_CAP_CHARS,
    headers,
    hunk_lines,
    kept_lines,
    readable,
    unguessed,
)

GIT_TIMEOUT_S = 30
#: The tree the blast radius reads is bounded, and what is not read is counted: over a partial tree a count is a
#: floor, and says so. Measured at 80 to 142 ms a megabyte to parse and resolve (ADK's 6.3 MB, LiteLLM's 32.3);
#: a file cap alone let a branch of 5,000 one-megabyte files in. The largest real file seen was 0.8 MB.
MAX_TREE_BYTES = 20_000_000
MAX_FILE_BYTES = 1_000_000
#: Git reads a file as binary where a NUL lies in its first 8,000 bytes, and the rules read a link's target so too.
BINARY_BYTES = 8_000
#: The tree of no files, by the repository's hash: git knows it without storing it. A whole-project review diffs the
#: head against it, so every file reads as added and goes through the rules, the guidelines and grounding as a change
#: does.
EMPTY_TREE = {
    "sha1": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    "sha256": "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
}


class GitError(Exception):
    """git could not answer: a reason to name, never an empty answer to read."""


#: What a glob pathspec reads as a pattern, each escaped where a path is only a name.
_GLOB = re.compile(r"[*?[\\]")
#: Settings that change what git prints, what it reads or what it runs, fixed for every call: set through the
#: environment, they outrank every config file, the repository's own included. No attributes file of the person's own
#: config, and no file-system monitor: `core.fsmonitor` names a program git starts beside a diff. Measured,
#: `diff-tree` started the one the reviewed repository's own config named, in the review's environment, keys and all,
#: and `core.fsmonitor=true` started git's own daemon, which wrote into `.git`. And `core.autocrlf`: with the person's
#: config left out it read off, and `diff-tree` diffed a checked-out file its index called up to date in place of its
#: blob, where no conversion would apply; written with CRLF over blobs of LF, as Windows does, every line of it
#: differed. Measured on a branch of 35 modified files: all 35, one of them 248 lines removed and 243 added where it
#: changed 6 and 1. `input` writes no CRLF, and makes git read the blob, as the person's `true` does.
_SETTLED = {
    "core.precomposeUnicode": "false",
    "diff.suppressBlankEmpty": "false",
    "core.attributesFile": os.devnull,
    "core.fsmonitor": "false",
    "core.autocrlf": "input",
}
#: An index no file holds, in a folder no one makes, which a review of commits diffs under: git reads a checked-out
#: file in place of its blob where the index calls it up to date and no conversion it knows would apply, and a filter
#: defined in a person's own config, Git LFS's or git-crypt's, is one the review leaves out. Read by review: a token on
#: disk alone, never in the commit, was reported with that branch checked out and not with another. A missing index git
#: reads as empty. `--staged` reads the person's own index, and git can still read such a file there where the clone's
#: own `.git/info/attributes` turns conversion off: measured, neither an empty work tree nor a missing one kept
#: `diff-index --cached` off it.
NO_INDEX = os.path.join(tempfile.gettempdir(), f"adk-review-no-index-{uuid.uuid4().hex}", "index")


def _environment(
    repo: str, settings: Mapping[str, str] | None = None, away: Mapping[str, str] | None = None
) -> dict[str, str]:
    """git's environment for a review: the caller's with every `GIT_*` variable left out, as git's own test suite
    leaves them out, and then only what a review needs: no config but the repository's own and what is fixed here,
    no attributes file but the clone's own, nothing fetched (a partial clone would fetch what it lacks, into the
    repository), no object replaced, no graft.

    Measured, each before: `GIT_DIR` reviewed another repository under the requested path's name, and git 2.54's
    `GIT_REFERENCE_BACKEND`, which a list of such variables had missed, read another repository's refs;
    `GIT_DIFF_OPTS=-u0` in a shell, or `diff.context=0` in a person's own config, took every context line out of a
    diff, and `*.py -diff` in their attributes file made every Python file binary; a replace ref swapped the key's
    file for a harmless one; macOS's precomposed names found no file committed in NFD; and `suppressBlankEmpty` put
    the key a line early. With a person's own config unread, so is their list of safe directories: the repository
    the operator named is the one this review trusts, as git's command-line scope allows since 2.38. Git speaks in
    the C locale, so its messages read as written: read by review, a German `Fehler:` was no error to `_sha`, and a
    corrupt commit was called missing. One is kept, made absolute: `GIT_INDEX_FILE`, the index git hands a commit hook,
    `git commit -a`'s and `git commit <paths>`' own, which `--staged` reads as the commit holds it, where no review of
    commits reads an index at all. Measured before, the hook read the index as it was before the commit.
    """
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    if inherited := os.environ.get("GIT_INDEX_FILE"):
        env["GIT_INDEX_FILE"] = os.path.abspath(inherited)
    env |= away or {}  # the call's own, `_off_disk`'s: no file on disk read in place of a blob
    env |= {"LC_ALL": "C", "LANGUAGE": ""}
    env |= {"GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1"}
    # A call's own `settings` first, so that none of them can move what is fixed for every call.
    settled = dict(settings or {}) | _SETTLED | {"safe.directory": Path(os.path.realpath(repo)).as_posix()}
    env["GIT_CONFIG_COUNT"] = str(len(settled))
    for at, (key, value) in enumerate(settled.items()):
        env[f"GIT_CONFIG_KEY_{at}"], env[f"GIT_CONFIG_VALUE_{at}"] = key, value
    return env


def on_path(name: str) -> str:
    """`name` by its full path, as PATH finds it, never from the current directory: Windows looks there first, and
    the current directory can be the checkout under review, whose own `git.exe` must never run. Not found, the name
    alone, which is never launched: Windows would look for a bare name in the current directory too."""
    return _found(name, os.environ.get("PATH", ""))


@functools.cache
def _found(name: str, path: str) -> str:
    """Once per PATH: on Windows each lookup tries every PATHEXT. Only PATH's absolute entries are searched: an empty
    entry or a relative one names the current directory. Measured, `PATH=.:…` ran a `git` from the folder the review
    started in."""
    if os.name == "nt":  # read by `shutil.which` there alone: elsewhere a write from a thread races a read of it
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    absolute = os.pathsep.join(entry for entry in path.split(os.pathsep) if os.path.isabs(entry))
    return shutil.which(name, path=absolute) or name


#: Each program the review runs while it runs, git, ruff and pyrefly, and whether the review was stopped.
_RUNNING: set[subprocess.Popen[Any]] = set()
#: A plain flag, since it is set in a signal's handler: a `threading.Event` takes a lock, and reproduced by review, a
#: second SIGTERM inside the first one's handler waited for ever on it.
_STOPPED = False


@contextlib.contextmanager
def started(argv: list[str], **options: Any) -> Generator[subprocess.Popen[Any]]:
    """`argv` started as `subprocess.Popen` starts it with `options`, and held while it runs, for `stop_programs` to
    end: the one way the collector starts a program, which a test holds it to."""
    with subprocess.Popen(argv, **options) as process:
        _RUNNING.add(process)
        if _STOPPED:  # read after the add: a stop between the two finds it held
            process.kill()
        try:
            yield process
        finally:
            _RUNNING.discard(process)


def stop_programs() -> None:
    """Each program the review runs, ended, and each one started after this: a stopped review's own. No signal reaches
    a thread waiting on one, and measured, a SIGTERM while pyrefly read the base's tree in its thread ended the review
    29.5 s later, when pyrefly did."""
    global _STOPPED
    _STOPPED = True
    for process in list(_RUNNING):
        with contextlib.suppress(OSError):  # one that ended already
            process.kill()


def _run(argv: list[str], env: dict[str, str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """One command, bytes in and out, stopped whole past `GIT_TIMEOUT_S`. Git for Windows' `git.exe` runs the real
    git as its child, which holds the output open; `subprocess.run` kills only the first and then, on Windows, reads
    the output to its end, so a git past its timeout hung the review. There the whole tree is stopped first."""
    with started(
        argv, stdin=None if stdin is None else subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
    ) as process:
        try:
            out, err = process.communicate(stdin, timeout=GIT_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            if os.name == "nt":  # the tree, then the output to its end, which Windows reads on threads
                taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
                subprocess.run([taskkill, "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
                process.communicate()
            process.kill()
            raise
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def _git(
    repo: str,
    *args: str,
    strip: bool = True,
    ok: tuple[int, ...] = (0,),
    settings: Mapping[str, str] | None = None,
    away: Mapping[str, str] | None = None,
) -> tuple[int, str]:
    """One read-only git command: an argv list, no shell, a timeout, no fetch, stdout captured, decoded as UTF-8.

    An exit code outside `ok` raises `GitError` with git's own first line, and so does a call past the timeout,
    killed, naming the limit, for the envelope to answer: some answers below are read without their exit
    code, and a failure read as an empty answer would read as nothing there. `ok` names the codes a caller
    reads as an answer: 1 is `rev-parse`'s for a ref that does not exist. `strip` is off for a file's content,
    where the line numbers must survive, and for a folder's path, whose name may end in a space. `settings` are the
    call's own, set as the fixed ones are, through `_environment`, and so is `away`, `_off_disk`'s for a diff.
    """
    done = _git_raw(repo, *args, ok=ok, settings=settings, away=away)
    return done.returncode, _text(done.stdout, strip)


def read_only(repo: str, *args: str, ok: tuple[int, ...] = (0,), strip: bool = True) -> tuple[int, str]:
    """`_git` by a name another package may import, the terminal front end's: one read-only command in `repo`, under a
    review's own environment. Read by review, and reproduced: the front end ran `git status` with a person's own
    environment over every repository under a folder, and the `core.fsmonitor` of one a person was handed started its
    program, where this environment turns that setting off. Ask no `git status` here either: it starts a filter's
    program for an edited file, and no setting turns every filter off. `strip=False` keeps the answer's ends,
    for a file's text read by its line numbers: trimmed, a file's opening blank lines are gone, and each line after
    them answers to a lower number."""
    return _git(repo, *args, ok=ok, strip=strip)


def _text(raw: bytes, strip: bool = True) -> str:
    """git's answer decoded here, never in text mode, which reads a lone `\\r` inside a line as a break, and trimmed of
    ASCII whitespace alone: measured by review, `str.strip` cut a branch's closing U+2028 and read it as another."""
    out = raw.decode("utf-8", "replace")
    return out.strip(string.whitespace) if strip else out


def _git_raw(
    repo: str,
    *args: str,
    stdin: bytes | None = None,
    ok: tuple[int, ...] = (0,),
    settings: Mapping[str, str] | None = None,
    away: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """`_git`'s call with its answer left as bytes, what a batch read counts its sizes in."""
    if (git := on_path("git")) == "git":  # not on PATH: Git for Windows can be installed for Git Bash alone
        raise GitError(f"git {_verb(args)} could not start: install git with its folder on PATH")
    try:
        done = _run([git, "-C", repo, *args], _environment(repo, settings, away), stdin)
    except subprocess.TimeoutExpired:
        raise GitError(f"git {_verb(args)} did not answer within {GIT_TIMEOUT_S} s") from None
    except OSError as exc:  # found, and still could not start: no permission to run it, say
        raise GitError(f"git {_verb(args)} could not start: {exc.strerror or exc}") from None
    if done.returncode not in ok:
        said = done.stderr.decode("utf-8", "replace")
        # git's advice (`hint: ...`) comes before the error at times, and is never the reason.
        lines = [line.strip() for line in said.splitlines() if line.strip() and not line.startswith("hint:")]
        why = lines[0] if lines else f"exit {done.returncode}"
        if why.startswith("unknown option: --attr-source"):  # git before 2.41, which every diff of a review needs
            why = "this git is older than 2.41. Install git 2.41 or later"
        raise GitError(f"git {_verb(args)} failed: {why}")
    return done


def _verb(args: tuple[str, ...]) -> str:
    """The git command a call runs, past git's own options before it (`--attr-source`): what an error names."""
    return next((arg for arg in args if not arg.startswith("-")), "")


#: What no branch's name can be, as `git check-ref-format` reads one: starting with `-`, `^`, `.` or `/`, ending with
#: `/`, `.` or `.lock`, holding `..`, `//`, `/.`, a space, a control character, `*`, `?`, `[` or `\\`.
_NO_NAME = re.compile(r"^[-^./]|\.\.|//|/\.|\.lock(?:/|$)|[/.]$|[\x00-\x20\x7f*?\[\\]")
#: What follows a ref's name in a revision of it: `main~1`, `main^`, `main:path`, `main@{1}`.
REVISION_MARKS = ("~", "^", ":", "@{")


def _revision(name: str) -> tuple[str, str]:
    """A name cut at its first revision mark, `main~1` into the ref `main` and the walk `~1`, the walk "" for none."""
    cut = min((name.index(mark) for mark in REVISION_MARKS if mark in name), default=len(name))
    return name[:cut], name[cut:]


#: An object's id as git prints one, SHA-1's or SHA-256's: what `_sha` keeps, and the hook shortens.
OBJECT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _sha(repo: str, ref: str, kind: str = "commit") -> str | None:
    """The commit a ref names, or the object of another `kind`, or None. A user's ref reaches git as a revision here and
    in `_branch`, each after `--end-of-options`, and elsewhere only inside a pattern a `refs/` or `--disambiguate=`
    leads: a ref spelled `-x` must be a ref, never a flag. `^{commit}` names the commit an annotated tag tags, never
    the tag itself; `^{tag}` names a tag object, and nothing for a branch or a commit."""
    # A miss, quiet, says nothing, at exit 1, or 128 for a revision git cannot follow as `main@{9}` past its reflog; a
    # corrupt object says so at either, and is an error, a peel's "expected tag type" an answer. Read by review: a
    # corrupt commit, read directly or walked through as `main~1`, was called a branch that does not exist.
    args = ("rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{{kind}}}")
    done = _git_raw(repo, *args, ok=(0, 1, 128))
    said = done.stderr.decode("utf-8", "replace").splitlines()
    if done.returncode and (
        failed := [line for line in said if line.startswith(("error:", "fatal:")) and "expected" not in line]
    ):
        raise GitError(f"git rev-parse failed: {failed[0]}")
    out = _text(done.stdout)
    return out if done.returncode == 0 and OBJECT_ID.fullmatch(out) else None  # read by review: `^main` as `^<sha>`


def _namesakes(repo: str, ref: str) -> list[str]:
    """Every full ref a name could mean, however it is spelled after (`main~0` still names `main`), and, when one has
    the name and it is hex, every object it abbreviates. Git prefers a tag to a branch, and a ref to an abbreviated
    object, and `--quiet` hides its warning: a fork's tag once made the base the head. More than one is refused,
    never resolved; but a full name that is a ref is that ref alone, git's first reading, which no tag can take."""
    name = _revision(ref)[0]
    # A full name is git's first reading, itself, where it names a ref; only a name under `refs/`, all `for-each-ref`
    # lists: read by review, `-x` reached git as a flag.
    means = [
        *([name] if name.startswith("refs/") else []),
        f"refs/{name}",
        f"refs/tags/{name}",
        f"refs/heads/{name}",
        f"refs/remotes/{name}",
        f"refs/remotes/{name}/HEAD",
    ]
    # Broken at "\n" alone: a ref's name may hold U+2028, which `splitlines` breaks at.
    _, out = _git(repo, "for-each-ref", "--format=%(refname)", *means)
    found = [full for full in lines_of(out) if full in means]
    if name in found:  # read by review: a fork's tag named `refs/heads/x` refused the hand-off's own `refs/heads/x`
        return [name]
    if found and 4 <= len(name) <= 40 and all(c in "0123456789abcdef" for c in name):
        _, objects = _git(repo, "rev-parse", f"--disambiguate={name}")  # a tag named as a short sha shadowed it
        found += [f"the object {sha[:12]}" for sha in objects.split()]
    return found


def same_folder(one: str, other: str) -> bool:
    """Whether two paths name one folder however each is spelled: a letter's case on a file system that ignores it, a
    link, a Windows short name. Measured: compared as strings, a repository typed in another case was refused."""
    try:
        return os.path.samefile(one, other)
    except OSError:  # a folder this process cannot read is no match
        return False


class _ScopeError(Exception):
    """A scope `preflight` refuses, and why: answered as the error envelope a `GitError` is, from one place."""


class _UnrelatedError(_ScopeError):
    """Two branches with no history in common. Its envelope is marked `rescope`, for the command to name the flags that
    rescope the review: the flags are the command's, and chat's tool, which takes none, answers without the mark."""


def _missing(root: str, repo: str, label: str, flag: str, name: str) -> NoReturn:
    """Refuse `name`, which names nothing in the repository, with the way to it: its remote copy where a fetch brought
    one, else the fetch that brings one. Asked by the owner: a branch on the remote read as no branch at all. The review
    fetches nothing, since it writes nothing into the repository and opens no connection: each command is the person's
    to run there, printed only where every name in it is plain. Only a copy git reads is offered, and a fetch only for
    a branch's name, `dev`, or a remote's branch, `origin/dev`: any other spelling is told to name one git lists. Read
    by review, round after round: each guess at another spelling, a full name, a tag's or a remote's own name, gave
    advice that brought nothing."""
    # A name no ref can have, as `git check-ref-format` reads one: read by review, `^main`, `-x`, `main..later`, `feat/`
    # and `x.lock` were told to fetch them.
    if _NO_NAME.search(name):
        raise _ScopeError(f"{label} {name!r} is no branch name. Name one that git branch lists")
    _, listed = _git(root, "remote")
    remotes = lines_of(listed)
    said = f"{label} {name!r} does not exist in {repo}"
    # A revision of a ref the repository holds walks past its history, and no remote's copy is it; of one only a remote
    # holds, as a pipeline's clone holds `origin/main`, the copy is offered where git reads it. Read by review: `main~1`
    # lost its copy's hint, and `origin/main~5` was offered past the remote's history.
    ref, suffix = _revision(name)
    held = bool(suffix) and bool(_sha(root, ref))
    copies = [] if held else [f"{r}/{name}" for r in remotes if _resolves(root, f"refs/remotes/{r}/{name}")]
    if copies:
        remote = copies[0].removesuffix(f"/{name}")
        if len(copies) == 1 and not suffix and pastable(name, remote):
            raise _ScopeError(
                f"{said}. Its remote copy {copies[0]!r} does. Fetch it fresh there: git fetch {remote} {name}. "
                f"Then pass {flag} {copies[0]}"
            )
        raise _ScopeError(
            f"{said}. Its remote copy {' or '.join(map(repr, copies))} does. "
            f"Pass {flag} with {'it' if len(copies) == 1 else 'one'}"
        )
    if suffix:
        raise _ScopeError(f"{said}. Name a commit it holds, or a branch git branch lists")
    if name.startswith(("refs/", "heads/", "tags/", "remotes/")) or name in remotes:
        raise _ScopeError(f"{said}. Name one that git branch -a lists")
    # A remote's branch is fetched from that remote, the longest remote first. Read by review: `origin/dev` was told
    # to pass `origin/origin/dev`, and `alice/fix`, with a remote `alice`, to fetch `fix`, where `origin/alice/fix`
    # held it.
    if owner := next((r for r in sorted(remotes, key=len, reverse=True) if name.startswith(f"{r}/")), None):
        name, remotes = name.removeprefix(f"{owner}/"), [owner]
    if len(remotes) == 1 and pastable(name, remotes[0]):
        raise _ScopeError(
            f"{said}, nor as a remote branch fetched there. Fetch it there: git fetch {remotes[0]} {name}. "
            f"Then pass {flag} {remotes[0]}/{name}"
        )
    if remotes:
        raise _ScopeError(f"{said}, nor as a remote branch fetched there. Fetch every remote there: git fetch --all")
    raise _ScopeError(f"{said}. Name one that git branch lists")


def _resolves(root: str, revision: str) -> bool:
    """Whether `revision` names a commit, for advice alone: a copy git cannot read is never offered. Read by review:
    `origin/main~5` was offered past the remote's history, and `main@{9}` past its reflog."""
    try:
        return bool(_sha(root, revision))
    except GitError:
        return False


def _refused(repo: str, root: str) -> None:
    """`_ScopeError` where `repo` is no repository to review: no `.git` in it, or a `.git` that is no repository's top.
    Measured: a `.git` that is no repository, an empty folder say, sent git to the repository around it, and a review
    read the outer repository's commits under the inner folder's name. Raises `GitError` as `_git` does."""
    if not os.path.exists(root):
        raise _ScopeError(f"{repo} does not exist. Give the path of a git repository")
    if not is_repository(root):
        raise _ScopeError(f"{repo} is not a git repository (no .git directory). Give the folder that holds .git")
    top = _git(root, "rev-parse", "--show-toplevel", strip=False)[1].removesuffix("\n")
    if not same_folder(top, root):
        raise _ScopeError(f"{repo} is no repository's top: git answers for {top}. Check {os.path.join(repo, '.git')}")


def _empty_tree(root: str) -> str:
    """The empty tree's id in the repository's own hash: what a whole project, or a first commit's index, is read
    against."""
    _, form = _git(root, "rev-parse", "--show-object-format")
    return EMPTY_TREE[form]


def preflight(repo: str, base: str | None, head: str) -> dict:
    """The scope of a review — the repository, both shas and their merge base — or an error envelope. With no base,
    the whole project at the head: the empty tree stands for the base and the merge base, and a shallow clone
    serves, since no merge base is looked for; so does one whose base is one of the head's own commits."""
    root = os.path.expanduser(repo)  # not Path.expanduser, which raises on a `~name` this machine does not know
    try:
        _refused(repo, root)
        base_ref, head_ref = _full_ref(root, "base branch", base), _full_ref(root, "head branch", head)
        base_sha = "" if base is None else _sha(root, base) or _missing(root, repo, "base branch", "--base", base)
        head_sha = _sha(root, head) or _missing(root, repo, "head branch", "--head", head)
        branch = (
            "" if head == head_sha else _branch(root, head, head_ref)
        )  # a sha, as the hook and CI name one, is no branch
        # From here on git only sees commit hashes, which cannot be mistaken for options.
        if base is None:
            base_sha = merge_base = _empty_tree(root)
            span = head_sha
        else:
            merge_base = _merge_base(repo, root, (base, base_sha), (head, head_sha))
            span = f"{merge_base}..{head_sha}"
        _, ahead = _git(root, "rev-list", "--count", span)
    except _UnrelatedError as exc:
        return {"status": "error", "error_message": str(exc), "rescope": True}
    except (GitError, _ScopeError) as exc:
        return {"status": "error", "error_message": str(exc)}
    return {
        "status": "success",
        "repo": root,
        "base": base or "",
        "base_sha": base_sha,
        "head": head,
        "head_sha": head_sha,
        "merge_base": merge_base,
        "commits_ahead": int(ahead),
        "base_ref": base_ref,
        "head_ref": head_ref,
        "branch": branch,
    }


def _branch(root: str, head: str, head_ref: str) -> str:
    """The local branch `head` names as itself, in full, or "", which a commit moves: `HEAD` on it, `heads/x` and
    `refs/heads/x` name one; `x~1`, a range, a sha, a tag, a remote's branch and a detached `HEAD` name none. Git's own
    answer, where `head_ref` is the ref a name resolved through: read by review, `feature~1` resolved through
    `feature`. In full, since a tag named `x` makes `x` ambiguous and leaves `refs/heads/x` whole. A name given in
    full is the ref it resolved through, `head_ref`, as `_namesakes` reads it: read by review, git, asked, called
    `refs/heads/x` ambiguous where a fork's tag took its name, and named none."""
    if head == head_ref:
        return head if head.startswith("refs/heads/") else ""
    code, full = _git(
        root, "rev-parse", "--verify", "--quiet", "--symbolic-full-name", "--end-of-options", head, ok=(0, 1)
    )
    return full if code == 0 and full.startswith("refs/heads/") else ""  # a range prints its ends, at exit 1


def _full_ref(root: str, label: str, ref: str | None) -> str:
    """The one full ref `ref` resolved through, "" where it names none, so a report names a tag; `_ScopeError` where
    the name could mean more than one."""
    names = _namesakes(root, ref) if ref is not None else []
    if len(names) > 1:
        raise _ScopeError(f"{label} {ref!r} is ambiguous: {' and '.join(names)}. Name one in full")
    return names[0] if names else ""


def _merge_base(repo: str, root: str, base: tuple[str, str], head: tuple[str, str]) -> str:
    """The merge base of `base` and `head`, each `(name, sha)`; `_ScopeError` where none can be trusted."""
    (base_name, base_sha), (head_name, head_sha) = base, head
    # Cut at a depth, as CI checks out, a clone can name the wrong merge base, unless the base is one of the head's own
    # commits: then it is the merge base, whatever lies past the cut. Measured by review: every push from a shallow
    # clone was stopped, its base always one of the head's commits.
    if (
        _git(root, "rev-parse", "--is-shallow-repository")[1] == "true"
        and _git(root, "merge-base", "--is-ancestor", base_sha, head_sha, ok=(0, 1))[0] != 0
    ):
        # The next step for a person and for a pipeline, each pipeline's own key as README's recipes name it.
        how = (
            "Run git fetch --unshallow, or in a pipeline set fetchDepth: 0 (Azure), fetch-depth: 0 (GitHub)"
            ' or GIT_DEPTH: "0" (GitLab)'
        )
        raise _ScopeError(f"{repo} is a shallow clone, so the merge base it finds can be wrong. {how}")
    code, merge_base = _git(root, "merge-base", base_sha, head_sha, ok=(0, 1))
    if code == 1:  # git's answer for two commits with no ancestor in common
        raise _UnrelatedError(f"{base_name!r} and {head_name!r} share no history: no change to review")
    return merge_base


def is_repository(repo: str) -> bool:
    """A repository of its own, never a folder inside one, whose git would answer for the repository around it."""
    return (Path(os.path.expanduser(repo)) / ".git").exists()


def checked_out(repo: str) -> str | None:
    """The branch the repository has checked out, or None where none is: a detached head, as CI checks out."""
    code, out = _git(repo, "symbolic-ref", "--short", "--quiet", "HEAD", ok=(0, 1))
    return out if code == 0 else None


def default_base(repo: str) -> str | None:
    """What a change is compared with when no base is named: `main`, or `master` where there is no `main`; else the
    branch the remote's HEAD names, as a clone that checked out a detached commit has it, by its full name, so a tag
    or a branch of the same short name cannot stand in. Measured before: such a clone, which holds no local `main`,
    was refused with no base at all."""
    local = next((name for name in ("main", "master") if _sha(repo, f"refs/heads/{name}") is not None), None)
    if local is not None:
        return local
    code, remote = _git(repo, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", ok=(0, 1))
    named = code == 0 and remote.startswith("refs/remotes/origin/") and _sha(repo, remote) is not None
    return remote if named else None


def preflight_staged(repo: str) -> dict:
    """The scope of a review of what is staged: the index, as the next commit would hold it, against `HEAD`, or the
    empty tree before a first commit. Read through plumbing alone — `diff-index --cached`, `ls-files -s`, `cat-file` —
    which writes nothing, no index refreshed and no lock taken; a file not staged, untracked or changed in the working
    tree only, is not in the next commit and not reviewed."""
    root = os.path.expanduser(repo)
    try:
        _refused(repo, root)
        born = _sha(root, "HEAD")
        head = born or _empty_tree(root)  # no commit yet: the index against the empty tree
        # What names the index as a commit names its tree: each entry `ls-files -s` lists, its mode, blob and path.
        # Read by review: named by a constant, a change staged outside the diffs reviewed served a stale verdict.
        _, listed = _git(root, "ls-files", "-s", "-z", strip=False)
        # An entry of a stage but 0 is a conflict not yet resolved: its rules would read one side's blob, and none of
        # the resolution. Read by an audit, and reproduced: `--staged` mid-merge approved such a file as read.
        entries = [entry.split("\t", 1) for entry in listed.split("\0") if "\t" in entry]
        if conflicted := sorted({path for meta, path in entries if not meta.endswith(" 0")}):
            more = f" and {len(conflicted) - 1} more" if len(conflicted) > 1 else ""
            raise _ScopeError(
                f"the index holds a conflict in {conflicted[0]}{more}. Resolve it, git add it, then review again"
            )
    except (GitError, _ScopeError) as exc:
        return {"status": "error", "error_message": str(exc)}
    return {
        "status": "success",
        "repo": root,
        "base": "HEAD",
        "base_sha": head,
        "head": "the index",
        "head_sha": "staged",
        "index_sha": hashlib.sha256(listed.encode()).hexdigest(),
        "merge_base": head,
        "unborn": not born,  # no commit yet, for a report to say so rather than name the empty tree
        "commits_ahead": 0,
        "base_ref": "",
        "head_ref": "",
        "staged": True,
    }


#: A submodule moved to another commit is a change, whatever the clone's config, or the `.gitmodules` checked out, which
#: a branch writes, tells git to ignore. Read by an audit, and reproduced: `ignore = all` there took one out of each
#: listing and each patch, and the change was approved.
SUBMODULES_TOO = "--ignore-submodules=none"


def list_changed(resolved: dict) -> list[dict[str, str]]:
    """`[{"path", "status", "mode"}]` for the change, from NUL-separated records so odd paths survive: `mode` the
    file's at the head, `120000` a link's, known from the change itself, where a link moved whole shows no mode in its
    diff and the head's tree may not be listed; a rename also carries its `old` path, `-M` finding renames whatever
    the reviewer's `diff.renames` says."""
    if resolved.get("staged"):  # the index against the base: what the next commit would change
        compared = ("diff-index", "--cached", "-r", "--raw", "-z", "-M", SUBMODULES_TOO, resolved["merge_base"])
    else:
        base, head = resolved["merge_base"], resolved["head_sha"]
        compared = ("diff-tree", "-r", "--raw", "-z", "-M", SUBMODULES_TOO, base, head)
    # `-M` reads each file to measure a rename, as a diff does.
    _, out = _git(resolved["repo"], *compared, away=_off_disk(resolved))
    parts = iter(p for p in out.split("\0") if p)
    files: list[dict[str, str]] = []
    for field in parts:
        # `:<mode> <mode> <sha> <sha> <status>`, the base's then the head's; a rename (`R<score>`) or a copy
        # (`C<score>`) names the old path first, and the new one exists.
        _was, mode, _old, _new, status = field.removeprefix(":").split(" ")
        old = {"old": next(parts)} if status[0] in "RC" else {}
        files.append({"path": next(parts), "status": status[0], "mode": mode, **old})
    return sorted(files, key=lambda f: f["path"])


def _literally(*paths: str) -> list[str]:
    """Pathspecs naming exactly these files: each path literal, and what lies inside a folder of that name left out,
    never the entry itself: measured, excluding `<name>/` hid a submodule, which git lists as a folder. From the
    top: without it Git for Windows reads a `\\` in a name as a folder's separator, and `c:x.py` as a drive."""
    specs = []
    for name in filter(None, paths):
        specs += [f":(top,literal){name}", f":(top,exclude,glob){_GLOB.sub(lambda m: '\\' + m.group(), name)}/**"]
    return specs


#: How every patch is read — `diff_of`, `whole_diffs` and a push's history: no colour, no external diff, no text
#: conversion, renames found, no submodule left out.
_PLAIN = ("--no-color", "--no-ext-diff", "--no-textconv", "-M", SUBMODULES_TOO)
#: Where a Python function or class begins, as git's own `python` diff driver says: `--function-context` widens each
#: hunk to the one around it. Set for git's `default` driver, the one a file with no diff attribute has, and no
#: committed attribute is read, through the environment as the fixed settings are, and only on a Python file's diff: no
#: attributes file is written.
PYTHON_FUNCTION = "^[ \t]*((class|(async[ \t]+)?def)[ \t].*)$"


def diff_of(resolved: dict, path: str, old: str = "", *, functions: bool = False) -> str:
    """One file's whole unified diff, as git prints it for no one's settings and with "\\n" its only line break: the
    path taken literally, never as a pattern; no committed attribute read, the branch's or the base's; no colour, no
    external diff, no text conversion; with `functions`, each hunk widened to the Python function or class around it.
    Measured: each of those once hid a planted key, the branch's `-diff` or a path spelled `:config.py` among them, and
    read by an audit, the base's own `-diff`, which a project sets to keep a lockfile's long diff off its pages.
    `--attr-source` is git 2.41's. A rename is diffed with its `old` path too, so it reads as the lines it moved
    and changed; by the new path alone, it read as a whole file added. Each path is a file and never a folder:
    measured, `a` renamed to `b.py` beside a new `a/x.py` brought `a/x.py`'s key into `b.py`'s diff."""
    repo, base, head = resolved["repo"], resolved["merge_base"], resolved["head_sha"]
    paths = _literally(old, path)
    settings = {"diff.default.xfuncname": PYTHON_FUNCTION} if functions else None
    shown = (*_PLAIN, "--function-context") if functions else _PLAIN
    # The empty tree by the length of an id in the repository's hash: one diff a file, and no call more to ask for it.
    attrs, away = f"--attr-source={EMPTY_TREE['sha1' if len(base) == 40 else 'sha256']}", _off_disk(resolved)
    if resolved.get("staged"):  # the index's text, against the base, as the next commit would hold it
        compared = ("diff-index", "--cached", "-p", *shown, base)
    else:
        compared = ("diff-tree", "-r", "-p", *shown, base, head)
    _, diff = _git(repo, attrs, *compared, "--", *paths, settings=settings, away=away)
    return unguessed(readable(diff))


#: The environment that keeps a diff of commits off the files on disk, for `NO_INDEX`'s reason.
OFF_DISK = MappingProxyType({"GIT_INDEX_FILE": NO_INDEX})


def _off_disk(resolved: dict) -> Mapping[str, str]:
    """`OFF_DISK` for a review of commits; nothing under `--staged`, whose index is what it reads."""
    return {} if resolved.get("staged") else OFF_DISK


#: The most characters the paths of a whole project's patch and the folders it leaves out may take as arguments
#: together, the folders holding the most files first: Windows holds a whole command line to 32,767 characters.
_UNASKED_CHARS = 8_000
#: How git is told to leave a folder out of the patch: by its literal name from the top, never a glob.
_LEFT_OUT = ":(top,exclude,literal)"


def _folders(path: str) -> Iterator[str]:
    """Each folder `path` lies in, the top-most first."""
    at = path.find("/")
    while at != -1:
        yield path[:at]
        at = path.find("/", at + 1)


def _unasked(paths: Sequence[str], asked: Collection[str], room: int) -> list[str]:
    """The pathspecs that leave out of a whole project's patch, each by its literal name, the top-most folders among
    `paths` that hold no path in `asked`, those holding the most paths first, as many as `room` characters hold. A
    file at the top stays."""
    holds = {folder for path in asked for folder in _folders(path)}
    counts: Counter[str] = Counter()
    for path in paths:
        if path not in asked and (top := next((f for f in _folders(path) if f not in holds), None)):
            counts[top] += 1
    specs = []
    for folder, _ in counts.most_common():  # read by review: a long name past the budget leaves a shorter one room
        spec = _LEFT_OUT + folder
        if len(spec) + 1 <= room:
            room -= len(spec) + 1
            specs.append(spec)
    return specs


def whole_diffs(resolved: dict, entries: list[dict[str, str]], scope: Sequence[str]) -> list[str]:
    """Under `--all`, each entry's diff as `diff_of` reads it, from one call split at each `diff --git` opening a line.

    Every file is added, so each has one such header, and no line of a file can open one: each is marked `+`.
    Measured over 4,826 files: 9.4 s a call a file, eight at a time; 0.86 s in one. No file asked is no call:
    measured by review, the files outside `scan` are read so too, and where there was none git printed the whole patch
    again, 0.2 s on 3,021 files."""
    if not entries:
        return []
    repo, base, head = resolved["repo"], resolved["merge_base"], resolved["head_sha"]
    specs = ("--", *(f":(top,literal){folder}" for folder in scope))
    away = _off_disk(resolved)

    def listed(*left_out: str) -> list[str]:  # git's names, those `left_out` names apart, as the patch holds them
        listing = ("diff-tree", "-r", "-z", "--name-only", "-M", SUBMODULES_TOO, base, head, *specs, *left_out)
        return _git(repo, *listing, strip=False, away=away)[1].split("\0")[:-1]

    paths = listed()
    asked = {entry["path"] for entry in entries}
    # Each folder holding no file asked for is left out of the patch by its literal name, taken from git's own listing:
    # no glob decides, so no file asked for is lost. Measured by an audit: a `node_modules` of 149 MB, printed whole for
    # each of a review's two reads only to be dropped here, peaked at 747 MB. git lists the names again with them left
    # out, so the names and the patch agree whatever a name's bytes: read by review, a folder not named in UTF-8 read
    # back as another name, git kept it in the patch, and the names alone had dropped it.
    # Read by a code review: the room is what the paths on the same command line leave of it, as Windows counts both.
    if unasked := _unasked(paths, asked, _UNASKED_CHARS - sum(len(spec) + 1 for spec in specs)):
        paths = listed(*unasked)
    # Split as bytes, each part decoded alone: one str of the whole patch is as wide as its widest character.
    args = (f"--attr-source={base}", "diff-tree", "-r", "-p", *_PLAIN, base, head, *specs, *unasked)
    # Every line of an added file opens with `+`, so a line opening with `diff --git ` is a file's header: a literal
    # split, where a pattern tested every line's start (measured: 45 ms against 5 on a 15 MB patch).
    pieces = _git_raw(repo, *args, away=away).stdout.split(b"\ndiff --git ")  # the whole, freed once split
    first = [pieces[0]] if pieces[0].startswith(b"diff --git ") else []
    parts = first + [b"diff --git " + piece for piece in pieces[1:]]
    if len(parts) != len(paths) or not asked <= set(paths):
        raise GitError("git diff-tree's one patch did not split into the files it lists")
    # Only the files asked for: one beside them, in a folder that holds one, stays in git's patch and is never read. It
    # is not left out by a glob: one git reads otherwise than `matches` could leave out a file of the project's own.
    pairs = sorted(((path, part) for path, part in zip(paths, parts, strict=True) if path in asked), key=lambda p: p[0])
    return [unguessed(readable(_text(part))) for _, part in pairs]


#: How many git processes run at once where a change asks one per file. Measured on a branch of 224 files: its
#: diffs took 1,347 ms one at a time and 292 ms eight at a time, and sixteen did no better. git's own batch for
#: diffs, `diff-pairs`, would take 25 ms, but it came with git 2.50, and this reviewer asks for 2.41.
GIT_WORKERS = 8


def _listed(resolved: dict) -> list[tuple[str, str, str, str, str]]:
    """The head's tree, one `(mode, kind, sha, size, path)` an entry, NUL-separated so any path holds; raises
    `GitError`, never an empty tree. Staged, the head is the index: `ls-files -s` names each entry and its blob, and
    one `cat-file --batch-check` gives each blob's size."""
    if resolved.get("staged"):
        return _index_listed(resolved)
    return _tree_listed(resolved["repo"], resolved["head_sha"])


def _tree_listed(repo: str, commit: str) -> list[tuple[str, str, str, str, str]]:
    """A commit's tree, one `(mode, kind, sha, size, path)` an entry, NUL-separated so any path holds."""
    _, listing = _git(repo, "ls-tree", "-r", "-l", "-z", commit, strip=False)
    entries = []
    for record in filter(None, listing.split("\0")):
        meta, _, path = record.partition("\t")
        mode, kind, sha, size = meta.split()
        entries.append((mode, kind, sha, size, path))
    return entries


def untracked(resolved: dict) -> list[str]:
    """What git neither tracks nor ignores, an untracked folder once, as `git status` names them: under `--staged`,
    not in the next commit, so named in the report, never reviewed and never a hole. `ls-files` reads no file's
    content; the files changed and not staged are not listed, since measured, `diff-files` ran a clean filter the
    repository's own config named, on an entry as old as the index, `--attr-source` notwithstanding, as
    `info/attributes` is read regardless."""
    _, listed = _git(
        resolved["repo"], "ls-files", "--others", "--exclude-standard", "--directory", "--no-empty-directory", "-z",
        strip=False,
    )  # fmt: skip
    return sorted(filter(None, listed.split("\0")))


def _index_listed(resolved: dict) -> list[tuple[str, str, str, str, str]]:
    """The index as `_listed` gives a tree: `(mode, kind, sha, size, path)` an entry, a submodule's a commit with no
    size, as `ls-tree -l` gives one."""
    _, staged = _git(resolved["repo"], "ls-files", "-s", "-z", strip=False)
    entries = []
    for record in filter(None, staged.split("\0")):
        meta, _, path = record.partition("\t")
        mode, sha, _stage = meta.split()
        entries.append((mode, "commit" if mode == SUBMODULE_MODE else "blob", sha, "-", path))
    blobs = [sha for _mode, kind, sha, _size, _path in entries if kind == "blob"]
    if not blobs:
        return entries
    sized = _git_raw(resolved["repo"], "cat-file", "--batch-check", stdin="".join(f"{sha}\n" for sha in blobs).encode())
    sizes = {}
    for line in sized.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) == 3:  # `<sha> blob <size>`, else `<sha> missing`
            sizes[parts[0]] = parts[2]
    return [(mode, kind, sha, sizes.get(sha, "-"), path) for mode, kind, sha, _size, path in entries]


class _Binary(str):
    """A blob's text that git reads as binary, a NUL in its first `BINARY_BYTES` bytes, found in the bytes the batch
    gave before they were decoded: decoded still, for a caller that reads every file as text, and known by its kind
    for one that asks. Read by review, the NUL was looked for in the decoded text, which counts characters, or bytes
    again after a U+FFFD stood for one byte git read or three: a file git read as text was binary, or the reverse."""

    __slots__ = ()


def _blobs(resolved: dict, shas: Sequence[str], *, links: bool = False) -> list[str | None]:
    """Each blob's text, in order, from one `cat-file --batch`; None for one git did not give back, as a partial
    clone's missing blob, never fetched. Asked by object name, so no path splits the input, and read as bytes, since
    git counts sizes in bytes and text mode would rewrite CRLF. A file's text comes without its byte-order mark; with
    `links` each is a link's, a path that keeps one: reproduced, without it a link to a file whose name opens with a
    mark was followed to the harmless one beside it. A failed call raises `GitError`, as `_git`'s does."""
    out = _git_raw(resolved["repo"], "cat-file", "--batch", stdin="".join(f"{sha}\n" for sha in shas).encode()).stdout
    texts: list[str | None] = [None] * len(shas)
    at = 0
    for index in range(len(shas)):
        end = out.find(b"\n", at)
        if end < 0:  # the answer stopped early: what it did not reach was not read
            break
        header, at = out[at:end].split(), end + 1
        if len(header) == 3:  # else `<name> missing`, and no content follows
            size = int(header[2])
            raw = out[at : at + size]
            text = raw.decode("utf-8", errors="replace")
            text = text if links else without_bom(text)
            texts[index] = _Binary(text) if b"\x00" in raw[:BINARY_BYTES] else text
            at += size + 1
    return texts


#: The files beside a uv lockfile that declare the package indexes it fetches from.
UV_MANIFESTS = ("pyproject.toml", "uv.toml")


def _read_bases(resolved: dict, files: list[Entry]) -> dict[str, str] | None:
    """Each modified Python file's text at the base, read once as the head's is, for a tool's finding to be set
    against, and given to its entry as `before`: None where git cannot give it, and a tool then reads every finding on
    an untouched line as there before. And each changed uv lockfile given the indexes its manifests declare as the
    change leaves them, those it left alone read in the same listing: read by review, a second one was made."""
    olds = {f.get("old", f["path"]) for f in files if f["status"] != "A" and is_python_text(f["path"], f["text"])}
    beside = _manifests_beside(files)
    changed = {f["path"]: f["text"] or "" for f in files}  # a manifest the change touched, as it leaves it
    changed |= {f["old"]: "" for f in files if f.get("old") and f["status"] == "R"}  # one it moved away is gone
    asked = olds | {path for paths in beside.values() for path in paths if path not in changed}
    try:
        held: dict[str, str] | None = base_files(resolved, asked) if asked else {}
    except GitError:
        held = None
    base_texts = None if held is None and olds else {path: text for path, text in (held or {}).items() if path in olds}
    for file in files:
        if file["status"] != "A":  # one the change added held nothing, as its entry says
            file["before"] = (base_texts or {}).get(file.get("old", file["path"]))
    manifests = {**(held or {}), **changed}  # one the change left alone is the base's, as at the head
    for file in files:
        if (paths := beside.get(file["path"])) is not None:
            file["indexes"] = tuple(url for path in paths for url in _indexes_of(path, manifests.get(path)))
    return base_texts


def _manifests_beside(files: list[Entry]) -> dict[str, list[str]]:
    """Each changed uv lockfile, by its path, with the pyproject.toml and uv.toml beside it, whose package indexes
    `lockfile-sources` knows: reported by the owner, every change to a lock drew a finding for the company's own
    index, which the project declares. Chosen by the owner: an index the repository declares is safe, one the change
    declares too."""
    return {
        f["path"]: [str(PurePosixPath(f["path"]).with_name(name)) for name in UV_MANIFESTS]
        for f in files
        if PurePosixPath(f["path"]).name == "uv.lock"
    }


def _indexes_of(path: str, text: str | None) -> list[str]:
    """The package indexes a pyproject.toml's `[tool.uv]` or a uv.toml declares over TLS: each `[[index]]`'s `url`,
    `index-url` and `extra-index-url`, as uv reads them; none for a file that does not parse, nests too deep or holds a
    number Python refuses, nor for a value of another shape. Read by review, and reproduced: `index = 5` crashed every
    review of a change to the lock."""
    try:
        data = tomllib.loads(text or "")
    # Read by review, and reproduced: a manifest nested 600 deep, or a number of 5,000 digits, stopped the review. A
    # decode error and a number past Python's digits are ValueError's own.
    except RecursionError, ValueError:
        return []
    tool = data.get("tool") if path.endswith("pyproject.toml") else {"uv": data}
    uv = tool.get("uv") if isinstance(tool, dict) else None
    if not isinstance(uv, dict):
        return []
    index, extra = uv.get("index"), uv.get("extra-index-url")
    found = [entry.get("url") for entry in index if isinstance(entry, dict)] if isinstance(index, list) else []
    found += [uv.get("index-url"), *(extra if isinstance(extra, list) else ())]
    return [url for url in found if isinstance(url, str) and url.lower().startswith("https://")]


def base_files(resolved: dict, paths: Collection[str], named: Collection[str] = ()) -> dict[str, str]:
    """Each of `paths`, and each file whose name is one of `named`, the base holds as a file: by name, so a file the
    change deleted or moved is still read, as the code map reads the base's configuration. Its text as git holds it,
    from one listing of the base's tree and one
    `cat-file --batch`: a link, whose text is the path it names, a binary file, a submodule and a path the base lacks
    are left out, and so is one past the caps the head's read keeps, `_budgeted`'s. Read by review: rebuilt from the
    diff the rules read, which shows a form feed and a lone `\\r` as escapes and drops CRLF's `\\r`, the base was not
    the file git holds, and a link made a file was rebuilt as the one line it names; and read with no cap, a 4 MB file
    the head's read left out was type-checked whole. Listed whole, never by pathspec, so no number of paths can outgrow
    a command line."""
    wanted, names = set(paths), set(named)
    if not wanted and not names:
        return {}
    listing = _tree_listed(resolved["repo"], resolved["merge_base"])
    blobs, _unread = _budgeted(
        blob for blob in _plain(listing) if blob[0] in wanted or PurePosixPath(blob[0]).name in names
    )
    texts = _blobs(resolved, [sha for _path, sha in blobs])
    return {
        path: text
        for (path, _sha), text in zip(blobs, texts, strict=True)
        if text is not None and not isinstance(text, _Binary)
    }


def _unmatched(
    names: Sequence[str], changed: Sequence[str], listing: list[tuple[str, str, str, str, str]] | None
) -> list[str]:
    """Each `--path` and `--path-exclude` that names no path, for the report to say: a misspelt one, or one of another
    case, reviews or leaves out nothing. One the head holds and the change did not touch is none: read by review, a
    pipeline names the same exclusions for every change, and each such folder read as misspelt. None where the head
    was not listed, which cannot tell the two apart."""
    if listing is None:
        return []
    paths = [*changed, *(path for *_meta, path in listing)]
    return [name for name in dict.fromkeys(names) if all(in_scope(path, (), [name]) for path in paths)]


def head_listing(resolved: dict) -> list[tuple[str, str, str, str, str]] | None:
    """The head's tree as `ls-tree -l` lists it, or None where git could not list it: never an empty list, which would
    read as a head that holds nothing. Taken once a review, for the tree and the changed files' texts both."""
    try:
        return _listed(resolved)
    except GitError:
        return None


def tree_at_head(
    resolved: dict,
    listing: list[tuple[str, str, str, str, str]] | None,
    third_party: Sequence[str] = (),
    first: Collection[str] = (),
    touched: Sequence[Entry] = (),
) -> Tree | None:
    """The head's tree: every path, every Python file read and parsed once, and the Python files not read; None when
    the tree could not be listed.

    Two processes whatever the tree's size: `ls-tree -l` names each blob with its size, so a file over
    its cap or past the tree's costs nothing, and one batch reads the rest. A link is skipped uncounted: its target
    is read under its own name. A failed or timed-out listing is None, never an empty tree: measured with its exit
    code ignored, every changed file read as "a leaf". A batch past its timeout reads nothing, and every file it
    was asked for is named unread; so is a blob a partial clone lacks, which git lists with no size. `listing` is
    `head_listing`'s, taken once for the tree and the texts: a tree git could not list is None here too, never listed
    a second time. A module under a folder `third_party` names is another project's: listed, never read or parsed.
    The files the change touched, `first`, are read first, within the same budget: measured on litellm's 2,776 files,
    read in path order a changed file fell past the budget, and the radius and the tree rules lost it. Where the
    budget cannot hold every Python file, those that name what the `touched` files' change touched come next: read by
    an audit on the same project, in path order about 70% of the calls a changed signature broke were never named.
    """
    if listing is None:
        return None
    paths = [path for _mode, _kind, _sha, _size, path in listing]
    python = [
        (path, sha, size)
        for path, sha, size in _plain(listing)
        if path.endswith(".py") and not matches(path, *third_party)
    ]
    sized = sum(int(size) for _path, _sha, size in python if size.isdigit())
    firsts = set(first)
    # Searched only where a Python file is not read first: measured by an audit, under `--all` every one is, and the
    # search took 3.9 s on LiteLLM for an order it left as it was.
    rest = sized > MAX_TREE_BYTES and any(path not in firsts for path, _sha, _size in python)
    naming = _naming(resolved, touched_names(list(touched))) if rest else set()
    order = sorted(python, key=lambda blob: (blob[0] not in firsts, blob[0] not in naming))
    return Tree(paths, *_texts(resolved, order))


#: The most names one search for the files that name what a change touched asks for: past it, order helps no more.
NAMES_ASKED = 200


def _naming(resolved: dict, names: Collection[str]) -> set[str]:
    """The Python files at the head that name one of `names` as a whole word, read next after the changed files where
    the head is read in part; none where nothing is asked, under `--staged`, or where git cannot say, the order then
    the path's, as before. One read-only search, whatever the tree's size: 0.3 s over 37.5 MB, measured."""
    if not names or resolved.get("staged"):
        return set()
    asked = [arg for name in sorted(names)[:NAMES_ASKED] for arg in ("-e", name)]
    try:
        grep = ("grep", "-l", "-z", "-w", "-F", *asked, resolved["head_sha"], "--", "*.py")
        _, said = _git(resolved["repo"], *grep, ok=(0, 1), strip=False)
    except GitError:
        return set()
    return {found.split(":", 1)[1] for found in said.split("\0") if ":" in found}  # `<commit>:<path>`, NUL ended


def _plain(listing: list[tuple[str, str, str, str, str]]) -> Iterator[tuple[str, str, str]]:
    """Each plain file of the listing as `(path, sha, size)`: a blob and no link, whose text is its own. A link's
    target is read under its own name, and a submodule's commits are another repository's."""
    return ((path, sha, size) for mode, kind, sha, size, path in listing if kind == "blob" and mode != LINK_MODE)


def _links(listing: list[tuple[str, str, str, str, str]] | None) -> dict[str, tuple[str, str]]:
    """Each symbolic link at the head as `(sha, size)` by its path: a link is known by its mode, which a link moved
    whole prints in no diff."""
    return {path: (sha, size) for mode, kind, sha, size, path in listing or () if kind == "blob" and mode == LINK_MODE}


def _followed(
    resolved: dict, files: list[Entry], listing: list[tuple[str, str, str, str, str]], blobs: Mapping[str, object]
) -> list[tuple[Entry, str]]:
    """Each changed link with the plain file at the head it runs as, as `Links.follow` follows it: every link at the
    head read in one batch, the changed ones first within the tree's budget. One whose way is not known keeps its
    hole, `unread_text` naming why; one naming no file here has none, and no text: there is nothing here to run."""
    links = _links(listing)
    starts = [entry for entry in files if entry["path"] in links]
    if not starts:
        return []
    first = {entry["path"] for entry in starts}
    order = sorted(links, key=lambda path: path not in first)
    read, _unread = _texts(resolved, ((path, *links[path]) for path in order), links=True)
    modules = (path for _mode, kind, _sha, _size, path in listing if kind == "commit")
    head = Links(blobs, {path: read.get(path) for path in links}, modules)
    through = []
    for entry in starts:
        try:
            target = head.follow(entry["path"])
        except UnfollowedError as why:
            entry["unread_text"] = f"was not followed to the file it names: {why}"
            continue
        if target is None:  # it names no file here: nothing to run, and nothing unread
            entry["unread_text"] = None
        else:
            through.append((entry, target))
    return through


def _read_first(blob: tuple[str, str, str]) -> tuple[int, int]:
    """Where a changed file's text comes in the budget: Python's, then a file with no suffix, a script maybe, then the
    rest, each the smallest first; one git gave no size for, last."""
    path, _sha, size = blob
    suffix = PurePosixPath(path).suffix
    return (0 if suffix in PYTHON_SUFFIXES else 1 if not suffix else 2), int(size) if size.isdigit() else MAX_TREE_BYTES


def _not_read(entry: Entry, why: str, skipped: Collection[str]) -> None:
    """`entry` named not read, `why` the report's sentence, unless the operator's skip list, `skipped`, names it:
    that stays its choice."""
    if entry["path"] not in skipped:
        entry["unread"] = why


def _as_linked(through: list[tuple[Entry, str]], texts: Mapping[str, str], skipped: Collection[str]) -> None:
    """Each link's text, `texts` holding it under the link's path, read as the file it runs: a binary one, as git reads
    one by its first 8,000 bytes, or a Git LFS pointer, its file stored elsewhere, named not read as that file is, and
    no hole of the rules'; one not read a hole still, its why named; else every line of it added under the link's
    name, for the report as for the rules, and no hole."""
    for entry, target in through:
        text = texts.get(entry["path"])
        entry["target"] = target
        if text is None:
            entry["unread_text"] = "was not read whole"
            continue
        entry["unread_text"] = None
        # Named not read as the file itself is, unless the skip list names it. Read by review: a link to a binary file
        # was read as its own path and approved, with no model, where the file was a hole; and one to a pointer, a
        # hole for each rule, stopped every push where a plain pointer of its kind was no hole.
        if isinstance(text, _Binary):
            _not_read(entry, BINARY_UNREAD, skipped)
        elif pointer_text(text):
            _not_read(entry, POINTER_UNREAD, skipped)
        else:
            entry["text"], entry["added_at"] = text, frozenset(range(1, len(lines_of(text)) + 1))


def _split(
    entries: list[dict], scan: Sequence[str], third_party: Sequence[str], wanted: Callable[[str], bool] = lambda _: True
) -> tuple[list[dict], list[dict], list[str]]:
    """The changed files a review reads; the project's own of every other kind, for the credential rules alone, never
    a submodule or another project's code; and the paths of every file the review ignores. A file moved or copied out
    of one its readers never saw is read whole, as one the change adds: no review read it where it lay. One moved out
    of what a review reads, into another project's folder or to a kind no check reads, is read as one the change
    removed: read by an audit, and reproduced, known by its new path alone it left the review, and a file that still
    imported it passed. A Python module alone, which the rules that follow an import read, and where `wanted`, the
    review's scope, takes its old path: read by review, a `README` renamed `README.md` made a change of deleted files
    for each guideline to read, billed, and a module from outside `--path` a file of the review."""
    own = [entry for entry in entries if _reviewed(entry, scan, third_party)]
    kept = {entry["path"] for entry in own}
    own += [
        {"path": entry["old"], "status": "D", "mode": "000000"}
        for entry in entries
        if entry["path"] not in kept
        and entry["status"] == "R"
        and entry["mode"] != SUBMODULE_MODE
        and entry["old"].endswith(".py")
        and wanted(entry["old"])
        and in_review(entry["old"], scan, third_party)
    ]
    own.sort(key=lambda entry: entry["path"])
    others = [
        entry
        for entry in entries
        if entry["path"] not in kept and entry["mode"] != SUBMODULE_MODE and not matches(entry["path"], *third_party)
    ]
    _added_whole(own, lambda old: not in_review(old, scan, third_party))
    _added_whole(others, lambda old: matches(old, *third_party))
    return own, others, sorted({entry["path"] for entry in entries} - kept)


def _added_whole(entries: list[dict], unseen: Callable[[str], bool]) -> None:
    """Each entry moved or copied out of a path `unseen` names, read as one the change adds."""
    for entry in entries:
        if "old" in entry and unseen(entry["old"]):
            del entry["old"]
            entry["status"] = "A"


def _reviewed(entry: Mapping[str, str], scan: Sequence[str], third_party: Sequence[str]) -> bool:
    """Whether a review reads a changed file, as `in_review` says; a submodule, another repository's commit and a hole,
    by its folder alone. Read by review: one named `nanopb-0.4.7` read as a file with the suffix `.7`, ignored."""
    if entry["mode"] == SUBMODULE_MODE:
        return not matches(entry["path"], *third_party)
    return in_review(entry["path"], scan, third_party)


def _links_unread(files: list[Entry], skipped: Mapping[str, str], read: Callable[[str], bool]) -> None:
    """A symbolic link runs as the file it names, which its diff never shows: for the guidelines a hole, named on the
    link, unless the change showed them that file whole, as it shows a file it adds, or the file is a kind the review
    `read`s not, which no guideline is shown. Read by review: `run.py`, a link to a skip-listed image holding Python,
    was approved, read by no one; a file the change only modified counted as shown whole, one hunk of it shown; a link
    moved whole, which prints no mode, was not known for one; and a link to an ignored script was a hole for good."""
    whole = {
        entry["path"]
        for entry in files
        if entry["status"] == "A" and not entry["unread"] and entry["path"] not in skipped and not entry.get("link")
    }
    for entry in files:
        target = entry.get("target")
        if entry.get("link") and not entry["unread"] and target not in whole and (target is None or read(target)):
            _not_read(
                entry,
                "a symbolic link: the guidelines read the path it names, and were not shown that file whole",
                skipped,
            )


def _budgeted(blobs: Iterable[tuple[str, str, str]]) -> tuple[list[tuple[str, str]], list[str]]:
    """Which of the `(path, sha, size)` blobs to read, each within its cap and all within the tree's budget, in
    order; and the paths left unread — one over its cap, past the budget, or sized "BAD", as a partial clone lists a
    blob it lacks, which nothing fetches to size. Each path is charged, a blob read once for several too, since each
    is read whole under its own name: read by review, charged once, 200 links to one 960 KB config were read as 192 MB
    past the 20 MB budget."""
    wanted: list[tuple[str, str]] = []
    unread: list[str] = []
    budget = MAX_TREE_BYTES
    for path, sha, size_field in blobs:
        size = int(size_field) if size_field.isdigit() else None
        if size is None or size > min(MAX_FILE_BYTES, budget):
            unread.append(path)
        else:
            wanted.append((path, sha))
            budget -= size
    return wanted, unread


def _unread_why(size: str) -> str:
    """Why a changed file's text was not read, by the size git gave its blob, short, since a hole names its files
    one after another under one cap. Read by an audit, and reproduced: a generated module of 1.9 MB made every rule
    a hole, `was not read whole`, and stopped each commit and push, naming no cause; the guide's limits name the
    caps and `--path-exclude`. A text git did not give back reads as the budget's: the batch does not say."""
    if not size.isdigit():  # a partial clone lists a blob it lacks, which nothing fetches to size
        return "was not read whole: the clone lacks its blob"
    if int(size) > MAX_FILE_BYTES:
        return f"was not read whole: {int(size):,} bytes, over a rule's cap"
    return "was not read whole: past the review's budget, or git gave no text"


def _texts(
    resolved: dict, blobs: Iterable[tuple[str, str, str]], *, links: bool = False
) -> tuple[dict[str, str], list[str]]:
    """The text of each `(path, sha, size)` blob within the caps, by path, from one batch, each blob read once however
    many paths hold it; and the paths not read —
    over a cap or past the tree's budget, not given back by the batch, or read by no batch at all, one that failed
    or timed out — for the caller to name unread. `links` as `_blobs` takes it."""
    wanted, unread = _budgeted(blobs)
    shas = list(dict.fromkeys(sha for _path, sha in wanted))  # a blob read once, however many paths hold it
    try:
        texts = dict(zip(shas, _blobs(resolved, shas, links=links), strict=True)) if shas else {}
    except GitError:
        texts = {}
    read = {path: text for path, sha in wanted if (text := texts.get(sha)) is not None}
    return read, unread + [path for path, _sha in wanted if path not in read]


def _no_text(diff: str) -> bool:
    """Whether the file the diff leaves holds no text a rule could read as it: binary, or a Git LFS pointer, whose
    lines are not the file. Measured by review: ruff read a pointer committed as `tool.py` as Python, and four major
    findings of invalid syntax stood on its three lines."""
    return BINARY.search(headers(diff)) is not None or lfs_pointer(diff)


def texts_at_head(resolved: dict, paths: Collection[str]) -> dict[str, str]:
    """Each of `paths` as the head holds it, in one batch, for what code checks once the guidelines have answered, a
    claim that valid code is a syntax error and a suggestion's fit: the head's texts are let go before the model calls.
    A path the head does not hold as a plain file, a blob git does not give back, or a failed read is left out, never
    guessed: the claim stands, and the report offers no suggestion there."""
    try:
        listing = head_listing(resolved)
        blobs = {path: sha for path, sha, _size in _plain(listing or [])}
        wanted = sorted(path for path in paths if path in blobs)
        return {
            path: text
            for path, text in zip(wanted, _blobs(resolved, [blobs[p] for p in wanted]), strict=True)
            if text is not None
        }
    except GitError:
        return {}


def read_texts(
    resolved: dict,
    files: list[Entry],
    listing: list[tuple[str, str, str, str, str]] | None,
    skipped: Collection[str] = (),
) -> None:
    """Each changed file's text at the head, for the file rules, set on its entry as `text`: a plain file the head holds
    within the caps, read in one batch, and a link as the file it runs. `unread_text` names one the head holds that was
    not read — over its cap, past the tree's budget, a blob the batch did not give back, a tree that could not be
    listed, a link whose way could not be followed — a hole for a rule that reads it whole, and for a link one for each
    line rule too: a link it reads is one from the start, until the file it names is read as text, names no file here,
    or is binary or a Git LFS pointer, which the report names not read; `shown` holds the lines its diff shows of it, by
    number, the ones added and those kept around them, for a rule that reads no more. A file the head does not hold, a
    binary, a Git LFS pointer, a link naming no text file there or a submodule has neither: nothing for a file rule to
    read, and the report names a binary and a pointer under not read already. A pointer only its text shows, its diff
    showing none of its opening, is named here, and so is a binary file git printed as text, the clone's own attributes
    setting `diff` on it, unless the operator's skip list, `skipped`, names it."""
    for entry in files:
        # A link's lines are the file it names: a hole for each rule that reads it until that file is read as text.
        # Read by review, round after round, a link one step of the read passed over was read as its path and approved.
        entry["text"], entry["unread_text"] = None, LINK_UNREAD if entry.get("link") else None
    if listing is None:
        unread = [*files]
        for entry in files:
            entry["unread_text"] = "was not read: the head's tree could not be listed"
    else:
        blobs = {path: (sha, size) for path, sha, size in _plain(listing)}
        changed = [entry for entry in files if entry["path"] in blobs and not _no_text(unreleased(entry["diff"]))]
        # A link runs as the file it names, so the rules read that file under the link's name. Read by review: a link
        # had no text, and `run.py` naming an image that held Python was linted by no rule.
        through = _followed(resolved, files, listing, blobs)
        wanted = [(entry["path"], *blobs[entry["path"]]) for entry in changed]
        wanted += [(entry["path"], *blobs[target]) for entry, target in through]
        # What a rule reads whole first, Python's, then a file with no suffix, a script, then the rest, each the
        # smallest first: read by review, in their paths' order, 20 MB of JSON fixtures in `data/` spent the budget
        # before `src/app.py`, which lint then could not read, and a first push stopped.
        texts, _unread = _texts(resolved, sorted(wanted, key=_read_first))
        _as_linked(through, texts, skipped)
        unread = []
        for entry in changed:
            entry["text"] = texts.get(entry["path"])
            if entry["text"] is None:
                entry["unread_text"] = _unread_why(blobs[entry["path"]][1])
                unread.append(entry)
            # A binary file's bytes are no rule's to read: read by review, a binary `.py` only made executable was
            # linted as Python. It is named not read where git printed a line of it, read by an audit, as a `diff`
            # attribute makes it; one a change only moved or gave a mode shows none, and is no hole.
            elif isinstance(entry["text"], _Binary):
                entry["text"] = None
                if next(hunk_lines(unreleased(entry["diff"])), None) is not None:
                    _not_read(entry, BINARY_UNREAD, skipped)
            elif pointer_text(entry["text"]):  # read by review: one its diff showed no opening of was linted as Python
                entry["text"] = None
                _not_read(entry, POINTER_UNREAD, skipped)
    for entry in unread:
        entry["shown"] = dict(kept_lines(unreleased(entry["diff"])))


def collect_evidence(
    repo: str, base: str | None, head: str, scope: Sequence[str] = (), *, staged: bool = False, **options: Any
) -> Evidence | Failure:
    """Everything the rules and the guidelines read, gathered in plain Python before any model runs: `preflight`, or
    `preflight_staged` for the index, then `gather`, with the `options` it takes, declared there alone.

    `core/evidence.py` spells what comes back: each changed file, the block the guidelines read, the blast radius and
    the head's tree, each key once. One `git diff-tree -p` per file of a branch, never one for all of them split
    afterwards: git documents no reliable way to split a patch by file, and measured, a header can name two paths
    ambiguously and a type change prints two headers for one file; under `--all`, where every file is added,
    `whole_diffs` splits one safely. A branch's diffs run `GIT_WORKERS` at a time, which a profile with no guideline,
    and so no model to wait on, made worth it. With no `base`, every file at the head is the change, and `whole` says
    so; with a `scope`, only what lies under its folders is, and `outside` lists what was left out, for the report to
    count and the checklist to name.
    """
    resolved = preflight_staged(repo) if staged else preflight(repo, base, head)
    if resolved["status"] != "success":
        failure: Failure = {"status": "error", "error_message": resolved["error_message"]}
        if resolved.get("rescope"):  # set only where it is true, as `preflight` sets it
            failure["rescope"] = True
        return failure
    return gather(resolved, scope, **options)


def gather(
    resolved: dict,
    scope: Sequence[str] = (),
    *,
    tree_rules: bool | Callable[[list[Entry]], bool] = True,
    guidelines: bool = True,
    diff_cap: int = DIFF_CAP_CHARS,
    skip: Sequence[str] = (),
    scan: Sequence[str] = (),
    third_party: Sequence[str] = (),
    exclude: Sequence[str] = (),
) -> Evidence | Failure:
    """The evidence `collect_evidence` describes, for a scope `preflight` resolved: what the chat's checks node gathers
    for the commits the intake confirmed, never resolving their names again — measured, a head given as a sha resolved
    through no ref, and the rules reviewed nothing while the guidelines reviewed the change. A changed file `in_review`
    does not take, neither Python's nor a config's or another project's code, is ignored: never diffed, read or shown,
    only listed; a change of nothing else is one of no file reviewed, never "no change", which would stop its push."""
    base, head = resolved["base"] or None, resolved["head"]
    try:
        listed = list_changed(resolved)
        entries = [entry for entry in listed if in_scope(entry["path"], scope, exclude)]
        # Named to the checklist, as a file the scan leaves out is: read by a simplify pass, a claim one did read as not
        # seen, the model told how many lay outside and never which.
        inside = {entry["path"] for entry in entries}
        outside = [entry["path"] for entry in listed if entry["path"] not in inside]
        own, others, ignored = _split(entries, scan, third_party, lambda path: in_scope(path, scope, exclude))
        files, block, excluded, left_out, parts = _read_change(
            resolved, own, scope, guidelines=guidelines, diff_cap=diff_cap, skip=skip
        )
        # Under no skip list: a picture it names is one no check can read all the same, as the report says of it.
        unscanned = _read_change(resolved, others, scope, guidelines=False, diff_cap=diff_cap, skip=())[0]
        away = untracked(resolved) if resolved.get("staged") else None
    except GitError as exc:  # the change half read is not the change: named, never reviewed as it stands
        return {"status": "error", "error_message": str(exc)}
    if not files and not ignored:  # measured: a branch already merged, or a base equal to its head, approved nothing
        # Read by review: one misspelt `--path` read as a branch that changed nothing there. The head is listed on this
        # way out alone, to tell such a name from a folder the change did not touch.
        named = (*scope, *exclude) if listed else ()
        unmatched = _unmatched(named, [entry["path"] for entry in listed], head_listing(resolved)) if named else []
        return no_change(head, base, scope if listed else (), exclude if listed else (), unmatched)
    listing = head_listing(resolved)
    # A link of a kind `scan` leaves out is read by the credential rules as its own path, as its diff shows it and a
    # secret scanner reads a link's blob: a key in the file it names is found where the review reads that file's own
    # change. Read by review, four rounds running: followed, it was a hole wherever its file could not be read, and each
    # way round that let a key through.
    read_texts(resolved, files, listing, excluded)
    # A file whose text at the head holds a private key, its diff showing neither the key's header nor its footer, a
    # change inside a long key: the change read again, that file shown to no model. As rare as a key beside a change.
    # Only where its diff shows a line: read by review, a key file only renamed showed none, and was named a hole.
    shows = (f for f in files if f["unread"] != KEY_UNREAD and next(hunk_lines(unreleased(f["diff"])), None))
    keys = (f["path"] for f in shows if holds_private_key(f["text"] or ""))
    if guidelines and (held := {path for path in keys if path not in excluded}):
        try:
            files, block, excluded, left_out, parts = _read_change(
                resolved, own, scope, guidelines=guidelines, diff_cap=diff_cap, skip=skip, held=held
            )
        except GitError as exc:
            return {"status": "error", "error_message": str(exc)}
        read_texts(resolved, files, listing, excluded)
    # Only beside a file shown: read by review, the note alone made a block of no file, and each guideline ran, billed.
    if guidelines and block and outside:
        # Named to the guidelines, as a file past the cap is: a test outside is no test missing. Read by review, the
        # parts of a change split its source from its tests, and `tests` could only call the source untested.
        what = "file(s) of the project" if base is None else "changed file(s)"  # under --all, every file is listed
        note = f"[… {len(outside)} more {what} outside the folders reviewed: not shown here]"
        block = f"{block}\n\n{note}" if block else note
    # Each modified Python file's text at the base, read here once as the head's is, for a tool's finding to be set
    # against: asked by the owner, what a change causes is kept apart from what was already in the files it touched.
    # None where git cannot give it, and a tool then reads every finding on an untouched line as there before.
    base_texts = _read_bases(resolved, files)
    # The head read whole, every Python file parsed, only for what reads it: a tree rule that needs it for this change,
    # which it tells from the changed files' texts, read first, or the radius a guideline is shown, which measures
    # changed Python files alone. The changed files' own texts are read either way, for the file rules.
    wanted = tree_rules(files) if callable(tree_rules) else tree_rules
    read = wanted or (guidelines and any(Radius(entry["path"]).measured for entry in files))
    changed = {entry["path"] for entry in files}
    tree = tree_at_head(resolved, listing, third_party, changed, files) if read else None
    if guidelines:
        _links_unread(files, excluded, lambda path: in_review(path, scan, third_party))
    # Who uses the changed code, and what the added lines call, as the guidelines read them: from the code map where
    # codegraph built one, kept on the evidence for the rule that reads it too; else as `callers_of` and `callees_of`
    # read them. Imported here: the map reads this module.
    callers, callees, mapped = "", "", None
    if guidelines:
        from .codemap import built, callees_text, callers_text

        mapped = built(resolved, tree, files, whole=base is None)
        callers = callers_text(mapped, tree, files, excluded)
        callees = callees_text(mapped, tree, [entry for entry in files if entry["quotable"]])  # those a guideline reads
    return {
        "status": "success",
        "preflight": resolved,
        "files": files,
        "diff": block,
        "blast": radius(tree, files, read=read, asked=guidelines),
        "callers": callers,
        "callees": callees,
        "tree": tree,
        **({"codemap": mapped} if guidelines else {}),
        "whole": base is None,
        "scope": list(scope),
        "exclude": list(exclude),
        "unmatched": _unmatched((*scope, *exclude), [entry["path"] for entry in listed], listing),
        "base_texts": base_texts,
        "parts": parts,
        "left_out": left_out,
        "skipped": excluded,
        "unscanned": unscanned,
        "ignored": ignored,
        "untracked": away,
        "outside": outside,
    }


def _read_change(
    resolved: dict,
    entries: list[dict],
    scope: Sequence[str],
    *,
    guidelines: bool,
    diff_cap: int,
    skip: Sequence[str],
    held: Collection[str] = (),
) -> tuple[list[Entry], str, dict[str, str], int, list[list[str]]]:
    """Each entry's diff, as the rules read it, and the block the guidelines read, as `shown_to_guidelines` builds it.
    Where a guideline reads the change, each Python hunk `widens` names is read within the function or class around it,
    as Claude Code's review reads the enclosing function of each hunk: git's three lines showed an edit deep in a method
    without its `def`, its arguments or its other branches. The context never costs a file its reading, as the block
    counts it: a file widening pushes past `diff_cap`, or past `WIDEN_CAP_CHARS`, is read again as git prints it, and so
    is every widened file where the block leaves out a file the change keeps. Measured over this repository's last 31
    commits, the widened Python diffs were 1.7 times git's and one file of 191 went past the cap; measured by review, a
    total of the raw diffs, a skip-listed lockfile's among them and the framing uncounted, read whole changes as git
    prints them that the widened block held. The added lines, all the rules read, are the same either way."""
    wide = [at for at, entry in enumerate(entries) if guidelines and widens(entry, skip)]
    diffs = _diffs(resolved, entries, scope, frozenset(wide))
    over = {at for at in wide if len(diffs[at]) > min(diff_cap, WIDEN_CAP_CHARS)}
    _narrowed(resolved, entries, diffs, sorted(over))
    shown = {"shown": guidelines, "scope": scope, "held": held}
    files, block, excluded, left_out, parts = shown_to_guidelines(entries, diffs, diff_cap, skip, **shown)
    if left_out and (rest := [at for at in wide if at not in over]):
        _narrowed(resolved, entries, diffs, rest)
        files, block, excluded, left_out, parts = shown_to_guidelines(entries, diffs, diff_cap, skip, **shown)
    return files, block, excluded, left_out, parts


def _diffs(resolved: dict, entries: list[dict], scope: Sequence[str], wide: frozenset[int]) -> list[str]:
    """Each entry's whole diff, in order, those `wide` numbers within the function around each hunk: under `--all`
    one call for them all, every file added and so whole already, else one call a file, `GIT_WORKERS` at a time."""
    if not resolved["base"]:  # every file is added: one call reads them all
        return whole_diffs(resolved, entries, scope)
    with ThreadPoolExecutor(max_workers=GIT_WORKERS) as pool:  # git processes to wait on: threads suffice
        return list(pool.map(lambda at: _diff(resolved, entries[at], at in wide), range(len(entries))))


def _narrowed(resolved: dict, entries: list[dict], diffs: list[str], at: Sequence[int]) -> None:
    """The diffs `at` numbers read again as git prints them, in place, `GIT_WORKERS` at a time."""
    if at:
        with ThreadPoolExecutor(max_workers=GIT_WORKERS) as pool:
            for index, diff in zip(at, pool.map(lambda index: _diff(resolved, entries[index], False), at), strict=True):
                diffs[index] = diff


def _diff(resolved: dict, entry: dict, functions: bool) -> str:
    """`diff_of` for one listed entry."""
    return diff_of(resolved, entry["path"], entry.get("old", ""), functions=functions)
