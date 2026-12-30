"""Code the change breaks, as codegraph's diff of the code map reads it: a call, a read, a base class, a decorator, a
type, an import or a pytest fixture that reached a definition or a module at the base and reaches nothing at the head; a
call whose arguments cannot fit what it runs; and an import of a name its module binds no way.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Sequence

from ..rule_helpers import (
    PER_FILE,
    Diagnostic,
    Entry,
    Hit,
    Tree,
    TreeRule,
    caught_by,
    guarded_imports,
    is_test,
    name_of,
)

#: The statuses under which a change can take a name away: a file modified, retyped, moved or removed.
TAKES_AWAY = ("M", "T", "R", "D")
#: The codes of a finding at an import, which a `try` catching ImportError may guard.
IMPORTS = ("broken-import", "broken-module-import", "missing-import")
#: Those of a name its module lacks, removed or never defined: Python raises ImportError, never ModuleNotFoundError.
NAMED = ("broken-import", "missing-import")
#: What ends an `except` that leaves: the code below its `try` runs only where nothing failed.
_LEAVES = (ast.Return, ast.Continue, ast.Break, ast.Raise)
#: The names of pytest's and unittest's calls a test asks for an exception with, as a `with` item or given a lambda.
_RAISES = ("raises", "RaisesExc", "assertRaises", "assertRaisesRegex", "assertRaisesRegexp")


class BrokenUses(TreeRule):
    """codegraph builds a graph of the base and one of the head, from the texts the review read, each import resolved as
    Python and pytest would run the file, with the project's configuration as the merge base held it. A use is broken
    where it reached a definition or a module at the base and the head holds it no more: a function or a method renamed
    and still called, through an import or `self`; an `__enter__` or `__exit__` gone that a `with` runs; a class's base
    or decorator gone; a module moved and still imported by its old name, the finding naming where it went; an import of
    a name through a module that only passed it on; a name read or patched through a module that no longer imports it; a
    pytest fixture renamed and still requested, in a test's parameters or `usefixtures`. A call is broken where its
    arguments cannot fit what it runs, as CPython's TypeError says why: too many, a required parameter missing, a
    keyword the definition does not take, a parameter given twice or a positional-only one by keyword, or an abstract
    class created; an import is, where its plain module binds the name no way. Each of those only where the base did not
    hold it so. Measured on 154 planted renames and moves over eight projects: a review under `default-rules` named 93%
    of the sites a break reached, 36% before this rule, and no false finding more; over 1,797 real commits, an earlier
    build named three breaks, one false, a shape codegraph has fixed since. Known limits: a call through an object whose
    class codegraph cannot read, such as what a method returns with no type hint, `store.repo().get_user()`, is read by
    `radius-types` alone; a use codegraph reads as ambiguous, or one it cannot resolve whose name matches, is not named;
    nor is one on an object whose class, or a base of it in the project, has a `__getattr__` or a `__getattribute__`,
    which may answer the removed name, though it may raise, or stand under `if TYPE_CHECKING:` alone, nor a patch of
    such a class by a name the code assigns, `U = User`, or a plain read through `cls`, while one a subclass's or a
    metaclass's answers is named; nor is a method `object` answers once its class drops it, `super().__init__()`, which
    runs, or `super().__init__(1)` and `User(1)`, which fail and which `radius-types` alone names; nor is a name its
    module now imports under `if TYPE_CHECKING:` alone, which no rule names; nor is a member read by the class's own
    name and not called at once, `User.old`, which `radius-types` names, or `getattr(User, "old")`, which no rule does,
    nor `getattr(build(), "old")`, on what a call returns; nor any use of a member removed from a class with a base
    outside the project, which may still hold it: `radius-types` names one where the base is Python's own, and no rule
    one where an installed package holds it; `radius-types` reads no test's file, so what is left to it here goes
    unnamed in one; a file the head's read left out is a floor, never a removal; a change that adds Python files alone
    builds no map, so a call there that does not fit is read by `radius-types` alone; a branch that moves its source
    folder and updates the configuration to match is read by the merge base's, so its imports of the moved code read as
    broken; an import a `try` guards against `ImportError` is left alone, as `callers` leaves it, since its fallback
    runs, and so is a call a test expects to raise TypeError, the last statement in `with pytest.raises(TypeError)` or
    in a `try` whose `except` names TypeError, or a lambda `assertRaises` is given, and a call on the same line, since
    codegraph's uses carry no column; a test's call of a function it replaces is held to the project's own, though the
    fake takes other arguments; a call under `if hasattr(app, "old"):` is named, though it never runs once `old` is
    gone, and so are a use of a name its module binds again by a loop, a `with`, a walrus, a `match` or `globals()`, and
    `import pkg` where `pkg/__init__.py` or `pkg.py` went and a folder `pkg/` stays, which Python imports as a namespace
    package; an import under `if TYPE_CHECKING:` is said to fail when it runs, where the type check alone fails; and a
    name only the run works out, `getattr(app, name)`, or one a plain string holds, is invisible to it."""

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
            expected = _expected(tree, path) if any(item.code == "misfit" for item in found) else set()
            found = [
                item
                for item in found
                if item.line not in never_run
                and (item.code not in IMPORTS or (item.line, item.code in NAMED) not in guarded)
                and (item.code != "misfit" or item.line not in expected)
            ]
            hits += [Hit(path, item.line, item.source, title=item.message) for item in found[:PER_FILE]]
            if rest := found[PER_FILE:]:
                title = f"{len(rest)} more uses in this file that the change breaks, not listed"
                kinds = Counter(item.code for item in rest)
                listed = ", ".join(f"{kind} x{count}" for kind, count in kinds.most_common())
                hits.append(Hit(path, None, listed, title=title))
        return hits


def _expected(tree: Tree, path: str) -> set[int]:
    """The lines of each call in the test `path` expects to raise TypeError: the last statement before any that
    fails the test, of a `with` that asks for it, `pytest.raises(TypeError)` or unittest's `assertRaises`, or of a
    `try` whose `except` names TypeError; and a lambda such a call is given, `assertRaises(TypeError, lambda: ...)`.
    Read by review, and run: such a test was named a major break; and a setup call above that statement, and a
    source's `except Exception` or helper named `raises`, which hide the TypeError, were left alone."""
    if not is_test(path):
        return set()
    module = tree.module(path) if path in tree.parsed else None
    found: list[ast.stmt | ast.expr] = []
    for node in ast.walk(module) if isinstance(module, ast.Module) else ():
        if isinstance(node, ast.With | ast.AsyncWith | ast.Try | ast.TryStar):
            if isinstance(node, ast.With | ast.AsyncWith):
                expects = any(_asks_for_type_error(item.context_expr) for item in node.items)
            else:
                expects = any("TypeError" in caught_by(handler.type) for handler in node.handlers)
            body = list(node.body)
            while len(body) > 1 and _fails(body[-1]):
                body.pop()  # read by review: unittest's `try: call; self.fail()` ends on the fail
            found += body[-1:] if expects else []
        elif isinstance(node, ast.Call) and _asks_for_type_error(node):
            found += [argument for argument in node.args[1:] if isinstance(argument, ast.Lambda)]
    return {line for one in found for line in _lines([one])}


