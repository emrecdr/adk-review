"""Textual front-end shell (`adk-review-tui`) implementing the cascading Chain of Selects."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import subprocess
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, NamedTuple
from urllib.parse import quote

from markdown_it import MarkdownIt
from rich.cells import cell_len, set_cell_size
from rich.markdown import Markdown as RichMarkdown
from rich.padding import Padding
from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding, BindingType
from textual.command import Provider
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.notifications import SeverityLevel
from textual.screen import ModalScreen, Screen
from textual.widget import Widget
from textual.widgets import (
    Button,
    Collapsible,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    Markdown,
    OptionList,
    RichLog,
    Select,
    SelectionList,
    Static,
    Switch,
    TabbedContent,
    TabPane,
)
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from adk_review.collect.release import commit, version
from adk_review.core.text import kinds_of, squash
from adk_review.deliver.report import one_line, released, unhidden
from adk_review.deliver.threads import OPEN_STATUSES, OpenThread
from adk_review.deliver.threads import as_data as threads_data
from adk_review.deliver.work_items import WorkItems, work_items_of

from .azure import (
    Listed,
    Place,
    PullRequest,
    draft,
    files_link,
    line_link,
    parse_pr_url,
    remote_names,
    suggestion_note,
    thread_link,
)
from .azure_client import (
    INBOX_PAGE,
    INBOX_PAGES,
    AzLogin,
    AzureError,
    Client,
    Credential,
    PullRequestHead,
    post_comment,
)
from .azure_state import (
    forget_posted,
    keep_posted,
    keep_pull_request_url,
    posted_threads,
    pull_request_target,
    pull_request_url,
)
from .clipboard import copy_text
from .commands import ReviewCommandProvider
from .config import RepoPreset, RootDir, TuiConfig, load_tui_config, save_repo_preset
from .divider import Divider
from .findings import (
    FindingRow,
    filter_findings,
    format_finding_detail,
    load_report,
    saved_baseline,
)
from .git_sync import (
    BranchInfo,
    ProjectInfo,
    SyncStatus,
    commit_of,
    discover_projects,
    fast_forward_local_branch,
    fetch_remote,
    file_lines,
    inspect_branch_sync,
    list_branches,
    preferred_base_branch,
    read_change,
    remote_urls,
)
from .modals import (
    CommentModal,
    ConfirmPostModal,
    DivergedBranchModal,
    ExplainCheckModal,
    NoLineModal,
    OpenPullRequestModal,
    SyncBranchModal,
)
from .opener import open_file
from .options import (
    OPTION_DESCRIPTIONS,
    ProfileOption,
    ReviewMode,
    ReviewSelection,
    baseline_path,
    build_review_argv,
    fail_on_choices,
    format_cli_command,
    load_profile_options,
    make_output_dir,
    models_line,
    parse_csv_checks,
    parse_csv_paths,
    parse_diff_cap,
    promote_baseline,
    review_command,
)
from .styles import APP_CSS, literal

#: Said where the findings shown are of no commit, as a review of what is staged: a line is linked to, and a comment
#: placed, in a commit the pull request holds.
NO_COMMIT = "This review read no commit. Review the pull request's branch, then try again."
NO_LINE = "This finding names no line."
NOT_POSTED = "The comment was not posted. Press c to open your text again."
#: The panels, in their steps' order: each docks as a chip while minimized.
PANELS = ("#root-box", "#repo-box", "#head-box", "#base-box", "#paths-pane", "#profile-pane", "#output-options-pane")
#: What leads a docked panel's chip: the mark Textual's Collapsible draws for a folded section.
DOCKED = "\u25b6"
#: The columns a chip takes beside its label: Textual measures a button as its label and a column either side, and
#: the dock's style puts two between chips. Read by review: counted without them, the sixth chip of a 100-column
#: screen started at its last column.
DOCK_GAP = 2 + 2


#: The fewest characters of a choice a chip keeps with its step's name: below it, the names give way to the choices.
DOCK_NAMED_MIN = 10

#: The seconds after a run starts in which a press of its button stops nothing: Textual takes a second press only
#: 0.2 s after the first, and a double click or a held Enter came later, and stopped the run it had started.
STOP_GRACE_S = 1.0


class Panel(NamedTuple):
    """One panel as the screen names it: its selector, its step's number, its title, the dock's name for it, and the
    choice made in it."""

    selector: str
    number: int
    title: str
    name: str
    choice: str

    @property
    def heading(self) -> str:
        """Its title as the panel and its tooltip read it: `2. Branch Under Review [main]`."""
        return f"{self.number}. {self.title} [{self.choice}]"


def _dock_labels(docked: Sequence[Panel], width: int) -> list[str]:
    """Each docked panel's chip, `▶ 2 Review: main`, on one line of `width` terminal columns, in the first form that
    fits: the step's number, name and choice, each choice keeping `DOCK_NAMED_MIN` columns; the number and the choice;
    the number alone. The choices are cut the longest first, and each chip's tooltip names its panel. Measured: at 100
    columns the names left 13 columns for six choices. Read by review: a character a terminal draws two columns wide
    counted as one, and seven chips at 80 columns ran past the screen in the shortest form there was."""
    choices = [panel.choice for panel in docked]
    for named in (True, False):
        leads = [f"{DOCKED} {p.number} {p.name}: " if named else f"{DOCKED} {p.number} " for p in docked]
        room = width - 2 - sum(cell_len(lead) + DOCK_GAP for lead in leads)  # the dock's padding, and each gap
        cut = _fitted(choices, room)
        kept = all(cell_len(s) >= min(cell_len(f), DOCK_NAMED_MIN) for s, f in zip(cut, choices, strict=True))
        if sum(map(cell_len, cut)) <= room and (kept or not named):
            return [lead + short for lead, short in zip(leads, cut, strict=True)]
    return [f"{DOCKED} {panel.number}" for panel in docked]


def _fitted(choices: list[str], room: int) -> list[str]:
    """`choices` cut, the longest first, so together they take at most `room` terminal columns where each can keep 4:
    an ellipsis ends one that was cut. A step's number and name are never cut."""
    cap = max(map(cell_len, choices), default=0)
    while cap > 4 and sum(min(cell_len(choice), cap) for choice in choices) > room:
        cap -= 1
    return [choice if cell_len(choice) <= cap else set_cell_size(choice, cap - 1) + "\u2026" for choice in choices]


#: What Ctrl+Y says on a tab that holds no text of its own, where running a review is not the whole answer: each true
#: whether the tab's switch is on or off, since the last review may have run with it off.
NOTHING_TO_COPY = {
    "tab-findings": "No finding to copy. Run a review, or change the filters above the table.",
    "tab-comment": "No comment to copy yet. Run a review with the comment switched on.",
    "tab-handoff": "No hand-off to copy yet. Run a review with the hand-off switched on.",
    "tab-pr": "Nothing read yet. Choose a pull request, then press Read Comments and Work Items.",
}


#: The last lines a run that wrote no report said, shown in the report's place: read by review, a run cut short
#: repeated its every progress line there, and its last is what it said as it ended.
NO_REPORT_LINES = 20
#: How each tier of a finding's row is drawn in the table: one older than the change or resolved steps back, in weight
#: and strike, never in color alone; New and Unchanged, open still, are drawn plain. Read by an outside audit: every
#: tier read alike.
TIER_STYLES = {"Old": "dim", "Resolved": "dim strike"}
#: The most of a line the banner shows, a run's error line or git's among them.
BANNER_CHARS = 300
#: How long a second `q` quits over a comment not posted yet, in seconds.
QUIT_AGAIN_S = 5
#: The tabs a review's own files fill, by the flag that writes each, and what each says where none was written.
WRITTEN = {"comment": "3. Author Comment", "handoff": "4. Agent Handoff"}
_NONE_WRITTEN = "*No `--{flag}` generated yet.*"
#: What the Findings tab says where it holds no review's verdict: no review run yet, or a report it could not read.
RUN_FIRST = "Run a review to see its findings."
#: What the Findings tab says of a saved review of the target that kept no finding: an older review, never the last.
SAVED_NONE = "The saved review of this target has no findings. Press Ctrl+R to review it as it stands."


class _Report(RichMarkdown):
    """A review's report as Rich draws Markdown: asked by the owner, formatted as the comment's tab draws it. Rich,
    not Textual's widget there: measured, that took 105 seconds over a report of 12,000 lines, the screen still, and
    Rich 0.6. Its HTML reads as text, since Rich's parser dropped a tag, `<repo>` among them, and a line of one whole;
    and no link opens on a click, as none in a model's words does."""

    def __init__(self, text: str) -> None:
        super().__init__("", hyperlinks=False)
        # Rich's own parse, with HTML off: it names no option for it. Read by its version's test if it changes.
        self.markup = text
        self.parsed = MarkdownIt("commonmark", {"html": False}).enable("strikethrough").enable("table").parse(text)


class _ReportLog(RichLog):
    """The Report tab's log, which draws what it says once, across its width: asked by the owner, the report was drawn
    80 columns wide at any width. A RichLog draws each line at the width it has then, and a hidden tab has none, so a
    text said while another tab shows, as after a review that kept findings, is drawn when its tab is shown. A later
    width leaves it as drawn, as the owner chose: read by a code review, a redraw at each width threw the reader to
    the end, and drew a report of 12,000 lines in over a second each time."""

    _waiting: _Report | str = ""

    def say(self, said: _Report | str) -> None:
        """`said` drawn across the log now, or when its tab is shown; "" clears it."""
        self.clear()
        self._waiting = said
        self._drawn(self.size.width)

    def on_resize(self, event: events.Resize) -> None:
        self._drawn(event.size.width)

    def _drawn(self, width: int) -> None:
        """What waits drawn, where the log has a width to draw it at."""
        if self._waiting and width:
            said, self._waiting = self._waiting, ""
            self.write(
                said, expand=True, scroll_end=False
            )  # at its verdict: read by a code review, it opened at its end


@dataclass(frozen=True)
class _Opening:
    """A pull request being opened: the clone of its repository, the remote that names it, and what it merges. Applied
    where that clone's branches are listed, so the fetch, the lists and the address all run as a pick's do."""

    path: str
    remote: str
    head: PullRequestHead
    pr: PullRequest


#: The longest line of one comment the comments' tab draws: the hand-off quotes it whole.
THREAD_LINE_CHARS = 500
#: The line under each heading of the pull request's tab.
RULE = "\u2500" * 44


#: The kind of the file that keeps a pull request's title and description, for guideline.intent: read as it opens,
#: and with its comments and work items.
SAID = "pull-request"
#: What each kind of file kept for the next review holds, as the screen names it.
HANDED_OFF = {
    "threads": "pull request's comments",
    "work-items": "pull request's work items",
    SAID: "pull request's title and description",
}


def _said(head: PullRequestHead) -> dict:
    """What `--pull-request` reads of a pull request: its title and its description."""
    return {"title": head.title, "description": head.description}


def _kept_for_handoff(folder: str, pr: PullRequest, kind: str, data: dict) -> Path:
    """`data` read from `pr` written for the next hand-off in the outputs `folder`, the person's own: it quotes
    people's words. The file's name is the pull request's, so a review reads the same file each time it is read again:
    its `kind`, repository and number, and a hash of its address, since read by review, two organizations' pull
    requests of one name, or of names one in case or punctuation, wrote one file, and one's hand-off quoted the
    other's comments."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", pr.repository)[:40] or "repository"
    mark = hashlib.sha256(pr.web.encode("utf-8")).hexdigest()[:12]
    path = Path(folder).expanduser() / f"{kind}-{name}-{pr.number}-{mark}.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _work_items_read(answer: dict) -> tuple[dict, WorkItems]:
    """Azure DevOps' answer to the work items call, and the work items in it as `--work-items` reads them, read once,
    off the screen's loop: one the review would refuse is a `ValueError` here, said on the screen, never a file that
    stops the next review."""
    return answer, work_items_of(answer)


def _counted(number: int, noun: str) -> str:
    return f"{number or 'no'} {noun}{'' if number == 1 else 's'}"


def _told(count: int | None, kept: bool, what: str, noun: str) -> str:
    """One kind's part of the tab's status: how many were read, or that they were not read, or read and not kept:
    read by review, comments read and not kept were said to be quoted."""
    if count is None:
        return f"{what} not read"
    return _counted(count, noun) if kept else f"{what} not kept"


def _pr_entries(threads: Sequence[OpenThread], work: WorkItems) -> list[tuple[int, str, str]]:
    """What the pull request's tab draws, each line as its indent, its text and its style: a heading over each kind
    read; each thread, open or decided, by its place and status, each comment's author on a line of their own and its
    text under them; each work item by its number, kind and state, its title, and each text field's name and text; a
    blank line between two. Reported by the owner: drawn flat, a wrapped line began at the left edge, and no one could
    tell what belonged to which. The indent holds each wrapped line under what it belongs to."""
    entries: list[tuple[int, str, str]] = []
    if threads:
        entries += [(0, "Comment threads", "bold"), (0, RULE, "dim")]
        for thread in threads:
            place = f"{thread.file}, line {thread.line}" if thread.line else thread.file or "The whole pull request"
            entries.append((0, one_line(f"\u258c {place} \u00b7 {thread.status}"), "bold"))
            for author, text in thread.comments:
                entries += [(4, one_line(author or "someone"), "bold"), (6, one_line(text)[:THREAD_LINE_CHARS], "")]
            entries.append((0, "", ""))
    if work.items or work.unread:
        entries += [(0, "Work items", "bold"), (0, RULE, "dim")]
        for item in work.items:
            head = " \u00b7 ".join(part for part in (f"Work item {item.number}", item.kind, item.state) if part)
            entries += [(0, one_line(f"\u258c {head}"), "bold"), (2, one_line(item.title)[:THREAD_LINE_CHARS], "")]
            for label, text in item.texts:
                entries += [(4, one_line(label), "bold"), (6, one_line(text)[:THREAD_LINE_CHARS], "")]
            entries.append((0, "", ""))
        if work.unread:
            entries.append((0, f"{_counted(work.unread, 'linked work item')} could not be read.", ""))
    while entries and not entries[-1][1]:  # no blank line closes the tab
        entries.pop()
    return entries


#: Where an organization's calls go: every organization answers at dev.azure.com, one at visualstudio.com too.
ORIGIN = "https://dev.azure.com/{}"
#: The longest line of the open dialog's list of pull requests.
LISTED_CHARS = 160


def _cloned_projects(projects: Sequence[ProjectInfo]) -> dict[tuple[str, str], set[str]]:
    """The Azure DevOps projects the repositories here clone, each by its organization and name as a remote spells
    them, with the names of the repositories of it cloned here in lower case: one call a project lists them."""
    found: dict[tuple[str, str], set[str]] = {}
    spelled: dict[tuple[str, str], tuple[str, str]] = {}
    for project in projects:
        for url in remote_urls(project.path).values():
            if (names := remote_names(url, folded=False)) is None:
                continue
            key = (names[0].lower(), names[1].lower())
            spelled.setdefault(key, (names[0], names[1]))
            found.setdefault(key, set()).add(names[2].lower())
    return {spelled[key]: repositories for key, repositories in found.items()}


def _listed_line(listed: Listed) -> str:
    """One open pull request as the dialog lists it: its repository and number, its title and its author."""
    drafted = ", draft" if listed.draft else ""
    return one_line(f"{listed.pr.repository} #{listed.pr.number}  {listed.title}  ({listed.author}{drafted})")[
        :LISTED_CHARS
    ]


def _open_note(count: int, cloned: bool, failed: Sequence[str], capped: Sequence[str] = ()) -> str:
    """What the open dialog says of its list: how many, or why none, each project it could not read, and each whose
    list stopped at its last page, so an older pull request is missing from it."""
    if count:
        said = (
            f"{count} open pull request{'' if count == 1 else 's'} here, newest first. Choose one, or paste an address."
        )
    elif failed:  # read by review: none read was said to be none there
        said = "The open pull requests here could not be read. Paste an address."
    elif cloned:
        said = "The repositories here have no open pull request. Paste an address."
    else:
        said = "No repository here has an Azure DevOps remote. Paste an address."
    if capped:
        listed = INBOX_PAGES * INBOX_PAGE
        said += f" More are open in {', '.join(capped)}: only the newest {listed:,} per project are listed."
    return one_line(said + (f" Not read: {' '.join(failed)}" if failed else ""))[:BANNER_CHARS]


def _clone_of(projects: Sequence[ProjectInfo], wanted: tuple[str, str, str]) -> tuple[ProjectInfo, str] | None:
    """The first of `projects` with a remote that names the repository `wanted`, and that remote's name."""
    for project in projects:
        for name, url in remote_urls(project.path).items():
            if remote_names(url) == wanted:
                return project, name
    return None


