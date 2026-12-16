"""Code the change breaks, as codegraph's diff of the code map reads it: a call, a read, a base class, a decorator, a
type, an import or a pytest fixture that reached a definition or a module at the base and reaches nothing at the head; a
call whose arguments cannot fit what it runs; and an import of a name its module binds no way.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Sequence

from ..rule_helpers import PER_FILE, Diagnostic, Entry, Hit, Tree, TreeRule, guarded_imports, import_guards

#: The statuses under which a change can take a name away: a file modified, retyped, moved or removed.
TAKES_AWAY = ("M", "T", "R", "D")
#: The codes of a finding at an import, which a `try` catching ImportError may guard.
IMPORTS = ("broken-import", "broken-module-import", "missing-import")
#: Those of a name its module lacks, removed or never defined: Python raises ImportError, never ModuleNotFoundError.
NAMED = ("broken-import", "missing-import")


class BrokenUses(TreeRule):
    """codegraph builds a graph of the base and one of the head, from the texts the review read, each import resolved as
    Python and pytest would run the file, with the project's configuration as the merge base held it. A use is broken
    where it reached a definition or a module at the base and the head holds it no more: a function or a method renamed
    and still called, through an import or `self`; a class's base or decorator gone; a module moved and still imported
    by its old name, the finding naming where it went; a pytest fixture renamed and still requested, in a test's
    parameters or `usefixtures`. A call is broken where its arguments cannot fit what it runs, as CPython's TypeError
    says why: too many, a required parameter missing, a keyword the definition does not take, a parameter given twice or
    a positional-only one by keyword, or an abstract class created; an import is, where its plain module binds the name
    no way. Each of those only where the base did not hold it so. Measured on 154 planted renames and moves over eight
    projects: a review under `default-rules` named 93% of the sites a break reached, 36% before this rule, and no false
    finding more; over 1,797 real commits, an earlier build named three breaks, one false, a shape codegraph has fixed
    since. Known limits: a call through an object of a type the code does not state, `repo.get_user()`, is read by
    `radius-types` alone; a use codegraph reads as ambiguous, or one it cannot resolve whose name matches, is not named;
    a file the head's read left out is a floor, never a removal; a change that adds Python files alone builds no map, so
    a call there that does not fit is read by `radius-types` alone; a branch that moves its source folder and updates
    the configuration to match is read by the merge base's, so its imports of the moved code read as broken; an import a
    `try` guards against `ImportError` is left alone, as `callers` leaves it, since its fallback runs; and code loaded
    by name, `getattr` or a string `importlib` does not name, is invisible to it."""

    id = "broken-uses"
    severity = "major"
    #: A fixture and a patch target live in tests, and a test the change breaks fails in the project's own run.
    reads_tests = True
    title = "a use the change breaks: a name it removed, a name its module lacks, or arguments that do not fit"
    fix = "Change each use to a name that exists and arguments that fit, or keep the old code."
    why = "This code fails when it runs, since what it uses is not there or takes other arguments."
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
                if item.line not in never_run and (item.code not in IMPORTS or item.line not in guarded)
            ]
            hits += [Hit(path, item.line, item.source, title=item.message) for item in found[:PER_FILE]]
            if rest := found[PER_FILE:]:
                title = f"{len(rest)} more uses in this file that the change breaks, not listed"
                kinds = Counter(item.code for item in rest)
                listed = ", ".join(f"{kind} x{count}" for kind, count in kinds.most_common())
                hits.append(Hit(path, None, listed, title=title))
        return hits


def _guarded(tree: Tree, path: str, found: Sequence[Diagnostic]) -> tuple[set[int], set[int]]:
    """Each line of an import `found` names in `path` that a `try` guards, catching the `ImportError` it raises, and
    each line after it to the end of the innermost such `try` around it, which never runs once the import fails. Read
    by review: such an import was said to fail, where its fallback runs; by an outside audit, a call below it in the
    same `try` was named; and by review, run, `except ModuleNotFoundError` was read as catching an import of a name its
    module lacks, which raises ImportError. Known limit: `from pkg import mod` of a module the change removed raises
    ImportError too, and such a guard is still read as catching it."""
    module = tree.module(path) if path in tree.parsed else None
    if not isinstance(module, ast.Module) or all(item.code not in IMPORTS for item in found):
        return set(), set()  # a file that does not parse, or where no import is named, has no import to leave alone
    guarded: set[int] = set()
    never_run: set[int] = set()
    for names in (False, True):
        lines = {
            line
            for node, held in guarded_imports(module, names=names)
            if held
            for line in (node.lineno, *(alias.lineno for alias in node.names))
        }
        bodies = import_guards(module, names=names)
        for failed in {item.line for item in found if item.code in IMPORTS and (item.code in NAMED) == names}:
            if failed not in lines:
                continue
            guarded.add(failed)
            around = [(first, last) for first, last in bodies if first <= failed <= last]
            if around:
                never_run |= set(range(failed + 1, min(around, key=lambda body: body[1] - body[0])[1] + 1))
    return guarded, never_run
