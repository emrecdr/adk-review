"""What a change breaks where no diff shows it, as pyrefly reads the head's tree against the base's: a method, an
attribute, a parameter or a type the change altered, in a file it left alone or on a line of a changed file it kept;
a call the change added whose arguments do not fit another file's function, touched or not, or that gives any function
too many or too few; a call of an async function that nothing awaits; and a name the standard library lacks that the
change reads or imports. `types` reads each changed file alone, a name it imports read as `Any`, `callers` reads no
types, and `broken-uses` only the classes codegraph reads, so a call through any other object,
`store.repo().get_user(3)`, is read here or nowhere.
"""

from __future__ import annotations

import ast
import functools
import re
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from types import MappingProxyType

from ..rule_helpers import (
    PER_FILE,
    UNPACKED_EXTRA,
    Diagnostic,
    Entry,
    Hit,
    Tree,
    TreeRule,
    guarded_imports,
    is_test,
    name_of,
    nodes_in,
)

#: The kind of a call of an async function that nothing awaits, or that a condition reads as it is: its code never runs.
NEVER_AWAITED = "unused-coroutine"
#: Pyrefly's words for one that a condition reads. A test holds them.
IN_A_CONDITION = "used as a condition"
#: The kinds named on a line the change added: what a call, an attribute, a value or an override breaks across files,
#: which `types` cannot see, reading each changed file alone, a base class from another file `Any`. Read by review, and
#: reproduced: `bad-override` was left out as the change's own, and an override another file's change broke was named
#: by no rule where the change added a decorator above its `def`, whose error covers that line, or edited the `def`.
#: Measured, as the rule runs pyrefly, in working code: 0.34, 0.06 and 0.03 overrides a thousand lines of httpx,
#: pydantic and google-adk that do not fit a parent pyrefly names, where the ten kinds before it make 0.79, 3.58 and
#: 0.47.
ON_ADDED_LINES = (
    "missing-attribute",
    "missing-argument",
    "bad-argument-count",
    "unexpected-keyword",
    "bad-argument-type",
    "not-callable",
    "bad-return",
    "bad-assignment",
    "not-iterable",
    "unsupported-operation",
    "bad-override",
    NEVER_AWAITED,
)
#: Pyrefly's words for a diagnostic of those kinds that is no other file's doing, never named on a line the change
#: added: a method marked `@override` that no parent pyrefly reads holds, and a TypedDict that may hold extra items
#: unpacked into a call, `UNPACKED_EXTRA`, which on a kept line the change's own TypedDict made open. The run reads no
#: installed package, so under a class from one pyrefly says so of every method so marked. Read by the check before the
#: merge, and reproduced: with every override named there, a new tool on an installed base beside an edited helper was a
#: major finding a method, and of google-adk's own source written anew, 10 of the 15 overrides named said these words.
#: The pinned pyrefly's words: a test holds them, and fails where an update says it otherwise.
NOT_ON_ADDED_LINES = ("is marked as an override, but no parent class has a matching attribute", UNPACKED_EXTRA)
#: The kinds named on a line the change added wherever the function called is another file's, whether the change
#: touched it or not: a call's arguments that do not fit its parameters. Read by validation, and reproduced:
#: `total(2, 3.0, 4)` added into a module, `total` in one the change left alone, was named by no rule, `types` reading
#: the import as `Any`. Measured over this repository's last 200 Python commits and google-adk's last 150: nothing
#: named there, and each wrong call planted named. A TypedDict that may hold extra items unpacked into a call is left
#: out by its words, above: measured on litellm, it runs.
CALLED_ACROSS = ("missing-argument", "bad-argument-count", "unexpected-keyword")
#: The kinds named on a line the change added whatever function the call names, one of its own file or a
#: builtin among them: too many arguments or too few. Read by an outside audit, and reproduced: `len(parts, 99)` and
#: `self.charge()` added were named by no rule the default profile runs, `types` reading them alone. Measured as this
#: rule runs pyrefly, over 1.22 million lines of google-adk, pydantic, httpx and litellm: 12 such calls named that were
#: not before, 8 under an ignore comment their authors wrote, which no rule honours; and replayed over 350 commits of
#: this repository and google-adk, nothing named that was not before. And a coroutine never awaited, which no
#: rule named in new code. Measured the same way, over whole snapshots from the history of google-adk, litellm, Home
#: Assistant, the MCP SDK, autogen and this repository: five calls named, all in one version of google-adk,
#: `build_graph(...)` for `await build_graph(...)`, which a later commit fixed.
ANY_FUNCTION = ("missing-argument", "bad-argument-count", NEVER_AWAITED)
#: The kind of an import of a name its module lacks, which a `try` catching ImportError may guard.
LACKS_NAME = "missing-module-attribute"
#: What an `except` or a `contextlib.suppress` names where it provides for a name the running Python lacks.
LACKS_ERROR = frozenset({"AttributeError", "ImportError", "ModuleNotFoundError"})
#: A name code sets on an object, though not on `self`: `self.clock = …` sets nothing on `time`.
SET = re.compile(r"\.(?<=\w\.)(?<!\bself\.)(\w+)\s*=(?!=)")
#: What code sets a name on by a call: `setattr(logging, …)`.
SET_BY_CALL = re.compile(r"\bsetattr\(([\w.]+),")
#: What a call the change added that does not fit its function's parameters needs, and why.
CALL_FIX = (
    "Change the call to fit the parameters of the function it calls. Or change those parameters, and every caller."
)
CALL_WHY = "Python raises a TypeError at this call when the code runs."
#: What a coroutine never awaited needs, and why, on a line the change added or one it left alone alike.
AWAIT_FIX = (
    "Write `await` before the call, or before the name that keeps its coroutine. "
    "Where the function around it is not async, make it async, or use `asyncio.run()`."
)
AWAIT_WHY = "A coroutine runs only where something awaits it, and as a condition it is always true."
#: What a public name the standard library lacks needs, and why, on a line the change added that reads or imports it:
#: one Python removed, or one misspelt. Found by planting them: no rule the default profile runs named one it read, and
#: no rule at all one it imported. Measured over 2.5 million lines of installed packages, read as if a change had added
#: them: 11 lines named, one of them wrong code, one a name the stubs pyrefly reads leave out, and the rest a branch or
#: an annotation this Python never runs.
NAME_FIX = "Use a name this module has. The module's documentation says what replaced an old one."
NAME_WHY = (
    f"Python {sys.version_info.major}.{sys.version_info.minor} has no such name on any system, "
    "so the code that reads it raises an error."
)


