"""Structured JSON findings parser, filter helpers, and `--explain` Markdown renderer for `adk-review-tui`."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from adk_review.collect.git import OBJECT_ID
from adk_review.core.findings import RANK
from adk_review.core.verdict import VERDICTS, fix_parts
from adk_review.deliver.report import line_range, one_line
from adk_review.judge.catalog import CONFIG, catalog, explained, load_config


@dataclass(frozen=True)
class FindingRow:
    """One normalized finding entry loaded from an `adk-review --json` report."""

    severity: str
    tier: str
    check: str
    file: str
    line: int | None
    title: str
    evidence: str
    suggestion: str
    already_held: bool = False
    #: The finding's reason, at any severity, and the corrected code where a model gave one: empty where none.
    why: str = ""
    code: str = ""
    #: The finding's identity across reviews, the lines the diff places it on, and whether its corrected code can
    #: stand as a suggestion on them, as the report says: what a link, a comment's mark, its place in a pull request
    #: and its draft are built from. Empty, None or False where the report holds none, as an older one holds none.
    fingerprint: str = ""
    lines: tuple[int, int] | None = None
    suggestable: bool = False
    #: Found by the earlier review of the same branches, which this run passed over: a finding still, as asked.
    carried: bool = False
    #: Whether its code is a fix the verifier wrote, a model's draft, and whether that is an outline of a larger
    #: change, `...` for each body, which no one applies: as the report says, False where it says nothing.
    drafted: bool = False
    sample: bool = False
    #: Why an Unchanged finding was not checked again, in the report's words: empty where its report names none.
    why_unchanged: str = ""

    def location(self) -> str:
        """Display location formatted as `file:line` or `file`."""
        return f"{self.file}:{self.line}" if self.line else self.file

    def span(self) -> tuple[int, int] | None:
        """The lines the finding stands on, first and last: the report's range, else its one line, else none."""
        if self.lines is not None:
            return self.lines
        return (self.line, self.line) if self.line is not None and self.line >= 1 else None


def _row_from_item(item: dict, tier: str) -> FindingRow:
    """Convert one raw JSON finding dict into a `FindingRow`."""
    raw_line = item.get("line")
    line = raw_line if isinstance(raw_line, int) and not isinstance(raw_line, bool) else None
    return FindingRow(
        severity=_text(item.get("severity"), "minor"),
        tier=tier,
        check=_text(item.get("check")),
        file=_text(item.get("file")),
        line=line,
        title=_text(item.get("title")),
        evidence=_text(item.get("evidence")),
        suggestion=_text(item.get("suggestion")),
        already_held=bool(item.get("already_held", False)),
        why=_text(item.get("why")),
        code=_text(item.get("code")),
        fingerprint=_text(item.get("fingerprint")),
        lines=line_range(item.get("lines")),
        suggestable=item.get("suggestable") is True,
        carried=item.get("carried") is True,
        drafted=item.get("drafted") is True,
        sample=item.get("sample") is True,
        why_unchanged=_text(item.get("why_unchanged")),
    )


def _text(raw: object, default: str = "") -> str:
    """A report's field where it is text, else `default`. Read by a code review: `str()` of a value nested 100,000
    lists deep, which json reads, raised `RecursionError` and closed the screen; and a list showed as a title."""
    return raw if isinstance(raw, str) and raw else default


def _extend_rows(rows: list[FindingRow], items: object, tier_resolver: str | None = None) -> None:
    """Append dict entries from `items` into `rows`, each of `tier`, else New: asked by the owner, a finding new since
    the earlier review and one it found too, which `since_previous` tells apart, read as the same, and confused."""
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        tier = tier_resolver or "New"
        rows.append(_row_from_item(item, tier))


def _read(json_path: Path) -> dict | None:
    """A JSON report as data, or None where the file is missing, is no JSON, or holds no object. Read by an audit, one
    nested past Python's depth raised `RecursionError`, and by a code review, one holding an integer of more than
    4,300 digits a `ValueError` no narrower `except` caught: the screen closed on each."""
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
    except OSError, ValueError, RecursionError:  # ValueError holds JSONDecodeError and UnicodeDecodeError
        return None
    return raw if isinstance(raw, dict) else None


def _commit(raw: dict) -> str | None:
    """The commit a report says it reviewed, whole, or None where it names none: a line is linked to, and a comment
    placed, in a commit the report named, as git names one."""
    seen = raw.get("reviewed")
    head = seen.get("head_sha") if isinstance(seen, dict) else None
    return head if isinstance(head, str) and OBJECT_ID.fullmatch(head) else None


