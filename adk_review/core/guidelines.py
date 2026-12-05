"""What a guideline is: one thing a model judges in a change, one class in one file of `judge/guidelines/`.

A guideline is the model's half of a review as a rule is the code's: a rule decides, a guideline gives a model its role
and asks it to judge. Its file holds only what makes it this guideline — its id, a title, the role, a thinking budget,
and whether its findings are a cleanup. The instruction around the role, the schema, the fences around the change and
the reading back are the same for every guideline, and live in `judge/agents.py`. Pure: no ADK, nothing run.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from .findings import Severity
from .profiles import guideline_id

#: Ids no guideline takes: each is a role of the reviewer's own, whose model `[models]` names by its key, the
#: verifier's or every role's fallback. Read by the sixth review: a guideline `verifier` shared `--verify`'s setting.
RESERVED_IDS = frozenset({"verifier", "fallback"})


@dataclass(frozen=True)
class Models:
    """The model a guideline runs on, one field for each arm: `Models(copilot="claude-sonnet-4")`. An arm left blank
    runs on config.toml's `[models] model`, and `[models.guidelines]` or `--guideline-model` overrides both. Asked by
    the owner: a guideline may name its own model. A name is one arm's, so the file names one per arm."""

    copilot: str = ""
    gemini: str = ""


class Guideline:
    """One guideline: a subclass in a file of its own under `judge/guidelines/`, named after the file."""

    #: Lower-case words joined by hyphens, the file's name with `_` for `-`: `security.py` holds `security`.
    id: ClassVar[str]
    #: What it judges, in a few words, as `--list-checks` prints it.
    title: ClassVar[str]
    #: The instruction's opening sentences: who the model is, and what it judges the change for.
    role: ClassVar[str]
    #: Tokens of thinking the model may spend before it answers, on a provider that has the lever; Copilot has none.
    thinking_budget: ClassVar[int]
    #: Whether its findings change how code reads and never what it does, as a simplify pass's do: a handoff lists them
    #: apart, under what a tidy keeps, and holds one back where a defect at major or above names the same lines. One
    #: its model rates major or above is a defect there all the same: the scale it is given calls a major a real bug.
    cleanup: ClassVar[bool] = False
    #: The model it runs on, by arm; blank runs on everyone's.
    models: ClassVar[Models] = Models()
    #: Whether it judges the change against the work items a pull request links, `--work-items`, shown beside the
    #: change: a review given no work item never runs it, since its silence would read as a change that meets them.
    reads_work_items: ClassVar[bool] = False
    #: The most severe a finding of it is reported: one its model rates above is lowered to this.
    most_severe: ClassVar[Severity] = "blocker"
    #: Whether it labels each claim the pull request and its work items make, `--pull-request` and `--work-items`, as a
    #: checklist, and reports no finding (`core/intent.py`): a review given no claim never runs it, and the checklist
    #: never decides the verdict.
    checklist: ClassVar[bool] = False

    @property
    def check_id(self) -> str:
        """The check's id, as `config.toml`, the flags and the report spell it: `guideline.security`."""
        return guideline_id(self.id)
