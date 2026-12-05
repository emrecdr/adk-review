"""Intent: whether the change does what its pull request and its work items say it does, claim by claim."""

from __future__ import annotations

from ...core.guidelines import Guideline


class Intent(Guideline):
    """Asked by the owner: a review that reads the pull request's own words and says, for each thing they say the
    change does, whether it does it. Code numbers the claims and holds a label's quote to the diff. The checklist never
    decides the verdict: read by research, no product or study measures how often such a label is right, and a claim
    the diff does not show may be done by code the change left alone."""

    id = "intent"
    title = "whether the change does what its pull request says"
    role = (
        "You judge whether the change does what its pull request and its work items say it does: each numbered claim "
        "below, one by one."
    )
    thinking_budget = 4096
    checklist = True