def _verdict(raw: dict) -> str:
    """The verdict a report says the review reached, or "" where it names none the screen knows: a report read, apart
    from one no read could give, whose verdict is None. Read by the final code review: the screen took the two for
    one, and a report it could not read said the review kept no finding."""
    verdict = raw.get("verdict")
    return verdict if verdict in VERDICTS else ""


def saved_baseline(json_path: Path) -> tuple[list[FindingRow], str | None, str | None, str] | None:
    """The saved report at `json_path`, as `load_report` reads it, or None where no file is there: one read gives the
    banner the commit the saved review read and the Findings tab its rows. Read by review: the banner read the file
    for its commit, the tab again for its rows, and a review that ended between the two had its banner replaced."""
    return load_report(json_path) if json_path.is_file() else None


def load_report(json_path: Path) -> tuple[list[FindingRow], str | None, str | None, str]:
    """A report's findings, sorted by priority, the commit it reviewed and the verdict it reached, from one read of
    the file: the screen shows them together, and a commit read apart from its findings was, for a moment, the last
    review's. Read by an audit: the findings alone left a review that could not check everything reading as one that
    found nothing."""
    raw = _read(json_path)
    return ([], None, None, "") if raw is None else (_rows(raw), _commit(raw), _verdict(raw), _made(raw, json_path))