class RadiusTypes(TreeRule):
    """Pyrefly runs over the head's Python files laid out as the head holds them, and over the same files as the base
    held them, each changed one as git holds it there, with the reviewer's configuration: no installed package, no
    ignore comment honoured. A diagnostic is the change's where the head holds it and the base did not, told apart by
    its file and kind and the base's own line for it, as the diff numbers a line the change kept; and, in a file the
    change edited, where a line may have moved, by the line's text for what that leaves. One on a line the change
    added is named where it is a call's, an attribute's or an override's that does not fit a parent pyrefly names,
    caused by another file the change touched, or a call's arguments that do not fit a function another file of the
    tree defines, touched or not, which `types`, reading the file alone, cannot see across files, or too many or too
    few for any function, which `types` names too where a profile runs it, or a call of an async function that nothing
    awaits, which no other rule names, or a public name the standard library lacks on every system, read or imported,
    where the code does not provide for it, as `_unprovided` says; an import a `try` guards against `ImportError` is
    left alone, as `callers` leaves it; and a test's file is not read. Measured over ADK, 31 method edits: 24 named, at
    59 call sites and 4 kept lines of the edited file, none wrongly; over this repository's last 195 commits, none
    wrongly, and one true break named, a value that may be None passed where a string is taken, which the next commit
    fixed; and on litellm, a parameter added first in `get_secret` shifted 11 calls' arguments that `callers` reads as
    fitting. Known limits: code without types reads as `Any`, and a use of it is not checked; a name an installed
    package holds reads as `Any` too; a tree the head's read did not hold whole is a floor; code loaded by name,
    `importlib` or `getattr`, is invisible to it; a standard name newer than the Python the reviewer runs on reads as
    missing, and so does an old one behind a test pyrefly does not read, as the `else` of a `hasattr`, while an old one
    its stubs still hold, as `collections.Mapping`, is not named; a file is in neither run where its path holds a name
    of other characters than letters, digits, `_`, `-`, a dot and a space, as one with a `~`, which one system may read
    otherwise than another; in a file the change edited, an error that left one line as another of the same text broke
    reads as that line moved; a coroutine kept under a name and never awaited is not named, nor is a future or another
    awaitable dropped; and a method marked `@override` whose parent's method another file's change removed is not named
    where the change added its line or its mark."""

    id = "radius-types"
    severity = "major"
    #: Measured over this repository's history: 34 of 37 false findings were tests, a dict that fills part of a
    #: `TypedDict` and a fake typed loosely, which a project rarely type-checks; a test the change breaks when it runs
    #: fails in the project's own test run.
    reads_tests = False
    title = "code the change left alone no longer type-checks"
    fix = "Change the code to fit what the change made, or keep what that code relied on."
    #: True of both kinds of hit, a line the change left alone and an added one another file's change breaks: read by
    #: review, one sentence a hit, picked by whether its line was added, patched a reason that held for one kind.
    why = "Code now gets a value of another type than it expects, so it fails or misbehaves when it runs."
    tool = "pyrefly-radius"
    # A test's file is in neither of pyrefly's runs, as the rule reads none of its findings: measured on ADK, half its
    # bytes tests, a run took 0.96 s where it took 1.59, the same findings.
    tool_settings = MappingProxyType(
        {
            "ignored": ("missing-import", "parse-error"),
            "added_kinds": ON_ADDED_LINES,
            "added_unless": NOT_ON_ADDED_LINES,
            "called": CALLED_ACROSS,
            "anywhere": ANY_FUNCTION,
            "tests": False,
        }
    )

    def needs_head(self, files: list[Entry]) -> bool:
        """A Python file the change touched: what depends on one it modified, moved or removed is in the head alone,
        and what one it added calls too. Not a test's, whose findings the rule reads none of and its runs leave out:
        read by review, on ADK a commit that edited one test read and parsed the whole project for nothing. A module
        moved into the tests was a source's: read by an audit, and reproduced, its callers were read by no run. Nor
        was a file renamed to Python's suffix, asked of its old path alone."""
        return any(
            (item["path"].endswith(".py") or item.get("old", "").endswith(".py"))
            and not (is_test(item["path"]) and is_test(item.get("old", item["path"])))
            for item in files
        )

    def check(self, tree: Tree) -> list[Hit]:
        hits = []
        # Read once, and only where a name is asked about: a read for each name took 1.6 s for 200, on google-adk.
        provided = functools.cache(functools.partial(_set_by_project, tree))
        for path, found in sorted(tree.diagnostics.items()):
            if not self.reads(path):
                continue
            found = _unprovided(tree, path, _certain(tree, path, _unguarded(tree, path, found)), provided)
            # At most `PER_FILE` listed, the rest counted in one finding, as `types` lists pyrefly's.
            shown = sorted(found[:PER_FILE], key=lambda item: item.line)
            added = tree.added.get(path, frozenset())
            # A diagnostic's whole range, as the rule weighs it: read by review, a call over several lines whose
            # argument line the change edited was given a kept line's fix on its first.
            hits += [
                self._listed(path, item, not added.isdisjoint(range(item.line, (item.last or item.line) + 1)))
                for item in shown
            ]
            if rest := found[PER_FILE:]:
                hits.append(_counted(path, rest))
        return hits

    @staticmethod
    def _listed(path: str, item: Diagnostic, added: bool) -> Hit:
        """One of pyrefly's diagnostics as a finding: a call's on a line the change added with a call's own fix and
        why, since that call is the change's to correct. Read by review: it carried the rule's, which tell the person
        to fit the code to what the change made, where the change's own call is what does not fit."""
        title = f"{item.code} {item.message}"
        if item.code == NEVER_AWAITED:
            return Hit(path, item.line, item.source, title=title, fix=AWAIT_FIX, why=AWAIT_WHY)
        if added and item.code in CALLED_ACROSS:
            return Hit(path, item.line, item.source, title=title, fix=CALL_FIX, why=CALL_WHY)
        if added and item.lacks:
            return Hit(path, item.line, item.source, title=title, fix=NAME_FIX, why=NAME_WHY)
        return Hit(path, item.line, item.source, title=title)


