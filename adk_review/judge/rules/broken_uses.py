"""Code the change left alone that still uses a name the change removed or moved, as codegraph's diff of the code map
reads it: a call, a read, a base class, a decorator, a type, an import or a pytest fixture that reached a definition
or a module at the base and reaches nothing at the head.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Sequence

from ..rule_helpers import PER_FILE, Diagnostic, Entry, Hit, Tree, TreeRule, guarded_imports, import_guards

#: The statuses under which a change can take a name away: a file modified, retyped, moved or removed.
TAKES_AWAY = ("M", "T", "R", "D")


class BrokenUses(TreeRule):
    """codegraph builds a graph of the base and one of the head, from the texts the review read, each import resolved
    as Python and pytest would run the file, with the project's configuration as the merge base held it. A use is
    broken where it reached a definition or a module at the base and the head holds it no more: a function or a
    method renamed and still called, through an import or `self`; a class's base or decorator gone; a module moved
    and still imported by its old name, the finding naming where it went; a pytest fixture renamed and still
    requested, in a test's parameters or `usefixtures`. Measured on 154 planted renames and moves over eight projects:
    a review under `default-rules` named 93% of the sites a break reached, 36% before this rule, and no false finding
    more; over 1,797 real commits, an earlier build named three breaks, one false, a shape codegraph has fixed since.
    Known limits: a call through an object of a type the code does not state, `repo.get_user()`, is read by
    `radius-types` alone; a use codegraph reads as ambiguous, or one it cannot resolve whose name matches, is not named;
    a file the head's read left out is a floor, never a removal; a branch that moves its source folder and updates the
    configuration to match is read by the merge base's, so its imports of the moved code read as broken; an import a
    `try` guards against `ImportError` is left alone, as `callers` leaves it, since its fallback runs; and code loaded
    by name, `getattr` or a string `importlib` does not name, is invisible to it."""

    id = "broken-uses"
    severity = "major"
    #: A fixture and a patch target live in tests, and a test the change breaks fails in the project's own run.
    reads_tests = True
    title = "code the change left alone still uses a name the change removed"
    fix = "Change each use to the name the change gave it, or keep the old name."
    why = "This code fails when it runs, since the name it uses is gone."
    tool = "codegraph-diff"

    def needs_head(self, files: list[Entry]) -> bool:
        """A Python file the change modified, moved or removed: a name is taken away there alone."""
        return any(
            (item["path"].endswith(".py") or item.get("old", "").endswith(".py")) and item["status"] in TAKES_AWAY
            for item in files
        )

    def check(self, tree: Tree) -> list[Hit]:
        hits = []
        for path, found in sorted(tree.diagnostics.items()):
            if not self.reads(path):
                continue
            guarded, never_run = _guarded(tree, path, found)
            found = [
                item
                for item in found
                if item.line not in never_run and (item.code != "broken-import" or item.line not in guarded)
            ]
            hits += [Hit(path, item.line, item.source, title=item.message) for item in found[:PER_FILE]]
            if rest := found[PER_FILE:]:
                title = f"{len(rest)} more uses in this file of names the change removed, not listed"
                kinds = Counter(item.code for item in rest)
                listed = ", ".join(f"{kind} x{count}" for kind, count in kinds.most_common())
                hits.append(Hit(path, None, listed, title=title))
        return hits


def _guarded(tree: Tree, path: str, found: Sequence[Diagnostic]) -> tuple[set[int], set[int]]:
    """Each line of an import in `path` that a `try` catching `ImportError` guards, and each line after one of them
    `found` names, to the end of the innermost such `try` around it, which never runs once the import fails. Read by
    review: such an import was said to fail, where its fallback runs; and by an outside audit, a call below it in the
    same `try` was named."""
    module = tree.module(path) if path in tree.parsed else None
    if not isinstance(module, ast.Module):  # a file that does not parse holds no import to guard
        return set(), set()
    guarded = {
        line
        for node, held in guarded_imports(module)
        if held
        for line in (node.lineno, *(alias.lineno for alias in node.names))
    }
    bodies = import_guards(module)
    never_run: set[int] = set()
    for failed in {item.line for item in found if item.code == "broken-import" and item.line in guarded}:
        around = [(first, last) for first, last in bodies if first <= failed <= last]
        if around:
            never_run |= set(range(failed + 1, min(around, key=lambda body: body[1] - body[0])[1] + 1))
    return guarded, never_run