def _made(raw: dict, json_path: Path) -> str:
    """When the review was made, its report's time, what it spent and the models the report names, one line: `Review
    of 2026-12-03 10:42 | 182,345 tokens in 7 calls | gpt-4.1 on copilot`. Asked by the owner: which models made the
    findings shown, and the whole spend, each said once, a saved review naming its own. The spend before the models,
    since a narrow screen cuts the line at its end. A report names no model where no guideline ran; "" where the file
    went since it was read."""
    try:
        when = datetime.fromtimestamp(json_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")  # no month name: a locale's
    except OSError:
        return ""
    model = _text(raw.get("model"))
    parts = (f"Review of {when}", _spent(raw) if model else "", one_line(model or "rules only, no model"))
    return " | ".join(part for part in parts if part)


def _spent(raw: dict) -> str:
    """The review's whole spend, as its report's `usage` counts it: `182,345 tokens in 7 calls`, the calls completed;
    "" where the report counts none, or counts in anything but whole numbers."""
    usage = raw.get("usage")
    tokens, calls = (usage.get("tokens"), usage.get("calls")) if isinstance(usage, dict) else (None, None)
    if type(tokens) is not int or type(calls) is not int:  # a `bool` is no count, though Python reads it as a number
        return ""
    return f"{tokens:,} tokens in {calls} call{'' if calls == 1 else 's'}"


def _rows(raw: dict) -> list[FindingRow]:
    """A report's `findings`, `old_findings`, `unchanged` and `resolved` entries, sorted by priority: an earlier
    finding not found again whose lines still stand at the head is no resolved one, and comes before what was there
    already."""
    rows: list[FindingRow] = []
    _extend_rows(rows, raw.get("findings"))
    _extend_rows(rows, raw.get("old_findings"), "Old")
    _extend_rows(rows, raw.get("unchanged"), "Unchanged")
    _extend_rows(rows, raw.get("resolved"), "Resolved")
    return sorted(
        rows,
        key=lambda row: (
            row.tier == "Resolved",
            row.tier == "Old",
            row.tier == "Unchanged",
            -RANK.get(row.severity, 0),
            row.file,
            row.line or 0,
        ),
    )


def filter_findings(
    rows: Sequence[FindingRow],
    severity: str = "all",
    tier: str = "all",
    query: str = "",
) -> list[FindingRow]:
    """Filter finding rows by severity, tier (`New`/`Unchanged`/`Old`/`Resolved`), and free-text query."""
    needle = query.strip().lower()
    kept: list[FindingRow] = []
    for row in rows:
        if severity != "all" and row.severity != severity:
            continue
        if tier != "all" and row.tier != tier:
            continue
        if needle:
            haystack = f"{row.severity} {row.tier} {row.check} {row.file} {row.title} {row.evidence}".lower()
            if needle not in haystack:
                continue
        kept.append(row)
    return kept


#: What the detail says of a tier: an earlier review's finding, whose line numbers are that review's, so it opens
#: nothing, and one older than the change, asked by the owner, whom Old read as an earlier review's.
_TIER_NOTES = {
    "Old": "This was in the file before the change, on a line it did not touch. The branch did not cause it, and it "
    "does not count at the --fail-on bar.",
    "Unchanged": "Not found again by this review, but its code is unchanged, perhaps at other line numbers. Its "
    "lines are of an earlier review, so it opens no line and takes no comment.",
    "Resolved": "Its code is gone since the earlier review. Its lines are of that review, so it opens no line.",
}
#: Why an Unchanged finding was not checked again, where its report names no reason: one older than the reason.
_UNNAMED = "This report does not say. Often a rule found it, or its lines are no longer in the change."


_CARRIED = (
    "Found by the earlier review of this branch, not by this run. A model can pass over a finding from run to run, "
    "so it is kept while its lines stand and a second model agrees."
)


def format_finding_detail(row: FindingRow) -> str:
    """One finding as plain text, drawn and copied as it is: its reason and its corrected code too, where the model gave
    them. Reported by the owner: a major read as one short line, with nothing to say what was wrong. Its title, fix and
    quote are a model's words and the branch's: read by review, drawn as Markdown, a branch that steered the model
    could make a link the person might click, and the JSON keeps them plain for its reader to escape."""
    badge = f"{row.tier} (possibly already done)" if row.already_held else row.tier
    lines = [
        f"[{row.severity.upper()}] {row.title or '(no title)'}",
        "",
        f"Tier: {badge}    Check: {row.check}",
        f"Location: {row.location()}",
        "",
        "Evidence:",
        *(f"    {line}" for line in (row.evidence or "(none)").splitlines()),
    ]
    if (note := _TIER_NOTES.get(row.tier)) is not None:  # read by an outside audit: these read as active findings
        lines.extend(["", note])
    if row.tier == "Unchanged":  # asked by the owner: why the reviewer did not check it again
        lines.append(f"Why it is unchanged: {row.why_unchanged or _UNNAMED}")
    if row.carried:
        lines.extend(["", _CARRIED])
    if row.why:
        lines.extend(["", f"Why it matters: {row.why}"])
    if row.suggestion.strip():
        lines.extend(["", *_fix_lines(row.suggestion)])
    if row.code:  # a rule's own code is its tool's fix, ruff's; a guideline's, and a verifier's, a model's draft
        if row.sample:
            label = "Outline, a model's sketch to fill in before you use it:"
        elif row.check.startswith("rule.") and not row.drafted:
            label = "Corrected code, the tool's own fix:"
        else:
            label = "Corrected code, a model's draft to check before you use it:"
        lines.extend(["", label, *(f"    {line}" for line in row.code.splitlines())])
    return "\n".join(lines)


def _fix_lines(change: str) -> list[str]:
    """The suggested fix as the detail shows it: its words after the label, and each piece of its code as indented
    lines, as the corrected code is shown. Reported by the owner: an example's Python read as part of its sentence."""
    lines = ["Suggested fix:"]
    for part in fix_parts(change, python=False):  # the reviewer found the Python, and fenced it
        if part.code:
            lines += [f"    {line}" for line in part.text.splitlines()]
        elif len(lines) == 1:
            lines[0] += f" {part.text}"
        else:
            lines.append(part.text)
    return lines


def explain_check_markdown(check_id: str) -> str:
    """Look up `check_id` in the local `adk_review` catalog and format its explanation as Markdown."""
    target = check_id.strip()
    if not target:
        return "*No check ID selected.*"
    try:
        config = load_config(CONFIG)
        info = explained(catalog(), config["profiles"], target)
    except ValueError as exc:
        return f"### Unknown Check\n\n{exc}"
    lines = [
        f"## `{info['id']}` — {info['title']}",
        "",
        f"- **Kind:** {info['kind']}",
        f"- **Severity:** {info.get('severity', 'determined by guideline')}",
        f"- **Profiles:** `{info['profiles']}`",
        f"- **Definition:** `{info['file']}`",
    ]
    if info.get("tests"):
        lines.append(f"- **Tests:** {info['tests']}")
    if info.get("why"):
        lines.extend(["", "### Why", "", str(info["why"])])
    if info.get("fix"):
        lines.extend(["", "### Fix", "", str(info["fix"])])
    return "\n".join(lines)