def _remote_branch(branches: Sequence[BranchInfo], remote: str, branch: str) -> str | None:
    """The listed name of `remote`'s copy of `branch`, as git shortens it, or None where it is not listed."""
    names = (f"{remote}/{branch}", f"remotes/{remote}/{branch}")
    return next((b.name for b in branches if b.is_remote and b.name in names), None)


class ReleaseHeader(Header):
    """Textual's header with the release in the corner it keeps for a clock, the clock's empty space hidden by the
    stylesheet. Asked by the owner: no clock, which they never needed, and the version where they look; named beside
    the screen's name, it went unseen."""

    def compose(self) -> ComposeResult:
        yield from super().compose()
        yield Static("", id="header-release", markup=False)


class AdkReviewTuiApp(App[int]):
    """Interactive Textual front-end shell for `adk-review`."""

    TITLE = "adk-review-tui"
    CSS = APP_CSS
    COMMANDS: ClassVar[set[type[Provider] | Callable[[], type[Provider]]]] = App.COMMANDS | {ReviewCommandProvider}
    # Each action key goes first, wherever the focus is: in a text field Textual's own Ctrl+D deletes and Ctrl+X cuts.
    # None is a key a terminal sends as another, Ctrl+M as Enter, or one the classic Windows console keeps for itself:
    # Ctrl+A, Ctrl+C, Ctrl+F, Ctrl+M and Ctrl+V. Read by review: Ctrl+M folded nothing where a list had the focus.
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+r", "run_review", "Run Review", priority=True),
        Binding("ctrl+d", "run_dry", "Dry Run", priority=True),
        Binding("ctrl+x", "stop_review", "Stop Review", priority=True),
        # A finding's place in Azure DevOps: plain letters, which a text field takes as text, and which act on the
        # Findings tab alone, where the person sees the finding they open. Before the panels' keys, as the line under
        # the screen shows them in this order: read by an audit, last, they were past its edge at 120 columns.
        Binding("o", "open_lines", "Open Lines"),
        Binding("p", "open_pull_request", "Open in PR"),
        Binding("c", "comment", "Comment"),
        Binding("ctrl+t", "minimize_all", "Minimize", priority=True),
        Binding("ctrl+o", "restore_all", "Restore", priority=True),
        Binding("ctrl+y", "copy_active_tab", "Copy Tab", priority=True),
        Binding("f5", "refresh_repo", "Fetch"),
        Binding("1", "toggle_step(1)", "Step 1", show=False),
        Binding("2", "toggle_step(2)", "Step 2", show=False),
        Binding("3", "toggle_step(3)", "Step 3", show=False),
        Binding("4", "toggle_step(4)", "Step 4", show=False),
        Binding("5", "toggle_step(5)", "Step 5", show=False),
        Binding("6", "toggle_step(6)", "Step 6", show=False),
        Binding("7", "toggle_step(7)", "Step 7", show=False),
        # Read by an audit: a plain `q` closed the screen and the review it ran; it now quits only where none runs.
        # Textual's own Ctrl+Q quits whatever runs: read by a code review, a terminal that keeps Ctrl+Q, as VS Code's
        # does, then had no key that quits.
        Binding("q", "quit_when_idle", "Quit"),
    ]

    #: What a key starts that never runs behind a dialog: a review, a dry run, the sections folded, a tab copied. Not
    #: Stop, which must always reach a running review.
    #: What acts on the finding chosen, so only where the Findings tab shows it.
    ON_THE_FINDINGS_TAB = frozenset({"open_lines", "open_pull_request", "comment"})
    BEHIND_NO_DIALOG = ON_THE_FINDINGS_TAB | {
        "run_review",
        "run_dry",
        "minimize_all",
        "restore_all",
        "copy_active_tab",
        "command_palette",  # read by the final code review: its Run Review started a review behind the dialog
    }

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:  # noqa: ARG002 -- Textual's
        """No action key but Stop runs while a dialog is open. Measured: once the keys went first, Ctrl+R and Ctrl+D
        started a review behind the question a branch behind its remote raises, which they had not before."""
        if action in {"run_review", "run_dry"} and self._reviewing:  # the action says why where the branches load
            return False
        if action in self.ON_THE_FINDINGS_TAB and not self._on_findings_tab():
            return False
        if action == "stop_review":
            # Stop goes first while a review runs, and only then: with none running it stopped nothing and took
            # Ctrl+X, a text field's own cut, from every field. No comment opens while a review runs, so the key is
            # the comment editor's own too.
            return self._reviewing
        return not (action in self.BEHIND_NO_DIALOG and isinstance(self.screen, ModalScreen))

    def _run_waits(self) -> bool:
        """Whether a review or a dry run waits: while one runs, whose progress shows, and while a repository's branches
        and folders load, which a notice says. Read by review: the review's worker is exclusive, so Ctrl+R or Ctrl+D
        during a run stopped it and started another, its model calls spent again; a review started while a pick's
        fetch ran read the branches chosen in the last repository; and waiting said nothing."""
        if self._listing_for is not None and not self._reviewing:
            self.notify("The branches are loading. Run the review once they are listed.", timeout=4, markup=False)
        return self._reviewing or self._listing_for is not None

    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self.tui_config: TuiConfig = load_tui_config(config_path)
        self.profiles: list[ProfileOption] = load_profile_options()
        self.projects: list[ProjectInfo] = []
        self.branches: list[BranchInfo] = []
        self.findings_rows: list[FindingRow] = []
        self._filtered_findings: list[FindingRow] = []
        self._selected_finding: FindingRow | None = None
        self._reviewed: str | None = None  # the commit the findings' report reviewed: their lines are counted in it
        # The verdict that report reached, "" for one read whose verdict this screen does not know, None for none read:
        # no finding is "nothing found" only so
        self._verdict: str | None = None
        # The last lines the running review said on its error stream, its reason where it ends with no report.
        self._said: deque[str] = deque(maxlen=NO_REPORT_LINES)
        self._pull_request: PullRequest | None = None  # the address field's, where it reads as one
        self._address_read = ""  # the address field's text as last read: a paste puts more than one character past it
        self._pull_request_of: tuple[str, str] | None = None  # the repository and branch the field was restored for
        self._kept_address: str = ""  # what the state holds for that pair, so it is written when it changes alone
        self._posted_threads: dict[str, int] = {}  # the pull request's posted findings, read when it changes
        self._credential: Credential = AzLogin()  # the person's own `az` login, asked as a comment is posted or a pull
        # request opened, each on the person's click
        self._opening: _Opening | None = None  # a pull request being opened, applied as its clone's branches list
        self._opened: tuple[_Opening, str] | None = None  # one just chosen, and its head, told once the lists are
        # By what it is and the pull request's address, the file each read was written to, for the next hand-off.
        self._for_handoff: dict[tuple[str, str], Path] = {}
        self._pr_text: list[str] = []  # the pull request's tab as drawn, which Ctrl+Y copies there
        self._clients: dict[str, Client] = {}  # one a pull request, by its address: what it read once is kept
        self._drafts: dict[tuple[str, str, str], str] = {}  # an edit left for later: where it belongs, and its text
        self._commenting: bool = False  # a comment from its key to its answer: one at a time
        self._quit_asked = float("-inf")  # when `q` last said a comment waits: a second `q` soon after quits
        self.selected_root: RootDir = self.tui_config.root_dirs[0]
        self.selected_project: ProjectInfo | None = None
        self.selected_mode: ReviewMode = "branch"
        self.selected_head: str = ""
        self.selected_base: str = ""
        self._base_picked: bool = False  # the person chose the target: it stays for each branch they pick
        self.last_report_md: str = ""
        self.last_comment_md: str = ""
        self.last_handoff_md: str = ""
        self._written_files: dict[str, Path] = {}  # the comment's and the hand-off's files the tabs name, by flag
        self._progress: list[str] = []  # the progress tab's lines as written, for a copy: the log holds them wrapped
        self._suppress_branch_events: bool = False
        self._repo_loaded_path: str = ""
        self._syncing_paths: bool = False
        self._active_proc: asyncio.subprocess.Process | None = None
        self._reviewing: bool = False  # a review or a dry run in its worker, from its start to its end
        self._run_started = 0.0  # when the last run started, `time.monotonic()`: a press just after it stops nothing
        self._review_turns = 0  # each start and end of one: a summary read across either is not drawn
        self._listing_for: ProjectInfo | None = None  # the repository whose branches are loading, a fetch among it
        self._rows_target: tuple[str, str, str, str] | None = None  # the target whose own review the findings are
        self._prior = False  # whether the findings are a saved review's, read when a target was picked

    def has_multiple_roots(self) -> bool:
        """Whether more than one root workspace directory is configured."""
        return len(self.tui_config.root_dirs) > 1

    def _step(self, multi_index: int) -> int:
        """Visible step number, shifted down by 1 when the root workspace picker is hidden."""
        return multi_index if self.has_multiple_roots() else multi_index - 1

    def compose(self) -> ComposeResult:
        yield ReleaseHeader()
        # Reported by the owner: the screen listed another folder than the one they set, and named neither the file it
        # read nor the folder. Its first line names both.
        folders = ", ".join(root.path for root in self.tui_config.root_dirs)
        yield Static(
            f"Config: {self.tui_config.config_path}\nFolders of repositories: {folders}",  # each on a line of its own
            id="config-line",
            markup=False,
        )
        yield from self._compose_dock()
        yield from self._compose_chain_row()
        initial_msg = (
            "Select a root folder and repository to begin."
            if self.has_multiple_roots()
            else f"Workspace: {self.selected_root.path} | Select a repository to begin."
        )
        # No markup in what a repository, a branch, a path or a model wrote: Textual reads `[name]` in a string as a
        # tag. Read by review, and reproduced: a title lost the choice it names, "Branch Under Review [main]" drawn
        # with no branch, and a finding titled "The path [/tmp] is shared" raised `MarkupError` and ended the screen.
        yield Static(initial_msg, id="status-banner", markup=False)
        yield from self._compose_mid_row()
        yield Static("Select a repository to preview review scope.", id="selection-summary", markup=False)
        yield from self._compose_command_bar()
        yield from self._compose_output_tabs()
        yield Footer()

    def _compose_dock(self) -> ComposeResult:
        """The line a minimized panel docks into, as one compact chip that names its step and its choice: hidden while
        every panel is open."""
        with Horizontal(id="panel-dock", classes="hidden"):
            for selector in PANELS:
                yield Button("", id=f"dock-{selector[1:]}", compact=True, classes="dock-chip hidden")

    def _compose_chain_row(self) -> ComposeResult:
        root_classes = "chain-box" if self.has_multiple_roots() else "chain-box hidden"
        with Horizontal(id="chain-row"):
            with Collapsible(title="1. Root Workspace Folder", collapsed=False, id="root-box", classes=root_classes):
                yield Input(placeholder="Filter roots...", id="root-filter", classes="filter-input")
                yield OptionList(id="root-list", markup=False)
            with Collapsible(
                title=f"{self._step(2)}. Local Repository", collapsed=False, id="repo-box", classes="chain-box"
            ):
                yield Input(placeholder="Filter repos...", id="repo-filter", classes="filter-input")
                yield OptionList(id="repo-list", markup=False)
                # Where a review starts: the findings' tab, where the address field is, is a row high before one.
                yield Button("Open Pull Request", id="btn-open-pr", variant="default")
            with Collapsible(
                title=f"{self._step(3)}. Branch Under Review", collapsed=False, id="head-box", classes="chain-box"
            ):
                yield Input(placeholder="Filter branches...", id="head-filter", classes="filter-input")
                yield OptionList(id="head-list", markup=False)
            with Collapsible(
                title=f"{self._step(4)}. Target Branch", collapsed=False, id="base-box", classes="chain-box"
            ):
                yield Input(placeholder="Filter target branches...", id="base-filter", classes="filter-input")
                yield OptionList(id="base-list", markup=False)

    def _compose_mid_row(self) -> ComposeResult:
        with Horizontal(id="mid-row"):
            with Collapsible(title=f"{self._step(5)}. Path Scoping", collapsed=False, id="paths-pane"):
                with Horizontal(classes="path-lists-row"):
                    with Vertical(classes="path-col"):
                        yield Label("Include only folders:")
                        yield SelectionList[str](id="path-list")
                    with Vertical(classes="path-col"):
                        yield Label("Exclude folders:")
                        yield SelectionList[str](id="exclude-list")
                yield Input(
                    placeholder="Extra included paths (comma-separated, e.g. src/api,src/core)", id="extra-path"
                )
                yield Input(
                    placeholder="Extra excluded paths (comma-separated, e.g. tests,docs/reports)",
                    id="extra-exclude",
                )
            with (
                Collapsible(title=f"{self._step(6)}. Review Profile", collapsed=False, id="profile-pane"),
                VerticalScroll(),
            ):
                yield from self._compose_profile_controls()
            with (
                Collapsible(title=f"{self._step(7)}. Output Options", collapsed=False, id="output-options-pane"),
                VerticalScroll(),
            ):
                yield from self._compose_output_controls()

    def _compose_profile_controls(self) -> ComposeResult:
        d = self.tui_config.defaults
        mode_opts: list[tuple[str, str]] = [
            ("Branch diff (vs Target Branch)", "branch"),
            ("Staged index only (--staged)", "staged"),
            ("Whole repository at head (--all)", "all"),
        ]
        prof_opts = [(p.label(), p.name) for p in self.profiles]
        default_prof = d.profile if any(p.name == d.profile for p in self.profiles) else self.profiles[0].name
        yield Select(mode_opts, value="branch", allow_blank=False, id="mode-select")
        yield Select(prof_opts, value=default_prof, allow_blank=False, id="profile-select")
        yield Static(self._profile_detail(default_prof), id="profile-desc", classes="opt-desc", markup=False)
        yield Select(fail_on_choices(), value=d.fail_on, allow_blank=False, id="fail-on-select")
        with Horizontal(classes="budget-row"):
            yield Input(placeholder="--check IDs (optional, overrides profile)", id="check-input")
            yield Input(placeholder="--diff-cap (chars)", id="diff-cap-input")

    def _compose_output_controls(self) -> ComposeResult:
        d = self.tui_config.defaults
        yield from self._switch_row("sw-comment", d.comment, f"--comment: {OPTION_DESCRIPTIONS['comment']}")
        yield from self._switch_row("sw-handoff", d.handoff, f"--handoff: {OPTION_DESCRIPTIONS['handoff']}")
        yield from self._switch_row("sw-verify", d.verify, f"--verify: {OPTION_DESCRIPTIONS['verify']}")
        yield from self._switch_row("sw-cache", d.use_cache, f"--cache: {OPTION_DESCRIPTIONS['use_cache']}")
        yield from self._switch_row(
            "sw-previous", d.auto_previous, f"--previous: {OPTION_DESCRIPTIONS['use_previous']}"
        )

    @staticmethod
    def _switch_row(widget_id: str, value: bool, description: str) -> ComposeResult:
        with Horizontal(classes="opt-row"):
            yield Switch(value=value, id=widget_id, classes="opt-switch")
            yield Static(description, classes="opt-desc")

    def _compose_command_bar(self) -> ComposeResult:
        with Horizontal(id="cmd-bar"):
            with VerticalScroll(id="cli-scroll"):
                yield Static("adk-review ...", id="cli-preview", markup=False)
            # Asked by the owner: a row high, named short and one above the other, the room left to the command; the
            # line under the screen names their keys. One button runs a review and stops it: the two never act at once.
            with Vertical(id="cmd-buttons"):
                yield Button("Dry Run", id="btn-dry-run", variant="default", compact=True)
                yield Button("Run Review", id="btn-run", variant="success", compact=True)

    def _compose_output_tabs(self) -> ComposeResult:
        sev_opts = [("All severities", "all"), ("blocker", "blocker"), ("major", "major"), ("minor", "minor")]
        tier_opts = [
            ("All tiers", "all"),
            ("New", "New"),
            ("Unchanged", "Unchanged"),
            ("Old", "Old"),
            ("Resolved", "Resolved"),
        ]
        with TabbedContent(id="output-tabs"):
            with TabPane("1. Review Report", id="tab-report"):
                yield _ReportLog(id="report-log", wrap=True, highlight=True, markup=False, min_width=0)
            with TabPane("2. Findings Explorer", id="tab-findings"):
                # A row each, compact: read by an audit, at 80 columns by 24 rows their fixed heights of three left
                # the chosen finding's words under the footer.
                with Horizontal(id="findings-toolbar"):
                    yield Select(sev_opts, value="all", allow_blank=False, id="finding-sev-filter", compact=True)
                    yield Select(tier_opts, value="all", allow_blank=False, id="finding-tier-filter", compact=True)
                    yield Input(
                        placeholder="Search findings (file, check, title)...", id="finding-search", compact=True
                    )
                    yield Button(
                        "Explain Check", id="btn-explain-check", variant="default", disabled=True, compact=True
                    )
                with Horizontal(id="pr-bar"):
                    yield Input(
                        placeholder="Pull request address (Azure DevOps): paste it once for a branch",
                        id="pr-url",
                        compact=True,
                    )
                    yield Static("", id="pr-status", markup=False)
                yield Static("", id="findings-made", markup=False)
                yield DataTable(id="findings-table", cursor_type="row")
                yield Divider("#findings-table", "#finding-detail-scroll", id="findings-divider")
                with VerticalScroll(id="finding-detail-scroll"):
                    yield Static(RUN_FIRST, id="finding-detail", markup=False)
            # No link opens on a click: Markdown makes one of an address in a finding's words, which are a model's.
            for flag, title in WRITTEN.items():
                with TabPane(f"{title} (--{flag})", id=f"tab-{flag}"):
                    # Asked by the owner: the file itself, a click away, which the system opens. Named once written.
                    named = Button(Content(""), id=f"{flag}-file", compact=True, classes="file-line")
                    named.display = False
                    yield named
                    with VerticalScroll():
                        yield Markdown(_NONE_WRITTEN.format(flag=flag), id=f"{flag}-md", open_links=False)
            with TabPane("5. Live Progress & Git Log", id="tab-log"):
                yield RichLog(id="progress-log", wrap=True, highlight=True, markup=False)
            with TabPane("6. Pull Request", id="tab-pr"):
                # Its own ids: read by review, `pr-status` was the findings tab's, which took this line's words.
                with Horizontal(id="read-bar"):
                    yield Button("Read Comments and Work Items", id="btn-read-pr", variant="default")
                    yield Static("", id="read-status", markup=False)
                yield RichLog(id="read-log", wrap=True, markup=False)

    def on_mount(self) -> None:
        """Configure Findings Explorer columns, populate roots, and scan initial workspace."""
        table = self.query_one("#findings-table", DataTable)
        table.add_columns("Severity", "Tier", "Check", "Location", "Title", "Posted")
        # Asked by the owner: the release on the screen, as `--version` names it, so a person can tell which made a
        # review. Read here, not at import: the commit is git's answer, named once git gives it.
        self._show_release(f"v{version()}")
        self._name_commit()
        # Read by an audit, and reproduced: `focus()` waits a turn, and by then the scan had marked the list as loading,
        # which takes no focus, so the screen's own focus stayed on a chip of the hidden dock and the arrows moved
        # nothing. Set now, before the scan, it is held: a loading list keeps a focus it already has.
        self.set_focus(self._start_list())
        self._populate_roots(initial=True)

    def _start_list(self) -> OptionList:
        """The list the keys start on: the roots' where several show, else the repositories'."""
        return self.query_one("#root-list" if self.has_multiple_roots() else "#repo-list", OptionList)

    def _populate_roots(self, filter_text: str = "", *, initial: bool = False) -> None:
        root_list = self.query_one("#root-list", OptionList)
        root_list.clear_options()
        needle = filter_text.strip().lower()
        shown = [r for r in self.tui_config.root_dirs if not needle or needle in f"{r.label} {r.path}".lower()]
        for root in shown:
            root_list.add_option(Option(f"{root.label} ({root.path})", id=root.path))
        if not shown:
            return
        if not initial and self.selected_root in shown:
            root_list.highlighted = shown.index(self.selected_root)
            return
        root_list.highlighted = 0
        if initial:
            self._select_root(shown[0])

    def _select_root(self, root: RootDir) -> None:
        self._opening = None  # a pull request being opened waits for no listing the person's pick cancels
        self.selected_root = root
        self.workers.cancel_group(self, "git_load")
        self.workers.cancel_group(self, "branch_sync")
        self.workers.cancel_group(self, "folder_refresh")
        self._load_root_projects(root)

    @work(exclusive=True, group="root_scan")
    async def _load_root_projects(self, root: RootDir) -> None:
        repo_list = self.query_one("#repo-list", OptionList)
        repo_list.loading = True
        self._set_banner(f"Scanning repositories under {root.label} ({root.path})...")
        try:
            found = await asyncio.to_thread(discover_projects, root.path, self.tui_config.scan_depth)
        finally:
            self._set_loading(False, repo_list)
        # Read on the macOS runner: the scan ended as the screen closed, and filled a list that was gone, `NoMatches`.
        if self.selected_root != root or not self._has_dom("#repo-filter", "#repo-list"):
            return
        self.projects = found
        self._populate_repos(self.query_one("#repo-filter", Input).value, initial=True)

    def _populate_repos(self, filter_text: str = "", *, initial: bool = False) -> None:
        repo_list = self.query_one("#repo-list", OptionList)
        repo_list.clear_options()
        needle = filter_text.strip().lower()
        shown = [p for p in self.projects if not needle or needle in p.label().lower()]
        repo_list.add_options([Option(proj.label(), id=proj.path) for proj in shown])
        if not shown:
            # Read by an audit: a filter that matched nothing said the folder holds no repository at all.
            self._set_banner(
                f"No repository matches '{filter_text.strip()}'. Clear the filter to see every repository."
                if needle and self.projects
                else f"No Git repositories found under {self.selected_root.path}."
            )
            return
        if not initial and self.selected_project in shown:
            repo_list.highlighted = shown.index(self.selected_project)
            return
        repo_list.highlighted = 0
        if initial or self.selected_project is None:
            self._on_project_chosen(shown[0], picked=False)  # the screen's own pick, never fetched

    def _on_project_chosen(self, project: ProjectInfo, *, picked: bool = True) -> None:
        """`project` chosen: `picked` by the person, in the list or the palette, which fetches its new branches where
        `fetch_on_select` says so, or by the screen itself as it lists the repositories, which fetches nothing."""
        prev_path = self.selected_project.path if self.selected_project else ""
        again = bool(prev_path) and os.path.normcase(prev_path) == os.path.normcase(project.path)
        # Read by review, and reproduced: a pull request being opened outlived a pick that cancelled its clone's
        # listing, and was chosen when the person picked that repository again by hand. It is set after this call.
        self._opening = None
        self.workers.cancel_group(self, "branch_sync")
        self.workers.cancel_group(self, "folder_refresh")
        self.selected_project = project
        self._sync_repo_list_highlight(project.path)
        if not again:
            # Another repository: its own preset and folders, and none of the last one's branches, which the palette
            # would offer while its fetch runs. Read by review, and reproduced: picked again, as a fetch of its new
            # branches, a repository set every option back to its preset, a switch turned on among them.
            self._repo_loaded_path = ""
            self.branches = []
            # None of the last one's branches named while this one's fetch runs: read by an audit, the command line
            # named them, and a mode changed meanwhile read the last head in this repository.
            self.selected_head = self.selected_base = ""
            self._update_cli_preview()
            self._forget_pull_request()
            if prev_path:
                self._reset_outputs()
            self._apply_repo_preset(project.name)
        self._load_repo_branches(project, fetch=picked and self.tui_config.fetch_on_select, keep=again)

    def _sync_repo_list_highlight(self, repo_path: str) -> None:
        """Move `#repo-list` highlight onto `repo_path` when selected outside the list (e.g. Command Palette)."""
        repo_list = self.query_one("#repo-list", OptionList)
        target_key = os.path.normcase(repo_path)
        for idx in range(repo_list.option_count):
            if os.path.normcase(repo_list.get_option_at_index(idx).id or "") == target_key:
                repo_list.highlighted = idx
                break

    def _reset_outputs(self) -> None:
        """Clear prior repository outputs and tab readiness badges when switching repositories. Read by the fourth code
        review: a branch's sync clears them past its dialog and its update, where the screen may have closed."""
        if not self._has_dom("#output-tabs"):
            return
        self._report_says("")
        self.last_comment_md, self.last_handoff_md = self._shown(None, "comment"), self._shown(None, "handoff")
        self._hold([], None, None, "", None)

    def _apply_repo_preset(self, repo_name: str) -> None:
        preset = self.tui_config.projects.get(repo_name)
        d = self.tui_config.defaults
        prof = preset.profile if preset and preset.profile else d.profile
        if any(p.name == prof for p in self.profiles):
            self.query_one("#profile-select", Select).value = prof
        fail_on = preset.fail_on if preset and preset.fail_on else d.fail_on
        self.query_one("#fail-on-select", Select).value = fail_on
        self.query_one("#sw-comment", Switch).value = (
            preset.comment if preset and preset.comment is not None else d.comment
        )
        self.query_one("#sw-handoff", Switch).value = (
            preset.handoff if preset and preset.handoff is not None else d.handoff
        )
        self.query_one("#sw-verify", Switch).value = preset.verify if preset and preset.verify is not None else d.verify
        self.query_one("#extra-path", Input).value = ""  # the saved paths come back when the folders are listed
        self.query_one("#extra-exclude", Input).value = ""
        self.query_one("#check-input", Input).value = ", ".join(preset.checks) if preset else ""
        self.query_one("#diff-cap-input", Input).value = str(preset.diff_cap) if preset and preset.diff_cap > 0 else ""

    @work(exclusive=True, group="git_load")
    async def _load_repo_branches(
        self, project: ProjectInfo, *, fetch: bool = False, prune: bool = False, keep: bool = False
    ) -> None:
        """List `project`'s branches as the repository holds them, after a fetch where `fetch` says: with `--prune` at
        F5, the person's own; without it, removing nothing, as the person picks the repository. Measured on the
        owner's repositories, 5 of 13 lists were out of step with their remote. The fetch comes first and the branches
        are listed once, as F5 lists them: read by review, a listing before the fetch and one after cleared a review's
        findings that ended between the two, moved a highlight being moved, and let a branch chosen meanwhile be
        checked against its remote as it stood before. The branches chosen stay chosen after a fetch, or where `keep`
        says the person picked the same repository again, wherever they are still there. Nothing is fetched as the
        screen opens: read by review, and reproduced, opening it fetched the first repository of the root, and pruned
        a remote-tracking ref there."""
        self._listing_for = project
        try:
            await self._list_branches(project, fetch=fetch, prune=prune, keep=keep)
        finally:
            if self._listing_for is project:  # a later pick's worker may hold it already
                self._listing_for = None

    async def _list_branches(self, project: ProjectInfo, *, fetch: bool, prune: bool, keep: bool) -> None:
        """One pick's or F5's listing of `project`'s branches, its fetch first, and then its folders: a review waits
        for all of it. Read by review: the wait ended as the branches were drawn, while the folders still held the
        last repository's ticks, so a review started then ran with its `--path`."""
        head_list = self.query_one("#head-list", OptionList)
        base_list = self.query_one("#base-list", OptionList)
        said = "branches as the repository holds them"
        self._set_loading(True, head_list, base_list)
        try:
            if fetch:
                command = "git fetch --prune" if prune else "git fetch"
                self._set_banner(f"Running {command} on {project.name}...")
                self._log_progress(f"[{project.name}] {command} ...")
                fetch_res = await asyncio.to_thread(
                    fetch_remote, project.path, self.tui_config.fetch_timeout_s, prune=prune
                )
                if self.selected_project != project:
                    return
                said = fetch_res.message
                self._log_progress(f"[{project.name}] {said}")
                if not fetch_res.ok:
                    off = "" if prune else " fetch_on_select = false turns off the fetch at a pick."
                    self.notify(
                        f"{said}. The lists show the branches as the repository holds them. F5 fetches again.{off}",
                        severity="warning",
                        timeout=6,
                        markup=False,
                    )
            branches = await asyncio.to_thread(list_branches, project.path)
        finally:
            self._set_loading(False, head_list, base_list)
        if self._left(project, "#head-list", "#base-list"):
            return
        self.branches = branches
        head_default, base_default = self._defaults(project, branches, kept=prune or keep)
        opened, before = self._opened_branches(project, branches), self._target()
        if isinstance(opened, tuple):
            head_default, base_default = opened
        self.selected_head = head_default
        self._base_picked = self._base_picked and base_default == self.selected_base
        self.selected_base = base_default
        if isinstance(opened, tuple):
            if self._target() != before:
                self._reset_outputs()  # another target's results are never shown as this one's
            # Read by review, and reproduced: with its branch the one chosen already, the field kept another address.
            self._pull_request_of = None
        self._restore_pull_request()  # here, where the branch becomes the repository's own, and nowhere before
        self._render_branch_lists()
        self._set_banner(f"{project.name}: {said} | Head: {self.selected_head} | Base: {self.selected_base}")
        if isinstance(opened, str):
            self._set_banner(opened)
        await self._refresh_folders()
        if (shown := self._opened) is not None:
            self._opened = None
            await self._tell_opened(project, *shown)

    def _defaults(self, project: ProjectInfo, branches: Sequence[BranchInfo], *, kept: bool) -> tuple[str, str]:
        """The head and the base a listing of `project` chooses: those chosen, where `kept` and both are still there,
        else the branch checked out and the default target."""
        names = {b.name for b in branches}
        if kept and self.selected_head in names and self.selected_base in {*names, ""}:
            # F5 and a pick of the same repository keep the branches chosen where they are still there; a pick of
            # another takes its own. Read by review: F5 set them back to the branch checked out and the default
            # target; and, kept at every fetch, another repository took the last one's head and base.
            return self.selected_head, self.selected_base
        head = (
            project.branch
            if any(b.name == project.branch for b in branches)
            else (branches[0].name if branches else "HEAD")
        )
        return head, preferred_base_branch(project.path, list(branches), head, *self._wanted_bases(project, head))

    def _wanted_bases(self, project: ProjectInfo, head: str) -> tuple[str, str]:
        """The targets that come before any default, each `""` where there is none: the one of the pull request opened
        for `head`, then the one the person's last choice saved for the repository."""
        saved = self.tui_config.projects.get(project.name, RepoPreset())
        return pull_request_target(project.path, head), saved.base

    async def _tell_opened(self, project: ProjectInfo, opening: _Opening, head: str) -> None:
        """The banner naming the pull request now chosen, and, where its remote's branch here is not at its last push,
        the key that fetches it: a review would read the commits before it."""
        ref = f"refs/remotes/{opening.remote}/{opening.head.source}"
        here = await asyncio.to_thread(commit_of, project.path, ref)
        if self.selected_project != project or self.selected_head != head:
            return  # another pick meanwhile: this banner is no longer the screen's
        said = f"Pull request {opening.pr.number}: {head} into {self.selected_base} of {project.name}."
        if opening.head.status != "active":
            said += f" Its status is {opening.head.status}."
        if opening.head.commit and here != opening.head.commit:
            said += f" {head} is not at its last push, {opening.head.commit[:12]}: press F5 to fetch it."
        self._set_banner(said)

    def _is_head_branch(self, branch: BranchInfo) -> bool:
        """Whether `branch` (or its local/remote tracking counterpart) is Branch Under Review."""
        return self._head_test()(branch)

    def _head_test(self) -> Callable[[BranchInfo], bool]:
        """`_is_head_branch` with the head's local name looked up once, for a loop over every branch: profiled, the
        lookup made once a branch took most of a list's rebuild for 2,101 branches."""
        head = self.selected_head
        if not head:
            return lambda _branch: False
        local = next((b.local_name for b in self.branches if b.name == head), head)
        return lambda branch: branch.name == head or branch.local_name == local or branch.remote_name == head

    def _reconcile_base_against_head(self, repo: str, *, anew: bool = False) -> None:
        """Choose the Target Branch (`--base`) where there is none, where it is the Branch Under Review (`--head`), or
        `anew`, for another branch where the person chose no target. Read by an audit: with `main` checked out and no
        `develop`, the first other branch was the target, and stayed it for the branch picked next."""
        is_head = self._head_test()
        same = not self.selected_base or any(b.name == self.selected_base and is_head(b) for b in self.branches)
        if anew or same or self.selected_base == self.selected_head:
            candidates = [b for b in self.branches if not is_head(b)]
            wanted = self._wanted_bases(self.selected_project, self.selected_head) if self.selected_project else ()
            self.selected_base = preferred_base_branch(repo, candidates, self.selected_head, *wanted)
            self._base_picked = False

    def _render_branch_lists(self) -> None:
        if self.selected_project is not None:
            self._reconcile_base_against_head(self.selected_project.path)
        self._suppress_branch_events = True
        try:
            head_filter = self.query_one("#head-filter", Input).value.strip().lower()
            base_filter = self.query_one("#base-filter", Input).value.strip().lower()
            self._fill_branch_option_list("#head-list", head_filter, self.selected_head, exclude_head=False)
            self._fill_branch_option_list("#base-list", base_filter, self.selected_base, exclude_head=True)
        finally:
            self._suppress_branch_events = False
        self._update_cli_preview()

    def _fill_branch_option_list(self, selector: str, needle: str, active_name: str, *, exclude_head: bool) -> None:
        widget = self.query_one(selector, OptionList)
        widget.clear_options()
        is_head = self._head_test()
        shown = [
            b
            for b in self.branches
            if (not exclude_head or not is_head(b)) and (not needle or needle in b.label().lower())
        ]
        # In one call: measured by an audit, one at a time took 363 ms for 2,101 branches, on each key in a filter.
        widget.add_options([Option(branch.label(), id=branch.name) for branch in shown])
        if shown:
            widget.highlighted = next((n for n, branch in enumerate(shown) if branch.name == active_name), 0)

    @work(exclusive=True, group="branch_sync")
    async def _sync_chosen_branch(self, role: str, branch_name: str) -> None:
        project = self.selected_project
        if project is None:
            return
        repo = project.path
        info = next((b for b in self.branches if b.name == branch_name), None)
        if info is None:
            return
        if role == "base" and self._is_head_branch(info):
            self._set_banner("Target Branch cannot be the same as Branch Under Review.")
            return
        if info.is_remote:
            # As the remote holds it, never through a local copy of it. Read by review: with a local branch ahead of it,
            # `origin/x` reviewed the local one, its unpushed work and all.
            resolved = info.name
        else:
            status = await asyncio.to_thread(inspect_branch_sync, repo, info)
            if self.selected_project != project:
                return
            resolved = await self._resolve_sync_status(repo, role, info, status)
            if self.selected_project != project:
                return
        before = self._target()
        if role == "head":
            anew = resolved != self.selected_head and not self._base_picked
            self.selected_head = resolved
            self._reconcile_base_against_head(repo, anew=anew)
            self._restore_pull_request()  # another branch: its own pull request's address
        else:
            self.selected_base, self._base_picked = resolved, True
        if self._target() != before:
            self._reset_outputs()
        refreshed = await asyncio.to_thread(list_branches, repo)
        if self.selected_project != project:
            return
        self.branches = refreshed
        self._render_branch_lists()
        await self._refresh_folders()

    async def _resolve_sync_status(self, repo: str, role: str, info: BranchInfo, status: SyncStatus) -> str:
        """The ref to review for the local branch `info`: where it is behind its remote or apart from it, asked."""
        if status.kind == "behind":
            should_update = await self.push_screen_wait(SyncBranchModal(role, status))
            if should_update:
                outcome = await asyncio.to_thread(
                    fast_forward_local_branch, repo, status.local_branch, status.upstream_branch
                )
                self._log_progress(outcome.message)
                self._set_banner(outcome.message)
                severity = "information" if outcome.ok else "warning"
                self.notify(outcome.message, severity=severity, timeout=4, markup=False)
                return outcome.resolved_ref
            return status.local_branch
        if status.kind == "diverged":
            chosen_ref = await self.push_screen_wait(DivergedBranchModal(role, status))
            self._log_progress(f"Selected {chosen_ref} for diverged {role} branch")
            return chosen_ref
        return info.name

    def _target(self) -> tuple[str, str, str, str]:
        """What a review reads: the repository, the mode, and its branches."""
        repo = self.selected_project.path if self.selected_project else ""
        return repo, self.selected_mode, self.selected_head, self.selected_base

    def _path_selection_sets(
        self, project: ProjectInfo, path_list: SelectionList[str], excl_list: SelectionList[str], listed: set[str]
    ) -> tuple[set[str], set[str]]:
        """The folders ticked: the saved ones when a repository loads, else those ticked now. A saved path comes back
        once, ticked where it is a listed folder and typed where it is not. Read by review: it came back as both, so
        unticking it changed nothing, the typed copy still passed."""
        if self._repo_loaded_path != project.path:
            self._repo_loaded_path = project.path
            preset = self.tui_config.projects.get(project.name)
            paths, excludes = (preset.path, preset.path_exclude) if preset else ((), ())
            self.query_one("#extra-path", Input).value = ", ".join(p for p in paths if p not in listed)
            self.query_one("#extra-exclude", Input).value = ", ".join(p for p in excludes if p not in listed)
            return set(paths) & listed, set(excludes) & listed
        return set(path_list.selected), set(excl_list.selected)

    @work(exclusive=True, group="folder_refresh")
    async def _refresh_folders_worker(self) -> None:
        await self._refresh_folders()

    async def _refresh_folders(self) -> None:
        project = self.selected_project
        if project is None:
            return
        repo = project.path
        base = self.selected_base if self.selected_mode == "branch" else None
        head = self.selected_head or "HEAD"
        path_list = self.query_one("#path-list", SelectionList)
        excl_list = self.query_one("#exclude-list", SelectionList)
        path_list.loading = True
        excl_list.loading = True
        target = self._target()  # read by an audit: a slower read of an earlier head ended last, its folders listed
        turns = self._review_turns
        try:
            change = await asyncio.to_thread(read_change, repo, base, head, self.selected_mode)
        finally:
            self._set_loading(False, path_list, excl_list)
        if self._left(project, "#path-list", "#exclude-list") or self._target() != target:
            return
        listed = {folder for folder, _label in change.folders}
        chosen_paths, chosen_excludes = self._path_selection_sets(project, path_list, excl_list, listed)
        self._syncing_paths = True
        try:
            path_list.clear_options()
            excl_list.clear_options()
            for folder, label in change.folders:
                is_excl = folder in chosen_excludes
                path_list.add_option(Selection(Content(label), folder, folder in chosen_paths and not is_excl))
                excl_list.add_option(Selection(Content(label), folder, is_excl))
        finally:
            self._syncing_paths = False
        prev_file = baseline_path(repo, self.selected_base, self.selected_head, self.selected_mode)
        saved = await asyncio.to_thread(saved_baseline, prev_file)
        if self._left(project, "#output-tabs") or self._target() != target:
            return
        # Read by an outside audit: the badge said a prior baseline was there, never which. It names the commit the
        # saved review read, as the screen names a commit elsewhere, whatever the Findings tab shows.
        prev_badge = "prior baseline available" if saved is not None else "no prior baseline yet"
        if saved is not None and saved[1]:
            prev_badge = f"prior baseline {saved[1][:12]}"
        # Asked by the owner: what a review would read, told before it runs, as the review's own collector reads it.
        commits = "" if change.commits is None else f"{change.commits} commit(s), "
        by_kind = f" ({kinds})" if (kinds := kinds_of(change.statuses)) else ""
        files = f"{len(change.statuses)} changed file(s){by_kind} across {len(change.folders)} folder(s)"
        if self._review_turns == turns:  # read by review: a review that ended meanwhile had its verdict replaced
            self._set_banner(
                f"{project.name} ({self.selected_base or self.selected_mode} -> {self.selected_head}): "
                f"{change.refused or commits + files} | {prev_badge} | F5 fetches"
            )
        self._sync_prior_baseline_findings(saved)
        self._update_cli_preview()

    def _sync_prior_baseline_findings(self, saved: tuple[list[FindingRow], str | None, str | None, str] | None) -> None:
        """Populate or clear `2. Findings Explorer` from the saved `--previous` baseline of the target, None where there
        is none, unless it shows this session's own review of that target: one ended during the read included, as the
        caller checks after it. Read by an audit, and reproduced: F5 put an older saved review over a degraded one,
        which is never saved, and the tab said the review found nothing."""
        if self._rows_target != self._target():
            self._hold(*(saved or ([], None, None, "")), None, prior=True)

    def _hold(
        self,
        rows: list[FindingRow],
        reviewed: str | None,
        verdict: str | None,
        made: str,
        target: tuple[str, str, str, str] | None,
        *,
        prior: bool = False,
    ) -> None:
        """What the Findings tab holds, the review it came from, and its name, drawn: one place sets them together. Each
        caller has checked that the tabs are still there."""
        self.findings_rows, self._reviewed, self._verdict, self._rows_target = rows, reviewed, verdict, target
        self._prior = prior
        if not prior:  # read by an audit: a search typed over the last review's findings hid this one's blockers
            self.query_one("#finding-sev-filter", Select).value = "all"
            self.query_one("#finding-tier-filter", Select).value = "all"
            self.query_one("#finding-search", Input).value = ""
        # Asked by the owner: which models made the findings shown, once, over them, and when; none with no review.
        line = self.query_one("#findings-made", Static)
        line.update(made)
        line.display = bool(made)
        self.query_one("#output-tabs", TabbedContent).get_tab("tab-findings").label = self._findings_label()
        self._render_findings_table()

    def _findings_label(self) -> str:
        """The Findings tab's name: how many findings it holds, `prior` where a saved review's, and, where the review
        could not check everything, DEGRADED in words. Read by an audit: the banner alone said so, and the next copy or
        link replaced it."""
        said, count = [], len(self.findings_rows)
        if count:
            said.append(f"{count} prior" if self._prior else str(count))
        elif self._prior and self._verdict:  # read by the third code review: a saved review with none read as the last
            said.append("prior")
        if self._verdict == "DEGRADED":
            said.append("DEGRADED")
        return f"2. Findings Explorer ({', '.join(said)})" if said else "2. Findings Explorer"

    def current_selection(self, *, dry_run: bool = False) -> ReviewSelection:
        """Collect all current widget states into a `ReviewSelection`."""
        repo = self.selected_project.path if self.selected_project else ""
        checked_paths = list(self.query_one("#path-list", SelectionList).selected)
        extra_paths = parse_csv_paths(self.query_one("#extra-path", Input).value)
        checked_excludes = list(self.query_one("#exclude-list", SelectionList).selected)
        extra_excludes = parse_csv_paths(self.query_one("#extra-exclude", Input).value)
        checks = tuple(parse_csv_checks(self.query_one("#check-input", Input).value))
        diff_cap = parse_diff_cap(self.query_one("#diff-cap-input", Input).value)
        web = self._pull_request.web if self._pull_request else ""
        return ReviewSelection(
            repo=repo,
            mode=self.selected_mode,
            head=self.selected_head,
            base=self.selected_base,
            profile=str(self.query_one("#profile-select", Select).value),
            fail_on=str(self.query_one("#fail-on-select", Select).value),
            comment=self.query_one("#sw-comment", Switch).value,
            handoff=self.query_one("#sw-handoff", Switch).value,
            verify=self.query_one("#sw-verify", Switch).value,
            use_cache=self.query_one("#sw-cache", Switch).value,
            use_previous=self.query_one("#sw-previous", Switch).value,
            dry_run=dry_run,
            paths=tuple(dict.fromkeys([*checked_paths, *extra_paths])),
            path_excludes=tuple(dict.fromkeys([*checked_excludes, *extra_excludes])),
            checks=checks,
            diff_cap=diff_cap,
            output_dir=self.tui_config.output_dir,
            threads=str(self._for_handoff.get(("threads", web), "")) if web else "",
            work_items=str(self._for_handoff.get(("work-items", web), "")) if web else "",
            pull_request=str(self._for_handoff.get((SAID, web), "")) if web else "",
        )

    def _has_dom(self, *selectors: str) -> bool:
        """Whether the app is mounted and every widget in `selectors` still exists in the active screen."""
        return self.is_running and all(bool(self.query(sel)) for sel in selectors)

    def _left(self, project: ProjectInfo, *selectors: str) -> bool:
        """Whether what a listing read for `project` has no place to be drawn now: another repository was picked
        meanwhile, or the screen closed and took `selectors` away. Textual's test harness closes the widgets before
        it cancels a worker, where a person's quit cancels first: on a slow runner a test that left mid-listing
        failed there, `NoMatches`."""
        return self.selected_project != project or not self._has_dom(*selectors)

    def _update_cli_preview(self) -> None:
        if self.selected_project is None or not self._has_dom("#path-list", "#cli-preview"):
            return
        sel = self.current_selection(dry_run=False)
        self._update_section_titles(sel)
        self._update_selection_summary(sel)
        try:
            argv, _outputs = build_review_argv(sel)
        except ValueError as exc:
            shown, model = str(exc), ""  # no review to run, so no model it would call
        else:
            shown, model = format_cli_command(argv), models_line(sel, argv)
        self.query_one("#cli-preview", Static).update(shown)
        # On the bar's own frame, beside the button that spends it: no row more, and there while every panel is docked.
        self.query_one("#cmd-bar").border_title = literal(model)

    def _update_selection_summary(self, sel: ReviewSelection) -> None:
        """The one-line summary of the choices, shown while every panel is open: the dock carries them once one is
        minimized."""
        proj = self.selected_project.name if self.selected_project else "none"
        target = f"{sel.head or 'HEAD'} -> {sel.base}" if sel.mode == "branch" else f"--{sel.mode}"
        checks_or_prof = f"--check ({len(sel.checks)})" if sel.checks else sel.profile
        path_tag = (
            f"{len(sel.paths)} in / {len(sel.path_excludes)} ex" if (sel.paths or sel.path_excludes) else "all files"
        )
        summary = (
            f"Repo: {proj}  |  Target: {target}  |  Paths: {path_tag}  "
            f"|  Checks: {checks_or_prof}  |  Fail on: {sel.fail_on}"
        )
        self.query_one("#selection-summary", Static).update(summary)

    def _panel_specs(self, sel: ReviewSelection | None = None) -> list[Panel]:
        """Each panel as the selection stands."""
        active = sel or self.current_selection(dry_run=False)
        proj_name = self.selected_project.name if self.selected_project else "none"
        paths_tag = (
            f"{len(active.paths)} in, {len(active.path_excludes)} ex"
            if (active.paths or active.path_excludes)
            else "all"
        )
        head_tag = self.selected_head or self.selected_mode
        base_tag = self.selected_base if self.selected_mode == "branch" else "n/a"
        profile_tag = f"--check x{len(active.checks)}" if active.checks else active.profile
        outputs = (("comment", active.comment), ("hand-off", active.handoff), ("verify", active.verify))
        named = (  # each panel's title, its chip's name, and its choice
            ("Root Workspace Folder", "Root", self.selected_root.label),
            ("Local Repository", "Repo", proj_name),
            ("Branch Under Review", "Review", head_tag),
            ("Target Branch", "Target", base_tag),
            ("Path Scoping", "Folders", paths_tag),
            ("Review Profile", "Profile", f"{profile_tag}, fail on {active.fail_on}"),
            ("Output Options", "Outputs", ", ".join(name for name, on in outputs if on) or "none"),
        )
        return [
            Panel(selector, 1 if step == 1 else self._step(step), title, name, choice)
            for step, (selector, (title, name, choice)) in enumerate(zip(PANELS, named, strict=True), 1)
        ]

    def _update_section_titles(self, sel: ReviewSelection | None = None) -> None:
        """Each panel's title, its step and its choice, and the same whole on hover, which a narrow box cuts: read by
        review, the dock had set it on its chips alone. Then the dock, its chips naming the same choices."""
        if not self._has_dom("#panel-dock"):
            return
        panels = self._panel_specs(sel)
        for panel in panels:
            box = self.query_one(panel.selector, Collapsible)
            box.title = literal(panel.heading)  # a title takes a string alone
            box.tooltip = Content(panel.heading)
        self._update_dock(panels)

    def _update_dock(self, panels: list[Panel] | None = None, *, width: int | None = None) -> None:
        """The dock: a minimized panel leaves its row for a chip in one line, a row with no open panel goes, and so
        does the summary, while the dock carries the choices. Asked by the owner: six minimized panels took two rows
        of boxes labelled with initials, `2.BUR`, and 8 of 45 rows."""
        if not self._has_dom("#panel-dock"):
            return
        chips: list[Button] = []
        docked: list[Panel] = []
        for panel in self._panel_specs() if panels is None else panels:
            box = self.query_one(panel.selector, Collapsible)
            on_dock = box.collapsed and not box.has_class("hidden")
            box.set_class(on_dock, "docked")
            chip = self.query_one(f"#dock-{panel.selector[1:]}", Button)
            chip.set_class(not on_dock, "hidden")
            if on_dock:
                chip.tooltip = Content(panel.heading)
                chips.append(chip)
                docked.append(panel)
        labels = _dock_labels(docked, self.size.width if width is None else width)
        for chip, label in zip(chips, labels, strict=True):
            chip.label = Content(label)  # as written: a repository's name may hold `[`
        for row in ("#chain-row", "#mid-row"):
            boxes = self.query_one(row).query(Collapsible)
            self.query_one(row).set_class(all(b.has_class("hidden") or b.has_class("docked") for b in boxes), "hidden")
        self.query_one("#panel-dock").set_class(not docked, "hidden")
        self.query_one("#selection-summary").set_class(bool(docked), "hidden")

    @on(Collapsible.Toggled)
    def _on_panel_folded(self, event: Collapsible.Toggled) -> None:
        """A panel minimized or restored, by its title, a number key, Ctrl+T or Ctrl+O: the dock follows, alone, as a
        fold leaves every choice as it was. Read by review, and measured: an older handler took the same messages, and
        the actions laid the dock out too, 13 times for one Ctrl+T. The focus inside a panel that docks goes to its
        chip, never to a field no one sees."""
        self._update_dock()
        focused, box = self.focused, event.collapsible
        if isinstance(event, Collapsible.Collapsed) and focused is not None and box in focused.ancestors:
            self.call_after_refresh(self.query_one(f"#dock-{box.id}", Button).focus)

    @on(Button.Pressed, ".dock-chip")
    def _on_dock_chip(self, event: Button.Pressed) -> None:
        """A chip restores its own panel, in its own place."""
        self.query_one(f"#{(event.button.id or '').removeprefix('dock-')}", Collapsible).collapsed = False

    def on_resize(self, event: events.Resize) -> None:
        """The dock's choices cut again for the width the event names: read by review, and reproduced, this runs
        before Textual stores the new size, and the chips were cut for the old one."""
        self._update_dock(width=event.size.width)

    def select_profile_by_name(self, name: str) -> None:
        """Set `#profile-select` to `name` (used by Command Palette shortcuts)."""
        if any(p.name == name for p in self.profiles):
            self.query_one("#profile-select", Select).value = name

    def _profile_detail(self, profile_name: str) -> str:
        found = next((p for p in self.profiles if p.name == profile_name), None)
        return found.detail() if found else OPTION_DESCRIPTIONS["profile"]

    @on(Input.Changed, "#root-filter")
    def _on_root_filter(self, event: Input.Changed) -> None:
        self._populate_roots(event.value, initial=False)

    @on(Input.Changed, "#repo-filter")
    def _on_repo_filter(self, event: Input.Changed) -> None:
        self._populate_repos(event.value, initial=False)

    @on(Input.Changed, "#head-filter")
    def _on_head_filter(self) -> None:
        self._render_branch_lists()

    @on(Input.Changed, "#base-filter")
    def _on_base_filter(self) -> None:
        self._render_branch_lists()

    @on(Input.Changed, "#extra-path")
    @on(Input.Changed, "#extra-exclude")
    @on(Input.Changed, "#check-input")
    @on(Input.Changed, "#diff-cap-input")
    def _on_extra_inputs_changed(self) -> None:
        self._update_cli_preview()

    @on(OptionList.OptionSelected, "#root-list")
    def _on_root_selected(self, event: OptionList.OptionSelected) -> None:
        root_key = os.path.normcase(event.option.id or "")
        root = next((r for r in self.tui_config.root_dirs if os.path.normcase(r.path) == root_key), None)
        if root is not None:
            self._select_root(root)

    @on(OptionList.OptionSelected, "#repo-list")
    def _on_repo_selected(self, event: OptionList.OptionSelected) -> None:
        repo_key = os.path.normcase(event.option.id or "")
        proj = next((p for p in self.projects if os.path.normcase(p.path) == repo_key), None)
        if proj is not None:
            self._on_project_chosen(proj)

    @on(OptionList.OptionSelected, "#head-list")
    def _on_head_selected(self, event: OptionList.OptionSelected) -> None:
        if self._suppress_branch_events:
            return
        branch_name = event.option.id or ""
        if branch_name:
            self._sync_chosen_branch("head", branch_name)

    @on(OptionList.OptionSelected, "#base-list")
    def _on_base_selected(self, event: OptionList.OptionSelected) -> None:
        if self._suppress_branch_events:
            return
        branch_name = event.option.id or ""
        if branch_name:
            self._sync_chosen_branch("base", branch_name)

    @on(Select.Changed, "#mode-select")
    def _on_mode_changed(self, event: Select.Changed) -> None:
        val = str(event.value)
        if val in ("branch", "staged", "all") and self._has_dom("#base-list", "#head-list"):
            changed = val != self.selected_mode
            if changed:
                self._reset_outputs()  # another target's results are never shown as this one's
            self.selected_mode = val  # type: ignore[assignment]
            self.query_one("#base-list", OptionList).disabled = val != "branch"
            self.query_one("#head-list", OptionList).disabled = val == "staged"
            self._update_cli_preview()
            # A listing reads the change for the mode itself until its branch is chosen, and no later: read by an
            # audit, a mode chosen after its read began was never read, that read being dropped as stale.
            if changed and (self._listing_for is None or self.selected_head):
                self._refresh_folders_worker()

    @on(Select.Changed, "#profile-select")
    def _on_profile_changed(self, event: Select.Changed) -> None:
        if not self._has_dom("#profile-desc"):
            return
        prof = str(event.value)
        self.query_one("#profile-desc", Static).update(self._profile_detail(prof))
        self._update_cli_preview()

    @on(SelectionList.SelectedChanged, "#path-list")
    def _on_path_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        if self._syncing_paths:
            return
        self._reconcile_path_lists(event.selection_list, "#exclude-list")
        self._update_cli_preview()

    @on(SelectionList.SelectedChanged, "#exclude-list")
    def _on_exclude_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        if self._syncing_paths:
            return
        self._reconcile_path_lists(event.selection_list, "#path-list")
        self._update_cli_preview()

    def _reconcile_path_lists(self, source: SelectionList[str], other_id: str) -> None:
        """Deselect any folder in `other_id` that was just selected in `source`."""
        self._syncing_paths = True
        try:
            other = self.query_one(other_id, SelectionList)
            for item in set(source.selected) & set(other.selected):
                other.deselect(item)
        finally:
            self._syncing_paths = False

    @on(Select.Changed, "#fail-on-select")
    @on(Switch.Changed)
    def _on_any_option_changed(self) -> None:
        self._update_cli_preview()

    @on(Select.Changed, "#finding-sev-filter")
    @on(Select.Changed, "#finding-tier-filter")
    @on(Input.Changed, "#finding-search")
    def _on_finding_filter_changed(self) -> None:
        self._render_findings_table()

    @on(Input.Changed, "#pr-url")
    def _on_pull_request_typed(self, event: Input.Changed) -> None:
        self._read_pull_request(event.value, keep=True, tell=len(event.value) - len(self._address_read) > 1)

    @on(Input.Submitted, "#pr-url")
    def _on_pull_request_entered(self, event: Input.Submitted) -> None:
        self._read_pull_request(event.value, keep=True, tell=True)

    def get_system_commands(self, screen: Screen) -> Iterable[SystemCommand]:
        """Textual's own commands in its palette, Ctrl+P, and one to open a pull request, as the button does."""
        yield from super().get_system_commands(screen)
        yield SystemCommand(
            "Open pull request", "Review what an Azure DevOps pull request merges", self._ask_for_pull_request
        )
        yield SystemCommand(
            "Read pull request comments and work items",
            "List its open comments and the work items it links, for the next hand-off",
            self._read_from_pull_request,
        )

    @on(Button.Pressed, "#btn-read-pr")
    def _read_from_pull_request(self) -> None:
        """The pull request chosen read for its open comments and linked work items, on the person's click: none
        chosen is said."""
        if self._pull_request is None:
            self.notify(
                "Choose a pull request first: paste its address above the findings, or press Open Pull Request.",
                severity="warning",
                timeout=6,
                markup=False,
            )
            return
        self._fetch_for_handoff(self._pull_request)

    @work(exclusive=True, group="pr_read")
    async def _fetch_for_handoff(self, pr: PullRequest) -> None:
        """`pr`'s open comments and linked work items listed on their tab, and each written where the next review's
        hand-off quotes it, `--threads` and `--work-items`, for its coding agent to answer the people and check the
        change against what it is for in the same pass. Each read stands alone, and one that fails gives the next
        hand-off none of its own: read by review, the last read's file was given, and the tab said so."""
        # Each first: read by review, a read cut short left the last read's other file given. The title and description
        # kept as the pull request opened stay till a read replaces them: read by review, one that failed dropped them.
        for kind in HANDED_OFF.keys() - {SAID}:
            self._for_handoff.pop((kind, pr.web), None)
        client = self._client(pr)
        threads = await self._fetched(pr, "threads", client.open_threads, lambda read: threads_data(read, pr.web))
        items = await self._fetched(pr, "work-items", lambda: _work_items_read(client.work_items()), lambda got: got[0])
        # Read by review: only a pull request opened through the dialog kept these, a pasted address none.
        await self._fetched(pr, SAID, client.pull_request, _said)
        work = None if items is None else items[1]
        if pr != self._pull_request:  # another chosen meanwhile: its files kept, the screen left to the one chosen
            return
        self._update_cli_preview()  # what was read is the next review's, and brings in the guideline that reads it
        self._list_pull_request(pr, threads, work)
        if threads or (work and (work.items or work.unread)):
            self._switch_handoff_on()

    def _switch_handoff_on(self) -> None:
        """The hand-off switched on where it is off, said: the person read the pull request's comments and work items
        for it. Read by an audit, and reproduced: with it off, as the default config has it, the tab said the next
        review's hand-off quoted them, and the next review wrote none."""
        if not self._has_dom("#sw-handoff") or (handoff := self.query_one("#sw-handoff", Switch)).value:
            return
        handoff.value = True
        self.notify(
            "The hand-off is switched on: the next review's hand-off quotes what was read.", timeout=6, markup=False
        )

    async def _fetched[T](
        self, pr: PullRequest, kind: str, read: Callable[[], T], data: Callable[[T], dict]
    ) -> T | None:
        """What `read` gives, kept for the next hand-off as `data` says, or None where Azure DevOps did not give it,
        said: then the next hand-off quotes none of this `kind`."""
        what = HANDED_OFF[kind]
        try:
            got = await asyncio.to_thread(read)
        except (AzureError, ValueError) as exc:
            self.notify(f"The {what} could not be read: {exc}", severity="warning", timeout=8, markup=False)
            return None
        await self._keep(pr, kind, data(got))
        return got

    async def _keep(self, pr: PullRequest, kind: str, data: dict) -> None:
        """`data` read from `pr` written where the next review reads it, as its `kind`; one that cannot be written is
        said, and the next review reads none of this `kind`. Read by a simplify pass: written twice, the copies' words
        had drifted, and one named the hand-off for the checklist's own file."""
        try:
            path = await asyncio.to_thread(_kept_for_handoff, self.tui_config.output_dir, pr, kind, data)
        except OSError as exc:
            self.notify(f"The {HANDED_OFF[kind]} could not be kept: {exc}", severity="warning", markup=False)
            self._for_handoff.pop((kind, pr.web), None)
        else:
            self._for_handoff[(kind, pr.web)] = path

    def _list_pull_request(self, pr: PullRequest, threads: Sequence[OpenThread] | None, work: WorkItems | None) -> None:
        """What was read drawn on its tab, each comment and each work item's field as one line made safe: a person's
        words, never markup. What could not be read is said, never drawn as none."""
        if not self._has_dom("#read-log", "#read-status"):
            return
        entries = _pr_entries(threads or (), work or WorkItems())
        self._pr_text = [" " * indent + text for indent, text, _style in entries]  # what Ctrl+Y copies, unwrapped
        kept = {kind for kind, web in self._for_handoff if web == pr.web}
        opened = None if threads is None else sum(thread.status in OPEN_STATUSES for thread in threads)
        comments = _told(opened, "threads" in kept, "comments", "open comment thread")
        if threads and opened is not None and "threads" in kept and (decided := len(threads) - opened):
            comments += f", {_counted(decided, 'decided thread')}"  # closed as won't fix or by design, read apart
        items = _told(None if work is None else len(work.items), "work-items" in kept, "work items", "linked work item")
        then = "quotes what was kept" if kept else "quotes none of it"
        self.query_one("#read-status", Static).update(
            f"Pull request {pr.number}: {comments}, {items}. The next review's hand-off {then}."
        )
        log = self.query_one("#read-log", RichLog)
        log.clear()
        for indent, text, style in entries:  # a `Text`, never markup: a person's words
            log.write(Padding(Text(text, style=style), (0, 0, 0, indent)))
        self.query_one("#output-tabs", TabbedContent).active = "tab-pr"  # read on a click: shown at once

    @on(Button.Pressed, "#btn-open-pr")
    def _ask_for_pull_request(self) -> None:
        dialog = OpenPullRequestModal()
        self.push_screen(dialog, self._opened_address)
        self._read_open(dialog)

    @work(exclusive=True, group="pr_list")
    async def _read_open(self, dialog: OpenPullRequestModal) -> None:
        """The active pull requests of the repositories cloned here, listed in the open dialog, newest first: one call
        a project, read as the person opens the dialog. Asked by the owner, from the validated options: the address a
        browser shows was the one way in. A project that cannot be read is named, the rest listed."""
        wanted = await asyncio.to_thread(_cloned_projects, self.projects)
        if wanted:  # the login asked once: read by review, a refused one was asked, and said, again for each project
            try:
                await asyncio.to_thread(self._credential)
            except AzureError as exc:
                dialog.listed([], _open_note(0, True, [str(exc)]))
                return
        listed: list[Listed] = []
        failed: list[str] = []
        capped: list[str] = []
        for (organization, project), repositories in wanted.items():
            client = self._client(PullRequest(ORIGIN.format(quote(organization, safe="")), project, "", 0))
            try:
                found, full = await asyncio.to_thread(client.active_pull_requests, repositories)
            except AzureError as exc:
                failed.append(f"{organization}/{project}: {exc}")
                continue
            listed += found
            if full:
                capped.append(f"{organization}/{project}")
        if not dialog.is_attached:  # closed meanwhile
            return
        listed.sort(key=lambda one: one.created, reverse=True)
        dialog.listed(
            [(_listed_line(one), one.pr) for one in listed], _open_note(len(listed), bool(wanted), failed, capped)
        )

    def _opened_address(self, text: str | PullRequest | None) -> None:
        """The pull request the dialog gave, chosen from its list, or the address pasted there: the pull request it
        names opened, or the sentence that says what to paste."""
        self.workers.cancel_group(self, "pr_list")  # the dialog is gone: read by review, its calls ran on
        if isinstance(text, PullRequest):
            self._open_pull_request(text)
            return
        if not (text or "").strip():
            return
        try:
            pr = parse_pr_url(text or "")
        except ValueError as refused:
            self.notify(str(refused), severity="warning", timeout=6, markup=False)
            return
        self._open_pull_request(pr)

    @work(exclusive=True, group="pr_open")
    async def _open_pull_request(self, pr: PullRequest) -> None:
        """What a review of `pr` reads chosen: the clone of its repository among the workspace's, the one chosen first,
        and its source and target branches as that clone's remote holds them, never a local copy, which can hold work
        not pushed. Its address is kept for that branch alone. A fork's pull request, and one of a repository no
        folder here clones, are said, and the choice stays as it was."""
        self._set_banner(f"Reading pull request {pr.number}...")
        try:
            head = await asyncio.to_thread(self._client(pr).pull_request)
        except AzureError as exc:
            self._set_banner(f"Pull request {pr.number} could not be read: {exc}")
            return
        if head.fork:
            self._set_banner(
                f"Pull request {pr.number} comes from a fork: its branch is in another repository. "
                "Choose its branches by hand."
            )
            return
        chosen = self.selected_project
        # Written before the check for a pick meanwhile: read by review, written after it, a pick then was undone.
        await self._keep(pr, SAID, _said(head))
        projects = sorted(self.projects, key=lambda project: project is not chosen)  # the one chosen asked first
        found = await asyncio.to_thread(_clone_of, projects, pr.names())
        if self.selected_project is not chosen:  # read by review: a pick meanwhile was undone, its lists left empty
            self._set_banner(f"Pull request {pr.number} was not opened: another repository was chosen meanwhile.")
            return
        if found is None:
            organization, project_name, repository = pr.names()
            self._set_banner(
                f"No repository here has {organization}/{project_name}/{repository} as a remote. "
                "Add its folder under a root, then open the pull request again."
            )
            return
        project, remote = found
        if self._has_dom("#mode-select") and self.selected_mode != "branch":
            # Set here, before the listing reads it: its event can come once the listing has chosen the branch, and the
            # read of the folders that event starts put the repository's line over the pull request's.
            self._reset_outputs()
            self.selected_mode = "branch"
            self.query_one("#mode-select", Select).value = "branch"
        if chosen is not None and os.path.normcase(chosen.path) == os.path.normcase(project.path):
            self._load_repo_branches(project, fetch=self.tui_config.fetch_on_select, keep=True)
        else:
            self._on_project_chosen(project)
        self._opening = _Opening(project.path, remote, head, pr)  # the listing just started, which runs after this

    def _opened_branches(self, project: ProjectInfo, branches: Sequence[BranchInfo]) -> tuple[str, str] | str | None:
        """The head and the base a pull request being opened chooses in `project`, or what to say where its remote
        does not hold one of them here; None where no pull request is being opened there."""
        opening, self._opening = self._opening, None  # applied once, or dropped by another repository's listing
        if opening is None or os.path.normcase(opening.path) != os.path.normcase(project.path):
            return None
        source, target = opening.head.source, opening.head.target
        head, base = _remote_branch(branches, opening.remote, source), _remote_branch(branches, opening.remote, target)
        if head is None or base is None:
            missing = f"{opening.remote}/{source if head is None else target}"
            return f"{missing} is not in {project.name}. Press F5 to fetch it, then open the pull request again."
        self._kept("address", lambda: keep_pull_request_url(project.path, head, opening.pr.web, base))
        self._opened = (opening, head)
        return head, base

    @on(TabbedContent.TabActivated, "#output-tabs")
    def _on_output_tab(self) -> None:
        self.refresh_bindings()  # the keys that act on a finding show on its tab alone

    def _on_findings_tab(self) -> bool:
        return self._has_dom("#output-tabs") and self.query_one("#output-tabs", TabbedContent).active == "tab-findings"

    def _read_pull_request(self, text: str, *, keep: bool, tell: bool = False) -> None:
        """The address field read: the pull request it names, or the sentence that says what to paste. A whole
        address is kept for the repository and branch chosen, as Azure DevOps shows it and never as pasted, which can
        hold a credential; an emptied field forgets it, and a wrong one keeps what was kept. Where `tell`, as on a
        paste or Enter, a refusal is told whole too: read by an audit, the one-row bar showed "This is not a pull"."""
        before, self._address_read = self._pull_request, text
        pasted, said, self._pull_request = text.strip(), "", None
        if pasted:
            try:
                self._pull_request = parse_pr_url(pasted)
                said = f"Pull request {self._pull_request.number} of {self._pull_request.repository}."
            except ValueError as refused:
                said = str(refused)
                if tell:
                    self.notify(said, severity="warning", timeout=8, markup=False)
        self.query_one("#pr-status", Static).update(said)
        # Kept for the pair the field was put back for, and for no other. Reproduced by review: after a pick the
        # repository is the new one while the branch is still the last one's, for the whole fetch, and a paste then
        # was kept as the new repository's under the last one's branch.
        pair = self._pair()
        wanted = self._pull_request.web if self._pull_request is not None else ""
        whole = self._pull_request is not None or not pasted  # an address being edited keeps what was kept
        change = keep and pair == self._pull_request_of and whole and wanted != self._kept_address
        if change and self._kept("address", lambda: keep_pull_request_url(*pair, wanted)):
            self._kept_address = wanted
        if self._pull_request != before:  # the threads posted are a pull request's own: read and drawn for another
            self._refresh_posted()
            self._render_findings_table(keep=self._selected_finding)
            self._clear_pull_request_tab()
            self._update_cli_preview()

    def _clear_pull_request_tab(self) -> None:
        """The Pull Request tab emptied, and a read in flight stopped, as the pull request chosen changes: read by an
        audit, the last one's comments stayed listed, said to be quoted, and Ctrl+Y copied them."""
        self.workers.cancel_group(self, "pr_read")
        self._pr_text = []
        if self._has_dom("#read-log", "#read-status"):
            self.query_one("#read-log", RichLog).clear()
            self.query_one("#read-status", Static).update("")

    def _forget_pull_request(self) -> None:
        """The address field emptied, as another repository is picked: its own comes back with its branches. Read
        as any emptied field is, so nothing of the last pull request stays: reproduced by review, its posted
        threads did, and a finding of the same identity in a second clone showed as posted."""
        self._pull_request_of = None
        if self._has_dom("#pr-url", "#pr-status"):
            field = self.query_one("#pr-url", Input)
            with self.prevent(Input.Changed):
                field.value = ""
            field.disabled = True  # until the repository's own branch is chosen: an address is a branch's
            self._read_pull_request("", keep=False)

    def _restore_pull_request(self) -> None:
        """The address kept for the repository and branch now chosen, put back in its field. Called where the
        branch under review is set, and nowhere else: reproduced by review, called from the folders' refresh, a
        change of the mode while another repository loaded put an address back, and kept one, for the new
        repository under the last one's branch."""
        pair = self._pair()
        if pair == self._pull_request_of or not self._has_dom("#pr-url"):
            return
        self._pull_request_of = pair
        kept = self._kept_address = pull_request_url(*pair)
        field = self.query_one("#pr-url", Input)
        with self.prevent(Input.Changed):
            field.value = kept
        field.disabled = False
        self._read_pull_request(kept, keep=False)

    def _pair(self) -> tuple[str, str]:
        """The repository and the branch under review: what a pull request's address is kept for."""
        return (self.selected_project.path if self.selected_project else "", self.selected_head)

    def _kept(self, what: str, write: Callable[[], None]) -> bool:
        """Whether `write` put something into the state file: where it could not, a notice says so, and the screen
        goes on with what it holds."""
        try:
            write()
        except OSError as failed:
            said = f"The {what} could not be kept: {failed.strerror or type(failed).__name__}."
            self.notify(said, severity="warning", markup=False)
            return False
        return True

    def _refresh_posted(self) -> None:
        """What the state holds of the pull request's posted findings, read once for it: measured by review, read at
        each drawing of the table, the file was read and parsed at each key of the findings' search field."""
        self._posted_threads = posted_threads(self._pull_request) if self._pull_request is not None else {}

    def _open(self, url: str) -> None:
        """`url` opened in the person's browser, and shown too: over SSH or in a container none opens, and the key
        would then do nothing a person could see."""
        self.open_url(url)
        self._set_banner(f"Opening in your browser: {url}")

    def _finding_to_open(self) -> tuple[FindingRow, PullRequest] | None:
        """The finding chosen and the pull request to open it in, or a notice of which is missing."""
        row, pr = self._selected_finding, self._pull_request
        if row is None or pr is None:
            missing = (
                "Run a review first." if row is None else "Paste the pull request's address above the table first."
            )
            self.notify(missing, timeout=4, markup=False)
            return None
        return row, pr

    def action_open_lines(self) -> None:
        """Open the chosen finding's lines in Azure DevOps, in the file as the commit reviewed holds it. One that names
        no line asks first whether to open its file whole."""
        if (ready := self._finding_to_open()) is None:
            return
        row, pr = ready
        said, reviewed = self._unplaced(row), self._reviewed
        if said or reviewed is None:  # `_unplaced` says so where no commit is chosen
            self.notify(said, timeout=6, markup=False)
            return
        if (span := row.span()) is not None:
            self._open(line_link(pr, reviewed, row.file, span))
            return
        question = "Open the whole file, as the commit reviewed holds it?"
        self._ask_whole_file(row, "Open File", question, lambda: self._open(line_link(pr, reviewed, row.file)))

    def action_open_pull_request(self) -> None:
        """Open the pull request at the chosen finding: its thread once posted, else its file in the Files tab."""
        if (ready := self._finding_to_open()) is None:
            return
        row, pr = ready
        thread = self._posted_threads.get(row.fingerprint)
        # At its lines where they are the commit reviewed's: read by review, a resolved finding's selected other code.
        span = None if self._unplaced(row) else row.span()
        self._open(files_link(pr, row.file, span) if thread is None else thread_link(pr, thread))

    def _unplaced(self, row: FindingRow) -> str:
        """Why `row`'s lines cannot be opened or commented on in the commit reviewed, as a sentence, or nothing where
        they can. A resolved finding's lines were counted in an earlier review's commit: this one's line of that
        number is other code. One that names no line is asked about apart, `_ask_whole_file`."""
        if row.tier == "Resolved":
            return "This finding is resolved. Its lines are of an earlier commit."
        if row.tier == "Unchanged":  # not found again, its lines still in the file, perhaps at other numbers
            return "This finding was not found again, its code unchanged. Its lines are of an earlier commit."
        if self._reviewed is None or self.selected_project is None:
            return NO_COMMIT
        return ""

    def _ask_whole_file(self, row: FindingRow, action: str, question: str, then: Callable[[], None]) -> None:
        """Ask whether to act on the whole file of a finding that names no line, and do `then` on a yes. One that
        names no file either has nothing to act on: the sentence says so."""
        if not row.file:
            self.notify(NO_LINE, timeout=6, markup=False)
            return
        self.push_screen(NoLineModal(row.file, action, question), lambda go: then() if go else None)

    def _no_comment(self, row: FindingRow) -> str:
        """Why `row` takes no comment, as a sentence, or nothing where it takes one."""
        if self._commenting:
            return "A comment is on its way. Wait for its answer."
        if self._reviewing:  # Ctrl+X stops a review from anywhere, and cuts in the editor: never both at once
            return "A review is running. Comment when it ends."
        return self._unplaced(row)

    def action_comment(self) -> None:
        """Draft a comment on the chosen finding, for the person to edit, confirm and post to the pull request. One that
        names no line asks first whether to comment on its file whole."""
        if (ready := self._finding_to_open()) is None:
            return
        row, pr = ready
        if said := self._no_comment(row):
            self.notify(said, timeout=6, markup=False)
            return
        if row.span() is not None:
            self._start_comment(row, pr)
            return
        question = "Comment on the whole file? You edit the comment and confirm it before it is posted."
        self._ask_whole_file(row, "Comment on File", question, lambda: self._start_comment(row, pr))

    def _start_comment(self, row: FindingRow, pr: PullRequest) -> None:
        """Start the comment on `row`, one at a time: a second asked while a dialog stood starts none."""
        if not self._commenting:
            self._commenting = True
            self._comment(row, pr)

    @work(group="azure")
    async def _comment(self, row: FindingRow, pr: PullRequest) -> None:
        """One comment, from its draft to its answer. Never the only worker of its group by Textual's own rule,
        which would stop a post under way to start another: `_commenting` holds the next one off instead."""
        try:
            await self._comment_on(row, pr)
        finally:
            self._commenting = False

    async def _comment_on(self, row: FindingRow, pr: PullRequest) -> None:
        """The three steps of one comment: the file's lines read, the person's edit and their yes, the post. A finding
        that names no line goes on its file whole, as the person chose at `action_comment`'s question."""
        span, reviewed, project = row.span(), self._reviewed, self.selected_project
        if reviewed is None or project is None:
            return
        if row.fingerprint in self._posted_threads and not await self._gone(row, pr):
            return
        kept = self._draft_key(row, pr, reviewed)
        if span is None:
            target, quoted, place = f"{row.file}, the whole file, pull request {pr.number}", [], Place(row.file)
        else:
            first, last = span
            lines = await asyncio.to_thread(file_lines, project.path, reviewed, row.file)
            if lines is None or last > len(lines):
                said = "This clone does not hold the reviewed commit's file. Fetch, then press c again."
                self.notify(said, severity="warning", timeout=8, markup=False)
                return
            where = f"line {first}" if first == last else f"lines {first} to {last}"
            target = f"{row.file}, {where}, pull request {pr.number}"
            quoted, place = lines[first - 1 : last], Place(row.file, first, last, lines[last - 1])
        text = await self._edited(row, kept, target, quoted)
        if text is not None:
            await self._post(row, pr, text, place, reviewed)

    def _client(self, pr: PullRequest) -> Client:
        """The one client of `pr` for this run of the screen: what it read once, an iteration's files, is kept."""
        if pr.web not in self._clients:
            self._clients[pr.web] = Client(pr, self._credential)
        return self._clients[pr.web]

    async def _gone(self, row: FindingRow, pr: PullRequest) -> bool:
        """Whether a finding the state holds as posted has no thread in the pull request any more, asked of Azure
        DevOps itself: what the state holds is a convenience, and a thread the person deleted there is posted again
        from here. Where the thread stands, or cannot be asked for, the sentence says so."""
        kept = self._posted_threads[row.fingerprint]
        try:
            live = await asyncio.to_thread(self._client(pr).threads)
        except AzureError as refused:
            self.notify(str(refused), severity="error", timeout=12, markup=False)
            return False
        # By the thread's own number, which the screen holds: read by review, asked for by its mark, a thread the
        # person had posted with the mark taken out was said to be gone, and forgotten.
        if any(number == kept for number, _said in live):
            self.notify(f"This finding is posted as thread {kept}. Press p to open it.", timeout=6, markup=False)
            return False
        with contextlib.suppress(OSError):  # not forgotten: asked again at the next c, and answered the same
            forget_posted(pr, row.fingerprint)
        self._refresh_posted()
        self._render_findings_table(keep=row)
        said = f"Thread {kept} is gone from the pull request. You can post the finding again."
        self.notify(said, timeout=6, markup=False)
        return True

    @staticmethod
    def _draft_key(row: FindingRow, pr: PullRequest, commit: str) -> tuple[str, str, str]:
        """What an edit left for later is kept under: its pull request, the commit reviewed, and the finding's
        identity, or its place where it has none. Read by review: kept by the finding alone, an edit came back after
        the next review, the same finding on other lines, and in another pull request."""
        return pr.web, commit, row.fingerprint or row.location()

    async def _edited(
        self, row: FindingRow, kept: tuple[str, str, str], target: str, lines: Sequence[str]
    ) -> str | None:
        """The comment as the person edited it and said yes to, or None where they closed the editor. An edit they
        closed is kept for the next `c`. A draft left as it was, or emptied, is drafted again."""
        drafted = draft(row)
        text = self._drafts.get(kept) or drafted
        while True:
            # The note speaks of the draft: read by review, it was shown over the person's own kept or edited text.
            note = suggestion_note(row) if text == drafted else ""
            post, text = await self.push_screen_wait(CommentModal(text, target, lines, note))
            if not post:
                self._drafts.pop(kept, None)
                if text.strip() and text != drafted:
                    self._drafts[kept] = text
                return None
            if await self.push_screen_wait(ConfirmPostModal(target)):
                return text

    async def _post(self, row: FindingRow, pr: PullRequest, text: str, place: Place, commit: str) -> None:
        """One post, off the screen's own loop, and what it answered: the thread kept and shown, or the refusal as
        its sentence, the person's text kept for the next try."""
        kept = self._draft_key(row, pr, commit)
        self._set_banner(f"Posting the comment to pull request {pr.number}.")
        try:
            posted = await asyncio.to_thread(
                post_comment, self._client(pr), text=text, place=place, commit=commit, fingerprint=row.fingerprint
            )
        except AzureError as refused:
            self._drafts[kept] = text
            # Never "not posted" where the post may have arrived: read by review, the person then pasted it by hand.
            # The client says what happened, and the screen names its own key for what to do.
            unsure = "The comment may be posted. Press c again: one that arrived is found, and no second one is sent."
            self._set_banner(unsure if refused.unsure else NOT_POSTED)
            said = f"{refused} {unsure}" if refused.unsure else str(refused)
            self.notify(said, severity="error", timeout=12, markup=False)
            return
        self._drafts.pop(kept, None)
        said = f"Posted as thread {posted.thread}. Press p to open it."
        if posted.already:
            said = f"This finding was posted before, as thread {posted.thread}. Nothing was posted."
        if row.fingerprint:
            self._kept("thread", lambda: keep_posted(pr, row.fingerprint, posted.thread))
        self._refresh_posted()
        self._render_findings_table(keep=row)
        self._set_banner(said)
        self.notify(said, severity="information", timeout=8, markup=False)

    @on(DataTable.RowHighlighted, "#findings-table")
    @on(DataTable.RowSelected, "#findings-table")
    def _on_finding_row_active(self, event: DataTable.RowHighlighted | DataTable.RowSelected) -> None:
        self._select_finding_at(event.cursor_row)

    @on(Button.Pressed, "#btn-explain-check")
    def action_explain_selected_check(self) -> None:
        """Open the check reference modal for the selected finding in Findings Explorer."""
        if self._selected_finding and self._selected_finding.check:
            self.push_screen(ExplainCheckModal(self._selected_finding.check))

    @on(Button.Pressed, "#btn-dry-run")
    def action_run_dry(self) -> None:
        """Validate review target and model readiness via `--dry-run`: its button as its key, never while one runs or
        the branches load."""
        if not self._run_waits():
            self._execute_review(dry_run=True)

    @work(group="release")
    async def _name_commit(self) -> None:
        """The commit beside the version, asked of git off the screen's turn: read by review, asked on it, a slow git
        held the first paint and every key."""
        self._show_release(f"v{released((version(), await asyncio.to_thread(commit)))}")

    def _show_release(self, said: str) -> None:
        """The release in the header's corner, while the screen is open: the commit's answer may come after it
        closed."""
        if self._has_dom("#header-release"):
            self.query_one("#header-release", Static).update(said)

    @on(Button.Pressed, "#btn-run")
    def _run_or_stop(self) -> None:
        """The one button: it stops the review that runs, else runs one. A press in the run's first `STOP_GRACE_S`
        stops nothing: read by review, a double click, or a second Enter, stopped the run it had just started. Ctrl+X
        still stops it then."""
        if self._reviewing:
            if time.monotonic() - self._run_started >= STOP_GRACE_S:
                self.action_stop_review()
            else:  # read by review: the button read Stop, and a press that did nothing said nothing
                self.notify("The review just started. Press Ctrl+X to stop it.", timeout=4, markup=False)
        else:
            self.action_run_review()

    def action_run_review(self) -> None:
        """Execute `adk-review` with the configured options: its button as its key, never while one runs or the
        branches load."""
        if not self._run_waits():
            self._execute_review(dry_run=False)

    def action_quit_when_idle(self) -> None:
        """Quit the screen, where no review runs: one that runs is stopped with Ctrl+X first, or quit with Ctrl+Q."""
        if self._reviewing:
            self.notify("A review is running. Press Ctrl+X to stop it, then q to quit.", timeout=4, markup=False)
        elif (self._drafts or self._commenting) and time.monotonic() - self._quit_asked > QUIT_AGAIN_S:
            # Read by a code review: a comment kept in memory alone was lost; and by the third simplify pass: told to
            # press Ctrl+Q, which VS Code's terminal keeps for itself, a person there had no way out.
            self._quit_asked = time.monotonic()
            self.notify("A comment is not posted yet. Press q again to quit without it.", timeout=4, markup=False)
        else:
            self.exit()

    def action_stop_review(self) -> None:
        """Cancel the active review worker and terminate its subprocess."""
        self.workers.cancel_group(self, "review_exec")
        self._log_progress("Review stopped by user.")

    def action_refresh_repo(self) -> None:
        """Fetch latest remote refs and reload branches for the active repository: the person's own `git fetch`."""
        if self.selected_project is not None:
            self._load_repo_branches(self.selected_project, fetch=True, prune=True)

    def action_toggle_step(self, step_num: int) -> None:
        """Toggle the visible section numbered `step_num` when focus is outside a text `Input`."""
        if isinstance(self.focused, Input):
            return
        sections = [c for c in self.query(Collapsible) if not c.has_class("hidden")]
        if 1 <= step_num <= len(sections):
            section = sections[step_num - 1]
            section.collapsed = not section.collapsed  # its message lays the dock out

    def action_minimize_all(self) -> None:
        """Minimize every visible panel, however each stands. Asked by the owner: one key that folded or unfolded
        them all, by how it found them, gave no sure way to either."""
        self._fold_all(collapsed=True)

    def action_restore_all(self) -> None:
        """Restore every visible panel, however each stands."""
        self._fold_all(collapsed=False)

    def _fold_all(self, *, collapsed: bool) -> None:
        for section in self.query(Collapsible):
            if not section.has_class("hidden"):
                section.collapsed = collapsed  # each panel's message lays the dock out

    def action_copy_active_tab(self) -> None:
        """Copy the open tab's own text to the clipboard: the report, the chosen finding, the comment, the hand-off or
        the progress lines. Read by an audit, and confirmed: it started from the report's text, so the progress tab and
        the findings with none chosen copied the report and named themselves; a tab with nothing to copy says so."""
        active = self.query_one("#output-tabs", TabbedContent).active
        chosen = format_finding_detail(self._selected_finding) if self._selected_finding is not None else ""
        text = {
            "tab-report": self.last_report_md,
            "tab-findings": chosen,
            "tab-comment": self.last_comment_md,
            "tab-handoff": self.last_handoff_md,
            "tab-log": "\n".join(self._progress),
            "tab-pr": "\n".join(self._pr_text),
        }.get(active, "")
        if not text:
            self.notify(
                NOTHING_TO_COPY.get(active, "Nothing to copy yet. Run a review first."), timeout=4, markup=False
            )
            return
        name = active.removeprefix("tab-")
        if copy_text(self, text):
            self._set_banner(f"Copied {name} content to the clipboard ({len(text):,} chars).")
            self.notify("Copied active tab to the clipboard.", severity="information", timeout=3, markup=False)
        else:  # through the terminal alone, which no program can check
            self._set_banner(f"Sent {name} content to the clipboard through the terminal ({len(text):,} chars).")
            self.notify(
                "Sent to the clipboard through the terminal. If nothing pastes, use Windows Terminal, iTerm2 or kitty.",
                severity="information",
                timeout=6,
                markup=False,
            )

    def _preset(self, name: str, sel: ReviewSelection) -> RepoPreset:
        """The choices a review saves for its repository `name`: of the target, only one the person chose, now or
        before, since a saved one is every later branch's."""
        saved = self.tui_config.projects.get(name, RepoPreset())
        return RepoPreset(
            base=sel.base if self._base_picked else saved.base,
            profile=sel.profile,
            fail_on=sel.fail_on,
            comment=sel.comment,
            handoff=sel.handoff,
            verify=sel.verify,
            path=sel.paths,
            path_exclude=sel.path_excludes,
            checks=sel.checks,
            diff_cap=sel.diff_cap,
        )

    @staticmethod
    def _set_loading(on: bool, *widgets: Widget) -> None:
        """Show or end each list's loading mark, where the list is still on a screen. Seen on Windows in CI, where git
        is slower: a scan the closing screen cut short set it on a list whose screen was gone, `NoScreen`."""
        for widget in widgets:
            if widget.is_attached:
                widget.loading = on

    def _set_running_ui(self, running: bool) -> None:
        if not self._has_dom("#btn-run", "#btn-dry-run"):  # a review the closing screen cut short
            return
        button = self.query_one("#btn-run", Button)
        button.label, button.variant = ("Stop", "error") if running else ("Run Review", "success")
        self.query_one("#btn-dry-run", Button).disabled = running

    @work(exclusive=True, group="review_exec")
    async def _execute_review(self, *, dry_run: bool) -> None:
        if self.selected_project is None:
            self._set_banner("Select a repository first.")
            return
        if self.selected_mode == "branch" and (not self.selected_base or self.selected_head == self.selected_base):
            self._set_banner("Branch Under Review and Target Branch cannot be the same.")
            return
        label, target = "dry-run" if dry_run else "review", self._target()  # the target `_run_review` reads first
        self._set_reviewing(True)
        try:
            await self._run_review(dry_run=dry_run, label=label)
        except asyncio.CancelledError:
            # Read by a code review: a stop while the choices were saved, or once the child had ended, left the review
            # before on the Report tab, for Ctrl+Y to copy as this one's.
            self._stopped(label, dry_run=dry_run, ours=self._target() == target)
            raise
        except (OSError, ValueError) as exc:
            # Read by review: an error here, a config the screen could not write, ended the whole screen with a
            # traceback, Textual's own way with a worker's error.
            said = unhidden(f"The {label} could not run: {exc}")  # the Report tab draws it as written
            self._set_banner(said)
            # Read by the fourth code review: the review before stayed on the Report tab, for Ctrl+Y to copy as this.
            # Read by an audit: after another pick, the tab is that target's, and this run's note is not its report.
            if self._target() == target:
                self._report_says(said)
            self.notify(said, severity="error", timeout=8, markup=False)
        finally:
            self._set_reviewing(False)

    def _stopped(self, label: str, *, dry_run: bool, ours: bool) -> None:
        """What a stopped run leaves: the banner and, where its target is still the one chosen (`ours`), the Report tab
        saying so, and that as what Ctrl+Y copies. Read by an audit, and reproduced: stopped after another pick, the
        note became the new target's report, and Ctrl+R, which it names, reviews the new target."""
        self._set_banner(f"{label.capitalize()} stopped by user.")
        if ours:
            again = "Ctrl+D" if dry_run else "Ctrl+R"
            self._report_says(f"The {label} was stopped before its report was shown. Press {again} to run it again.")

    def _report_says(self, text: str, *, markdown: bool = False) -> None:
        """`text` on the Report tab, and as what Ctrl+Y copies from it: one place keeps the two the same. Read by
        review three times on this branch: a run with no report, one stopped and one cut short each left them apart.
        A review's report is Markdown, drawn formatted where `markdown`, as asked by the owner; what the screen says
        itself stays as written, a line each, since Markdown joins lines into one. Nothing is drawn once the screen
        has closed."""
        if self._has_dom("#report-log"):
            self.last_report_md = text
            self.query_one("#report-log", _ReportLog).say(_Report(text) if markdown and text else text.rstrip("\n"))

    def _set_reviewing(self, on: bool) -> None:
        """Whether a review runs, and the line under the screen redrawn for it: it shows the keys that act now, Stop
        while one runs and the two runs while none does. Nothing is redrawn once the screen has closed: measured,
        Textual's redraw raises `ScreenStackError` there, where a closing screen cut a review short."""
        self._reviewing = on
        if on:
            self._run_started = time.monotonic()
        self._review_turns += 1
        self._set_running_ui(on)  # read by the third simplify pass: Ctrl+X stops the whole run, the button stopped less
        if self.is_running:
            self.refresh_bindings()

    async def _save_choices(self, name: str, preset: RepoPreset) -> None:
        """A review's choices saved for its repository `name`, or why not: a config the person broke since the screen
        read it, or one no program can write now, stops no review, and is left as it is."""
        try:
            self.tui_config = await asyncio.to_thread(save_repo_preset, self.tui_config, name, preset)
        except (OSError, ValueError) as exc:
            said = f"The choices are not saved: {exc}. Correct that. Then run the review again to save them."
            self._log_progress(said)
            self.notify(said, severity="warning", timeout=6, markup=False)

    async def _run_review(self, *, dry_run: bool, label: str) -> None:
        project, target = self.selected_project, self._target()
        if project is None:
            return
        sel = self.current_selection(dry_run=dry_run)
        if not dry_run:
            # Under the repository the review started for, named here; the thread writes the file alone. Read by an
            # audit: the thread read the repository picked when it ran, so a pick made meanwhile took these choices.
            await self._save_choices(project.name, self._preset(project.name, sel))
            await asyncio.to_thread(make_output_dir, sel, self.tui_config.config_path)
        argv, outputs = build_review_argv(sel)
        self._report_says("")  # read by an audit: a stopped run left the last report for Ctrl+Y as its own
        self._set_banner(f"Running {label} on {project.name}...")
        self._log_progress(f"$ {format_cli_command(argv)}")
        self._said.clear()  # this run's own: read by review, a run whose stream gave nothing would show the last one's
        code, stdout_text = await self._stream_subprocess(review_command(argv))
        if not dry_run:
            try:
                await asyncio.to_thread(promote_baseline, outputs, code)
            except OSError as exc:  # read by the fifth simplify pass: a full disk hid the review that had run
                said = f"The report is not kept for the next review to compare with: {exc}"
                self._log_progress(said)
                self.notify(said, severity="warning", timeout=6, markup=False)
            self._update_cli_preview()  # the next review compares with the one saved, and asks the verifier of it
        decided = await self._load_generated_files(outputs, target)
        if self._target() != target:
            # Read by review: a review that ended after the person chose another target filled that target's tabs. Read
            # by an audit, and reproduced: so did one whose report was read while the person chose.
            where = f" Its files are in {self.tui_config.output_dir}." if outputs else ""
            self._set_banner(
                f"Finished the {label} of {target[2] or target[1]} (exit code {code}). It is not shown: you chose "
                f"another target since.{where}"
            )
            return
        if not self._has_dom("#output-tabs"):  # read by the third code review: the screen closed as the report was read
            return
        self._report_says(stdout_text, markdown=True)
        tabs, table = self.query_one("#output-tabs", TabbedContent), self.query_one("#findings-table", DataTable)
        # A review that kept findings opens on them, the table focused: read by an audit, and counted, it opened on the
        # report, the focus on the repository's chip and the table nine keys away.
        if decided is not None and table.row_count:
            tabs.active = "tab-findings"
            table.focus()
        else:
            tabs.active = "tab-report"
        # Read by an audit: at 80 by 24 the results got one row while the panels stayed open. Ctrl+O brings them back.
        # Read by a code review: a review refused, or a dry run, minimized the step to mend: only a report read does.
        if decided is not None:
            self._fold_all(collapsed=True)
        if decided is None and not stdout_text.strip():
            # Read by an audit, and reproduced: a review refused before it ran, as a first one with no login is, left
            # the Report tab empty and the banner at "exit code 2", its reason on the progress tab alone. Known by the
            # report it did not write, never by its code: read by review, a broken install exits 1 with a traceback.
            said = list(self._said) or [f"It gave no reason (exit code {code})."]
            self._report_says("\n".join([f"The {label} ended with no report. It said:", "", *said]))
            why = f": {self._said[-1]}" if self._said else "."
            self._set_banner(f"The {label} on {project.name} ended with no report (exit code {code}){why}")
            told = f"The {label} ended with no report (exit code {code}). The Report tab says why."
        else:
            # Read by an outside audit: a review that approved yet kept findings unchanged opened on them, and the
            # banner said only that it approved. Counted from a report this run read alone: read by the simplify pass,
            # a dry run, which reads none, told the last review's.
            # Only after a verdict: read by review, a report whose verdict the screen does not know put the count
            # after the project's name.
            held = sum(row.tier == "Unchanged" for row in self.findings_rows) if decided else 0
            reached = f": {decided}" if decided else ""
            reached += f", {held} from the last review still open" if held else ""
            self._set_banner(f"Finished {label} on {project.name}{reached} (exit code {code}).")
            told = f"Finished {label}{reached} (exit code {code})."
        self.notify(told, severity="information" if code == 0 else "warning", timeout=4, markup=False)

    async def _stream_subprocess(self, cmd: list[str]) -> tuple[int, str]:  # its error lines kept in `_said`
        # UTF-8 streams: on Windows Python writes a pipe in the system's code page, cp1252, where this reads UTF-8.
        # Reproduced with that code page set: a progress line's `ü` and `—` read as replacement marks, and the
        # report's `→` stopped the review with an error.
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
        )
        self._active_proc = proc
        stdout_chunks: list[str] = []

        def told(raw: bytes) -> None:
            # Read by an audit: another program's line, a warning or a traceback's, kept a terminal's escapes and any
            # credential it held, for the Report tab and the clipboard. Made safe as the report makes a model's line.
            if line := unhidden(raw.decode("utf-8", errors="replace")).rstrip():
                self._said.append(line)
                # Read by a code review: made safe three times, 250 ms a 650 KB line; once here.
                self._log_progress(line, safe=True)
                self._set_banner(line, safe=True)

        async def _read_stderr() -> None:
            # In pieces, split here: `readline` raises past 64 KiB, and read by review, one line of a provider's error
            # body could be longer.
            if proc.stderr is None:
                return
            pending = b""
            while piece := await proc.stderr.read(65_536):
                *lines, pending = (pending + piece).split(b"\n")
                for raw in lines:
                    told(raw)
            told(pending)

        async def _read_stdout() -> None:
            if proc.stdout is None:
                return
            data = await proc.stdout.read()
            stdout_chunks.append(data.decode("utf-8", errors="replace"))

        try:
            await asyncio.gather(_read_stderr(), _read_stdout())
            code = await proc.wait()
        finally:
            self._active_proc = None
            await self._terminate_proc(proc)
        return code, "".join(stdout_chunks).replace("\r\n", "\n")  # Windows ends a line in CR LF

    @staticmethod
    async def _terminate_proc(proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is None:
            if os.name == "nt" and proc.pid is not None:
                taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
                await asyncio.to_thread(
                    subprocess.run,
                    [taskkill, "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            with contextlib.suppress(TimeoutError, ProcessLookupError):
                await asyncio.wait_for(proc.wait(), timeout=2.0)

    async def _load_generated_files(
        self, outputs: dict[str, Path], target: tuple[str, str, str, str] | None = None
    ) -> str | None:
        """What a decided review wrote, on its three tabs: its findings, and its comment and hand-off or that it wrote
        none, and the verdict its report names. A run that decided nothing wrote no report, a dry run or a review the
        reviewer refused, and leaves the tabs as the last review left them, and it returns None. Read by an audit, and
        confirmed: a review with the comment switched off set the tab's name back and left the earlier review's comment
        under it, for Ctrl+Y to copy as its own. Where `target` is given, all is read first and shown only while it is
        still the target chosen: read by an audit, a branch picked while the report was read was shown it."""
        json_path = outputs.get("json")
        if json_path is None or not await asyncio.to_thread(json_path.is_file):
            return None
        rows, reviewed, verdict, made = await asyncio.to_thread(load_report, json_path)
        comment, handoff = await self._written(outputs.get("comment")), await self._written(outputs.get("handoff"))
        # Read by review: a target picked meanwhile was shown it; and the screen may have closed during the reads.
        if (target is not None and self._target() != target) or not self._has_dom("#output-tabs"):
            return None
        self._hold(rows, reviewed, verdict, made, target)
        self.last_comment_md = self._shown(comment, "comment", outputs.get("comment"))
        self.last_handoff_md = self._shown(handoff, "handoff", outputs.get("handoff"))
        return verdict  # "": a report read whose verdict this screen does not know; None: none read

    async def _written(self, path: Path | None) -> str | None:
        """The text a review wrote at `path`, or None where it wrote none, or none that can be read: read by the final
        code review, a file a virus scan held ended the run as "could not run", over the review that had run."""
        if path is None or not await asyncio.to_thread(path.is_file):
            return None
        try:
            return await asyncio.to_thread(path.read_text, encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            self._log_progress(f"{path.name} could not be read: {exc}")
            return None

    def _shown(self, text: str | None, flag: str, path: Path | None = None) -> str:
        """`text` drawn on the tab `flag` names, read from `path`, which the tab names for a click to open, or the tab
        saying the review wrote none; the text, or "". Never awaited: read by a code review, a target picked while one
        drew was given it; a later draw wins over one still running, measured on Textual 8.2.8, so nothing is drawn
        once the target is checked."""
        tab = self.query_one("#output-tabs", TabbedContent).get_tab(f"tab-{flag}")
        state = f"--{flag}" if text is None else "ready"
        tab.label = f"{WRITTEN[flag]} ({state})"
        self.query_one(f"#{flag}-md", Markdown).update(text or _NONE_WRITTEN.format(flag=flag))
        named = self.query_one(f"#{flag}-file", Button)
        if text is not None and path is not None:
            self._written_files[flag] = path
            named.label = Content(f"File: {path}")  # as written: a folder or a branch may hold `[b]`
        else:
            self._written_files.pop(flag, None)
        named.display = flag in self._written_files
        return text or ""

    @on(Button.Pressed, ".file-line")
    def _open_written(self, event: Button.Pressed) -> None:
        """The comment's or the hand-off's file opened as the system opens it, on the person's click or Enter: asked
        by the owner, the file itself beside its formatted view."""
        path = self._written_files.get((event.button.id or "").removesuffix("-file"))
        if path is not None:
            self._open_file(path)

    @work(group="open_file")
    async def _open_file(self, path: Path) -> None:
        """`path` opened off the screen's loop, since an opener is given seconds to fail; why not, as a notice."""
        said = await asyncio.to_thread(open_file, path)
        if said:
            self.notify(said, severity="warning", timeout=8, markup=False)

    def _render_findings_table(self, *, keep: FindingRow | None = None) -> None:
        if not self._has_dom("#finding-sev-filter", "#finding-tier-filter", "#finding-search", "#findings-table"):
            return
        sev = str(self.query_one("#finding-sev-filter", Select).value)
        tier = str(self.query_one("#finding-tier-filter", Select).value)
        query = self.query_one("#finding-search", Input).value
        filtered = filter_findings(self.findings_rows, severity=sev, tier=tier, query=query)
        self._filtered_findings = filtered
        table = self.query_one("#findings-table", DataTable)
        table.clear()
        posted = self._posted_threads
        for row in filtered:
            thread = posted.get(row.fingerprint)
            cells = (
                row.severity,
                row.tier,
                row.check,
                row.location(),
                row.title,
                "" if thread is None else str(thread),
            )
            style = TIER_STYLES.get(row.tier, "")  # the whole row: read by review, one cell styled was missed
            table.add_row(*(Text(cell, style=style) for cell in cells))  # as Text: a string is read as markup
        if filtered:
            chosen = filtered.index(keep) if keep in filtered else 0  # the finding just posted stays the one chosen
            table.move_cursor(row=chosen)
            self._select_finding_at(chosen)
        else:
            self._selected_finding = None
            self.query_one("#btn-explain-check", Button).disabled = True
            msg = "No finding matches the filters." if self.findings_rows else self._none_found()
            self.query_one("#finding-detail", Static).update(msg)

    def _none_found(self) -> str:
        """What the Findings tab says of a review that kept no finding: that it found none only where it approved. Read
        by an audit, and reproduced, a review that could not check everything said "This review has no findings.", the
        words of one that looked and found none; read by review, so did a target no review had read yet, and a report
        the screen could not read."""
        if self._verdict == "APPROVED":  # read by the third code review: a saved one read as the last review
            return SAVED_NONE if self._prior else "This review has no findings."
        if self._verdict == "" and not self._prior:  # read by the fourth code review: it asked for a review
            return "This review kept no finding. Its Report tab names its verdict, which this screen does not know."
        if self._verdict == "DEGRADED":
            return (
                "This review kept no finding, but it could not check everything. "
                "Its report names what it did not check."
            )
        return RUN_FIRST

    def _select_finding_at(self, row_index: int) -> None:
        if 0 <= row_index < len(self._filtered_findings):
            selected = self._filtered_findings[row_index]
            self._selected_finding = selected
            self.query_one("#finding-detail", Static).update(format_finding_detail(selected))
            self.query_one("#btn-explain-check", Button).disabled = not bool(selected.check)

    def notify(
        self,
        message: str,
        *,
        title: str = "",
        severity: SeverityLevel = "information",
        timeout: float | None = None,
        markup: bool = True,
    ) -> None:
        """Each of the screen's own notices, all sent with no markup, made safe as the banner is. Read by a code
        review: a fetch's message, Azure's and an error's reached it as written, a token or a terminal's escape among
        them; and Textual's own notices, which carry markup, keep it, its Ctrl+C hint among them."""
        said = message if markup else one_line(message)
        super().notify(said, title=title, severity=severity, timeout=timeout, markup=markup)

    def _set_banner(self, message: str, *, safe: bool = False) -> None:
        """`message` on the banner as one line, cut to its room, made safe unless `safe` says it is already. Read by
        the simplify pass: git's own messages, a fetch's among them, which can name a remote with its token, reached
        it as written."""
        if self._has_dom("#status-banner"):
            shown = squash(message) if safe else one_line(message)
            self.query_one("#status-banner", Static).update(shown[:BANNER_CHARS])

    def _log_progress(self, line: str, *, safe: bool = False) -> None:
        """`line` on the progress tab and in what Ctrl+Y copies from it, made safe unless `safe` says it is already,
        its spaces kept: read by a code review, a command copied from it named `My  Docs` as `My Docs`."""
        if self._has_dom("#progress-log"):
            line = line if safe else unhidden(line)
            self._progress.append(line)
            self.query_one("#progress-log", RichLog).write(line)
