"""The pull request a review is for, as Azure DevOps answers its Get Pull Request call, which the terminal front end
writes for `--pull-request FILE`, or a pipeline's own step: its title and its description, the claims
`guideline.intent` checks the change against, people's words it weighs and never obeys. The reviewer reads the file
alone and makes no call."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PullRequestText:
    """What the pull request says of itself: its title and its description, Markdown as Azure DevOps keeps it."""

    title: str = ""
    description: str = ""


#: No pull request read: what a review without `--pull-request` reads.
NO_PULL_REQUEST = PullRequestText()

#: What a refusal of the file asks for.
_NAME_IT = "Name the file the front end wrote, or leave the flag out"


def read_pull_request(path: str) -> PullRequestText:
    """The title and the description the file at `path` holds, as Azure DevOps answered, or GitHub, whose `body` is
    the description, or a sentence for anything else, before the review runs. A field the answer leaves out, as it
    leaves out an empty description, reads as empty."""
    try:
        answer = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except RecursionError:
        raise ValueError(f"--pull-request {path}: nested deeper than Azure DevOps answers. {_NAME_IT}") from None
    except (OSError, ValueError) as exc:
        raise ValueError(f"--pull-request {path}: {getattr(exc, 'strerror', None) or exc}. {_NAME_IT}") from None
    # GitHub names the description `body`, as `gh pr view --json title,body` writes it: read, it lost every claim.
    keys = ("title", "description" if not isinstance(answer, dict) or "description" in answer else "body")
    fields = [answer.get(key) if isinstance(answer, dict) else None for key in keys]
    if not isinstance(answer, dict) or any(value is not None and not isinstance(value, str) for value in fields):
        raise ValueError(f"--pull-request {path}: no pull request with a title and a description as text. {_NAME_IT}")
    title, description = (value or "" for value in fields)
    return PullRequestText(title, description)
