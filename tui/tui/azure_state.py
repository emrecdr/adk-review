"""What the front end keeps of Azure DevOps, in `azure.json` of the person's state folder: the pull request's address
a repository's branch was given, pasted once, the target of one the screen opened, and the thread each finding was
posted as.

No secret is kept: the screen gives a pull request's own address, never the text a person pasted, which can hold a
credential. What is kept is a convenience. A missing or damaged file reads as empty, and the thread's own text, its
mark, is what stops a second post."""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import config
from .azure import PullRequest


def _file() -> Path:
    """Where it is kept: read from the config each time, so the state folder a test names is the one written."""
    return config.STATE_DIR / "azure.json"


def _kept() -> dict[str, dict[str, dict]]:
    """The file's tables, each entry kept only where it is what was written: an address and a target are text, and a
    thread a whole number, which a `bool` is not."""
    try:
        raw = json.loads(_file().read_text(encoding="utf-8"))
    except OSError, ValueError:  # missing, unreadable, no JSON, or no UTF-8
        raw = None
    held = raw if isinstance(raw, dict) else {}
    kinds = {"pull_requests": str, "targets": str, "posted": int}
    return {name: _table(held.get(name), kind) for name, kind in kinds.items()}


def _table(raw: object, kind: type) -> dict[str, dict]:
    """A table of tables whose values are `kind`'s, with what is none of it left out."""
    if not isinstance(raw, dict):
        return {}
    return {
        outer: {name: value for name, value in inner.items() if type(value) is kind}
        for outer, inner in raw.items()
        if isinstance(inner, dict)
    }


def _keep(kept: dict[str, dict[str, dict]]) -> None:
    config.write_atomic(_file(), json.dumps(kept, indent=2, sort_keys=True) + "\n")


def _place(repo: str) -> str:
    """A repository's path as the file system reads it: on Windows, however its case and slashes are spelled, as
    everything else the front end keeps for a repository is kept."""
    return os.path.normcase(repo)


def pull_request_url(repo: str, branch: str) -> str:
    """The pull request's address kept for `branch` of the repository at `repo`, or `""`."""
    return _kept()["pull_requests"].get(_place(repo), {}).get(branch, "")


def pull_request_target(repo: str, branch: str) -> str:
    """The branch that the pull request opened for `branch` of the repository at `repo` merges into, or `""`, as for
    one whose address was pasted."""
    return _kept()["targets"].get(_place(repo), {}).get(branch, "")


def keep_pull_request_url(repo: str, branch: str, url: str, target: str = "") -> None:
    """`url` kept for `branch` of `repo`, with its `target` where the screen read it; an empty one forgets it."""
    kept, place = _kept(), _place(repo)
    for table, value in (("pull_requests", url), ("targets", target)):
        held = kept[table].setdefault(place, {})
        if value:
            held[branch] = value
        else:
            held.pop(branch, None)
        if not held:
            del kept[table][place]
    _keep(kept)


def posted_threads(pr: PullRequest) -> dict[str, int]:
    """Each finding's thread in `pr`, by fingerprint, where this screen posted or found it: one read for a table."""
    return _kept()["posted"].get(pr.web, {})


def forget_posted(pr: PullRequest, fingerprint: str) -> None:
    """The finding `fingerprint` is no thread of `pr` any more: its thread was deleted there."""
    kept = _kept()
    if kept["posted"].get(pr.web, {}).pop(fingerprint, None) is not None:
        _keep(kept)


def keep_posted(pr: PullRequest, fingerprint: str, thread: int) -> None:
    """The finding `fingerprint` is thread `thread` of `pr`."""
    kept = _kept()
    kept["posted"].setdefault(pr.web, {})[fingerprint] = thread
    _keep(kept)