def _unguarded(tree: Tree, path: str, found: Sequence[Diagnostic]) -> Sequence[Diagnostic]:
    """`found` without each import of a name its module lacks that a `try` guards against `ImportError`: its fallback
    runs, so it breaks nothing, and `callers` and `broken-uses` leave it alone too. Read by an outside audit, and
    reproduced: it was named a major."""
    module = tree.parsed.get(path)
    if module is None or all(item.code != LACKS_NAME for item in found):
        return found
    guarded = {name.lineno for node, held in guarded_imports(module, names=True) if held for name in node.names}
    return [item for item in found if item.code != LACKS_NAME or item.line not in guarded]


def _unprovided(
    tree: Tree, path: str, found: Sequence[Diagnostic], provided: Callable[[], tuple[set[str], set[str]]]
) -> Sequence[Diagnostic]:
    """`found` without each name the standard library lacks that the code provides for: one in a `try` that names the
    error it raises, its fallback for another Python among them, or under a `contextlib.suppress` that does, and one
    the project sets on that module, as `provided` says. A broad `except` provides for none: a misspelt name stays
    unseen longest in an error's own path. Nor a private name: Python has most that the stubs leave out, as
    `typing._GenericAlias`."""
    found = [item for item in found if not (item.lacks and item.lacks[1].startswith("_"))]
    module = tree.parsed.get(path)
    if module is None or not any(item.lacks for item in found):
        return found
    tried: set[int] = set()
    for node in nodes_in(module, ast.Try, ast.TryStar, ast.With):
        if isinstance(node, ast.With):
            held = [item.context_expr for item in node.items if isinstance(item.context_expr, ast.Call)]
            kinds = [kind for call in held if _last(call.func) == "suppress" for kind in call.args]
        else:
            kinds = [kind for one in node.handlers if one.type for kind in getattr(one.type, "elts", [one.type])]
        if any(_last(kind) in LACKS_ERROR for kind in kinds):
            tried.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    names, modules = provided()
    return [
        item
        for item in found
        if item.lacks is None or not (item.line in tried or item.lacks[1] in names or item.lacks[0] in modules)
    ]