def _fails(statement: ast.stmt) -> bool:
    """Whether `statement` only fails the test where the call above it did not raise: `self.fail(...)`,
    `pytest.fail(...)`, `assert False` or `raise AssertionError`. Read by review: any method named `fail`, `job.fail()`,
    was read so, and the broken setup call above it left alone."""
    if isinstance(statement, ast.Raise):
        raised = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
        return raised is not None and name_of(raised) == "AssertionError"
    if isinstance(statement, ast.Assert):
        return isinstance(statement.test, ast.Constant) and not statement.test.value
    call = statement.value if isinstance(statement, ast.Expr) else None
    return isinstance(call, ast.Call) and name_of(call.func) in ("self.fail", "pytest.fail")


def _asks_for_type_error(context: ast.expr) -> bool:
    """Whether `context`, a `with` item or a call given a lambda, asks for TypeError: a call `_RAISES` names, given
    TypeError by position or as `expected_exception`."""
    if not isinstance(context, ast.Call) or name_of(context.func).rsplit(".", 1)[-1] not in _RAISES:
        return False
    named = [keyword.value for keyword in context.keywords if keyword.arg == "expected_exception"]
    return any("TypeError" in caught_by(kind) for kind in [*context.args[:1], *named])


def _guarded(tree: Tree, path: str, found: Sequence[Diagnostic]) -> tuple[set[tuple[int, bool]], set[int]]:
    """Each line of an import `found` names in `path` that a `try` guards, catching the `ImportError` it raises, with
    whether the import is of a name (`NAMED`), as two imports on one line may differ; and each line that never runs once
    the import fails: those after it to the end of the innermost such `try`'s body, and, where the import is a statement
    of the body itself, since one under an `if` may not run, that `try`'s `else:` and, where each `except` leaves, the
    code below the `try`. Read by review: such an import was said to fail, where its fallback runs; by outside audits, a
    call below it in the same `try` was named, and one in its `else:`; and by review, run, `except ModuleNotFoundError`
    was read as catching an import of a name its module lacks, which raises ImportError. Known limits: `from pkg import
    mod` of a module the change removed raises ImportError too, as does `from pkg import name` where the file that held
    `name` went with the line of `pkg` that passed it on, and such a guard is still read as catching both; and two
    imports joined by `;` on one line are each read against the guard, so the second is named though it never runs where
    the guard catches the first's error: codegraph's imports carry no column to order them by."""
    module = tree.parsed.get(path)
    if module is None or all(item.code not in IMPORTS for item in found):
        return set(), set()  # a file that does not parse, or where no import is named, has no import to leave alone
    guarded: set[tuple[int, bool]] = set()
    never_run: set[int] = set()
    blocks = _blocks(module)
    for names in (False, True):
        failed = {item.line for item in found if item.code in IMPORTS and (item.code in NAMED) == names}
        for node, guard in guarded_imports(module, names=names):
            if guard is None or not (lost := failed.intersection(alias.lineno for alias in node.names)):
                continue
            guarded |= {(line, names) for line in lost}
            never_run |= {line for line in _lines(guard.body) if line > min(lost)}
            if node in guard.body and not isinstance(guard, ast.With):
                never_run |= set(_lines(guard.orelse))
                if all(isinstance(handler.body[-1], _LEAVES) for handler in guard.handlers):
                    block = blocks[guard]
                    never_run |= set(_lines(block[block.index(guard) + 1 :]))
    return guarded, never_run


def _blocks(module: ast.Module) -> dict[ast.stmt, list[ast.stmt]]:
    """Each statement of `module`, and the block it stands in. Measured: with the module walked again for each guarded
    import that fails, 200 of them below 5,000 functions took 12 s."""
    held = (getattr(node, name, None) for node in ast.walk(module) for name in ("body", "orelse", "finalbody"))
    return {statement: block for block in held if isinstance(block, list) for statement in block}


def _lines(block: Sequence[ast.stmt | ast.expr]) -> range:
    """The lines `block`, the statements one under another, stands on, the decorators above its first among them; none
    where it holds none."""
    if not block:
        return range(0)
    first = min(one.lineno for one in (block[0], *getattr(block[0], "decorator_list", ())))
    return range(first, (block[-1].end_lineno or block[-1].lineno) + 1)
