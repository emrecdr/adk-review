"""The reviewer's own release: its version, as the installed distribution or a checkout's `pyproject.toml` names it, and
the commit a checkout runs from. Asked by the owner: each review names what made it, and the screen names it too.

One version, `MAJOR.MINOR.PATCH` as Semantic Versioning reads it, is released with each merge to `main` and tagged
`vX.Y.Z`; the reviewer and its front end carry the same number. A checkout names its commit as well, since work between
two releases runs under the last one's number; an installed copy holds no `.git` beside its code and names the number
alone.
"""

from __future__ import annotations

import tomllib
from importlib import metadata
from pathlib import Path

from .git import GitError, read_only

#: The folder the reviewer's package sits in: a checkout's root, which holds `.git` and `pyproject.toml`, or the folder
#: of an installed copy's environment, which holds neither.
ROOT = Path(__file__).resolve().parents[2]
#: The distribution `adk-review` is installed from, whose version a run names.
DISTRIBUTION = "adk-review"


def installed(name: str) -> str | None:
    """A package's installed version, read from its metadata alone: a rules-only review's key imports no engine."""
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def version() -> str:
    """The reviewer's version: the installed distribution's, as `adk-review` is installed, else the project's own
    `pyproject.toml`'s, as a clone runs it. What a pipeline that pins the reviewer names in its log, and the JSON
    beside each review."""
    if found := installed(DISTRIBUTION):
        return found
    try:
        return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    except OSError, KeyError, tomllib.TOMLDecodeError:
        return "unknown"


def commit() -> str | None:
    """The commit a checkout runs from, whole; None for an installed copy, which holds no `.git` beside its code, and
    where git cannot say. Asked of git read-only, under a review's own environment."""
    if not (ROOT / ".git").exists():
        return None
    try:
        code, sha = read_only(str(ROOT), "rev-parse", "--verify", "--quiet", "HEAD^{commit}", ok=(0, 1))
    except GitError:
        return None
    return sha if code == 0 and sha else None