def _last(node: ast.expr) -> str:
    """The last part of the name `node` spells, `suppress` for `contextlib.suppress`."""
    return name_of(node).rpartition(".")[2]


def _set_by_project(tree: Tree) -> tuple[set[str], set[str]]:
    """Each name the project's code, a test's aside, sets on an object, `logging.TRACE = 5`, and each module it sets
    any name on through `setattr(logging, …)`, as many projects add a level of their own. Reproduced: such a level was
    a major where it was set and where it was read. Known limits, since the text alone is read: a name set on another
    object counts too, `app.version = …` for `sqlite3.version`, which then goes unnamed, and a `setattr` on the module
    under another name does not."""
    texts = [tree.sources[path] for path in tree.parsed]
    return (
        {name for text in texts for name in SET.findall(text)},
        {module for text in texts for module in SET_BY_CALL.findall(text)},
    )


def _certain(tree: Tree, path: str, found: Sequence[Diagnostic]) -> Sequence[Diagnostic]:
    """`found` without each coroutine that a condition on a line the change added reads by a name, `if self.pending:`:
    pyrefly keeps the type the name was last given across a call that sets it to None. Read by review, and reproduced:
    a right check was named a major. A condition that is the call itself, `if allowed():`, is always true."""
    module = tree.parsed.get(path)
    if module is None or not any(IN_A_CONDITION in item.message for item in found):
        return found
    calls = set()
    for node in nodes_in(module, ast.If, ast.While, ast.IfExp, ast.Assert):
        test = node.test
        while isinstance(test, ast.UnaryOp):  # `not allowed()`
            test = test.operand
        if isinstance(test, ast.Call):
            calls.add(test.lineno)
    named = tree.added.get(path, frozenset()) - calls
    return [item for item in found if IN_A_CONDITION not in item.message or item.line not in named]


def _counted(path: str, rest: Sequence[Diagnostic]) -> Hit:
    kinds = Counter(item.code for item in rest)
    return Hit(
        path,
        None,
        ", ".join(f"{kind} x{count}" for kind, count in kinds.most_common()),
        title=f"{len(rest)} more of pyrefly's findings in this file, not listed",
        fix="Run `pyrefly check` on the project to see each one. Its own settings and ignore comments can hide some.",
    )
