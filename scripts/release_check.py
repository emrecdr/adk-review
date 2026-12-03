"""Does this commit carry a version no earlier commit was released as? CI runs it on `main`, offline.

Asked by the owner: one version, `MAJOR.MINOR.PATCH`, released with each merge to `main` and tagged `vX.Y.Z` there. A
version whose tag marks another commit was not bumped: the check fails, exit 1, and names the commands that bump it.
Untagged, the version is new; tagged on this very commit, it is the release itself. Either passes, exit 0.

    uv run python scripts/release_check.py [repo]
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

from adk_review.collect.git import GitError, read_only

ROOT = Path(__file__).resolve().parents[1]

#: How the version moves, the reviewer's and its front end's alike: `patch`, `minor` or `major`, as the change asks.
BUMP = "uv version --bump patch, then uv version --bump patch --package adk-review-tui"


def _commit(repo: Path, revision: str) -> str | None:
    """The commit `revision` names in `repo`, or None where it names none."""
    code, sha = read_only(str(repo), "rev-parse", "--verify", "--quiet", "--end-of-options", revision, ok=(0, 1))
    return sha if code == 0 and sha else None


def main(argv: list[str] | None = None) -> int:
    """0 where the version is new or released as this commit, 1 where its tag marks another, 2 where none is read."""
    given = sys.argv[1:] if argv is None else argv
    repo = Path(given[0]) if given else ROOT
    try:
        version = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        head = _commit(repo, "HEAD^{commit}")
        tagged = _commit(repo, f"refs/tags/v{version}^{{commit}}")
    except (OSError, KeyError, tomllib.TOMLDecodeError, GitError) as error:
        print(f"release check: no version read in {repo}: {error}", file=sys.stderr)
        return 2
    if tagged is None:
        print(f"release check: v{version} is new. Tag this commit as v{version} once it is on main.")
        return 0
    if tagged == head:
        print(f"release check: v{version} marks this commit.")
        return 0
    print(
        f"release check: Tag v{version} already marks commit {tagged[:7]}. Bump the version: {BUMP}",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
