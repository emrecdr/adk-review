"""The pull request a review is for, as Azure DevOps answers its Get Pull Request call, which the terminal front end
writes for `--pull-request FILE`, or a pipeline's own step: its title and its description, the claims
`guideline.intent` checks the change against, people's words it weighs and never obeys. The reviewer reads the file
alone and makes no call."""

from __future__ import annotations

from dataclasses import dataclass

from .answer import read_answer


@dataclass(frozen=True)
class PullRequestText:
    """What the pull request says of itself: its title and its description, Markdown as Azure DevOps keeps it."""

    title: str = ""
    description: str = ""


#: No pull request read: what a review without `--pull-request` reads.
NO_PULL_REQUEST = PullRequestText()

#: What the file holds where it is no pull request's answer.
_NO_TEXT = "no pull request with a title and a description as text"


def read_pull_request(path: str) -> PullRequestText:
    """The title and the description the file at `path` holds, as Azure DevOps answered, or GitHub, whose `body` is
    the description, or a sentence for anything else, before the review runs. A field the answer leaves out, as it
    leaves out an empty description, reads as empty."""
    return read_answer("--pull-request", path, "Azure DevOps answers", _said)


def _said(answer: object) -> PullRequestText:
    """The title and the description `answer` holds, or a `ValueError` where it holds no text for either."""
    # Read by review: the work items' file, or any object with neither field, read as a pull request that said nothing.
    if not isinstance(answer, dict) or not {"title", "description", "body"} & answer.keys():
        raise ValueError(_NO_TEXT)
    # GitHub names the description `body`, as `gh pr view --json title,body` writes it: read, it lost every claim.
    fields = [answer.get(key) for key in ("title", "description" if "description" in answer else "body")]
    if any(value is not None and not isinstance(value, str) for value in fields):
        raise ValueError(_NO_TEXT)
    title, description = (value or "" for value in fields)
    return PullRequestText(title, description)
