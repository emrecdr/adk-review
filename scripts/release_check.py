"""Does this commit carry a version no earlier commit was released as? CI runs it on `main`, offline.

Asked by the owner: one version, `MAJOR.MINOR.PATCH`, released with each merge to `main` and tagged `vX.Y.Z` there. A
version whose tag marks another commit was not bumped: the check fails, exit 1, and names the commands that bump it.
Untagged, the version is new; tagged on this very commit, it is the release itself. Either passes, exit 0.

    uv run python scripts/release_check.py [repo]
"""

from __future__ import annotations

import sys
from pathlib import Path

from adk_review.collect.git import GitError
from adk_review.collect.release import commit_at, project_version

ROOT = Path(__file__).resolve().parents[1]

#: How the version moves, the reviewer's and its front end's alike: `patch`, `minor` or `major`, as the change asks.
BUMP = "uv version --bump patch, then uv version --bump patch --package adk-review-tui"


def main(argv: list[str] | None = None) -> int:
    """0 where the version is new or released as this commit, 1 where its tag marks another, 2 where none is read."""
    given = sys.argv[1:] if argv is None else argv
    repo = Path(given[0]) if given else ROOT
    if (version := project_version(repo)) is None:
        print(f"release check: {repo / 'pyproject.toml'} names no version", file=sys.stderr)
        return 2
    try:
        head, tagged = commit_at(repo), commit_at(repo, f"refs/tags/v{version}")
    except GitError as error:
        print(f"release check: git cannot read {repo}: {error}", file=sys.stderr)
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
