"""The code map: codegraph's graph of the change's base and of its head, built once a review from what the review
read already, the head's texts and parses and the base's texts of the files the change touched, with the project's
configuration as the merge base held it. The one module that imports codegraph. What reads it: the `broken-uses` rule,
through the tool adapter `broken`, and what the guidelines and the verifier are shown: the uses of what the change
touched, `uses_text`, and what its added lines call, `callees_text`.

The configuration is the merge base's for both graphs, read as text and never run: a branch cannot change how its own
imports resolve for its review. codegraph reads in it what pytest and the project's layout put on a file's path.
"""

from __future__ import annotations

import ast
import contextlib
import functools
import hashlib
from collections import defaultdict
from collections.abc import Callable, Collection, Container, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import codegraph
from codegraph.config import NAMES

from ..core.blast import is_test
from ..core.evidence import Entry, Evidence
from ..core.rules import Diagnostic, Tree
from ..core.secrets import holds_private_key
from ..core.text import lines_of, squash
from . import change
from .diff import added_lines, holds_code, hunk_lines, removed_lines
from .git import GitError, base_files

#: The statuses under which a file's base text differs from its head's: what the base graph reads anew.
_ALTERED = ("M", "T", "R", "D")
#: Said of each Python file the head's read left out, which codegraph lists as unparsed, never as missing.
_UNREAD_HEAD = "was not read whole at the head"
_UNREAD_BASE = "was not read whole at the base"
#: The further uses of one changed definition the guidelines are shown by file and line alone, past the calls shown
#: with the lines around them.
USES_LISTED = 10
#: The uses one step further of one changed definition the guidelines are shown, outside tests: the callers of a
#: definition that uses it. Measured over 328 commits: a median of none and 3 at the 90th percentile.
FURTHER_SHOWN = 5
#: The test files named as reaching one changed definition, through its users and pytest's fixtures.
TESTS_NAMED = 10
#: The definitions a changed line is read as touching, the innermost around it, and a call may run.
_DEFINITIONS = ("function", "method", "class")
#: A module's constant or a class's attribute, by codegraph's kind: what reads one may break where its value changed.
_CONSTANTS = ("variable",)
#: How a line uses a name, by codegraph's kind of use, as a finding says it.
_VERBS = {
    "call": "calls",
    "read": "reads",
    "base": "inherits from",
    "decorator": "decorates with",
    "annotation": "names in a type",
    "import": "imports",
    "fixture": "requests the fixture",
}
#: What a call whose arguments cannot fit does, by codegraph's reason, as CPython's TypeError says it.
_MISFITS = {
    "too many": "this call gives {target} more positional arguments than it takes",
    "missing": "this call gives {target} no value for its parameter `{name}`",
    "unknown keyword": "this call gives {target} the keyword `{name}`, which it does not take",
    "twice": "this call gives {target} its parameter `{name}` twice",
    "positional-only": "this call gives {target} its positional-only parameter `{name}` by keyword",
    "abstract": "this call creates {target}, which leaves the method `{name}` abstract",
}


@dataclass(frozen=True)
class CodeMap:
    """The two graphs a change is read against, and where git says the change moved each file it renamed."""

    base: codegraph.Graph
    head: codegraph.Graph
    moved: Mapping[str, str]  # each renamed file's path at the base, to its path at the head


def _python(entry: Entry) -> bool:
    return entry["path"].endswith(".py") or entry.get("old", "").endswith(".py")


def built(resolved: dict, tree: Tree | None, files: list[Entry], *, whole: bool) -> CodeMap | str | None:
    """The code map of a change, or why codegraph could not build it; None where there is nothing to map: no tree, a
    review of every file with no base (`--all`), or no Python file the change modified, moved or removed."""
    if tree is None or whole or not any(_python(f) and f["status"] in _ALTERED for f in files):
        return None
    try:
        return _built(resolved, tree, files)
    except GitError as exc:
        return f"git could not read the base's files ({exc})"
    except Exception as exc:  # noqa: BLE001 -- codegraph's failure, named for the rule that reads the map
        return f"codegraph raised {type(exc).__name__}: {exc}"


def _built(resolved: dict, tree: Tree, files: list[Entry]) -> CodeMap:
    # Read by an outside audit: looked for by the head's paths, a `pytest.ini` the change deleted was never read.
    config = base_files(resolved, (), named=NAMES)
    head_texts = {path: text for path, text in tree.sources.items() if path.endswith(".py")}
    facts = {
        path: codegraph.facts_of(path, text, module)
        for path, text in head_texts.items()
        if isinstance(module := tree.parsed.get(path), ast.Module)
    }
    head = codegraph.build(
        head_texts,
        commit="head",
        tests=is_test,
        extracted=facts,
        unread=dict.fromkeys(sorted(tree.unread), _UNREAD_HEAD),
        config=config,
    )
    # The base: the head's files, each Python file the change touched as the base held it, the facts of every other
    # file taken from the head's, as its text is the same.
    base_texts, unread = dict(head_texts), {}
    altered = [f for f in files if _python(f)]
    held = base_files(resolved, {f.get("old", f["path"]) for f in altered if f["status"] in _ALTERED})
    for f in altered:
        path, old = f["path"], f.get("old", f["path"])
        base_texts.pop(path, None)
        if f["status"] in _ALTERED:
            if old in held:
                base_texts[old] = held[old]
            elif old.endswith(".py"):
                unread[old] = _UNREAD_BASE
    kept = {path: one for path, one in facts.items() if path in base_texts and base_texts[path] == head_texts[path]}
    base = codegraph.build(base_texts, commit="base", tests=is_test, extracted=kept, unread=unread, config=config)
    moved = {f["old"]: f["path"] for f in files if f["status"] == "R" and "old" in f}
    return CodeMap(base=base, head=head, moved=moved)


def code_map(evidence: Evidence) -> CodeMap | str | None:
    """The review's code map, built at its first use and kept on the evidence until `_release` lets it go: the rule
    and the guidelines' calls read one map."""
    if "codemap" not in evidence:
        # No base to compare with: every file under `--all`, or `--try`'s files, read with no repository.
        resolved = evidence.get("preflight")
        whole = evidence.get("whole", False) or not resolved
        evidence["codemap"] = built(resolved or {}, evidence.get("tree"), evidence["files"], whole=whole)
    found = evidence["codemap"]
    return found if isinstance(found, CodeMap | str) else None


def identity() -> str:
    """codegraph as the cache key reads it: its version and a hash of its own code, since a pin may move between two
    commits of one version."""
    digest = hashlib.sha256()
    here = Path(codegraph.__file__).parent
    for path in sorted(here.rglob("*.py")):
        digest.update(path.relative_to(here).as_posix().encode() + b"\0" + path.read_bytes())
    return f"codegraph {codegraph.VERSION} {digest.hexdigest()[:16]}"


def broken(evidence: Evidence) -> dict[str, list[Diagnostic]] | str:
    """The `codegraph-diff` tool, by path at the head, or why the map could not be built: each use and each import at
    the head that reached, at the base, a definition or a module the head no longer holds; each call whose arguments
    cannot fit what it runs, and each import of a name its module binds no way, that the base did not hold so. A use
    codegraph reads as ambiguous, or as possibly broken by a name it cannot resolve, is not named: measured, those were
    mostly noise."""
    mapped = code_map(evidence)
    if not isinstance(mapped, CodeMap):
        return mapped or {}
    tree = evidence["tree"]
    sources = tree.sources if tree is not None else {}
    delta = codegraph.diff(mapped.base, mapped.head, mapped.moved)
    held = {symbol.id for symbol in mapped.head.symbols}
    paths = tree.paths if tree is not None else frozenset(file.path for file in mapped.head.files)

    def gone(lost: str) -> str:
        return _gone(lost, mapped.moved, held)

    said = [
        *(
            (one.head, "broken-use", f"this line {_VERBS.get(one.head.kind, 'uses')} {gone(one.lost)}")
            for one in delta.broken_uses
        ),
        *(
            (
                one.head,
                "broken-import"
                if one.head.name and _found(one.lost.partition("::")[0], paths)
                else "broken-module-import",
                f"this import names {gone(one.lost)}",
            )
            for one in delta.broken_imports
        ),
        *((one.use, "misfit", _misfit(one)) for one in delta.misfits),
        *(
            (one, "missing-import", f"this import names `{one.name}`, which `{one.target}` does not define")
            for one in delta.missing_imports
        ),
    ]
    texts = {at.path: lines_of(sources.get(at.path, "")) for at, _code, _message in said}
    found: dict[str, list[Diagnostic]] = {}
    for path, line, code, message in sorted((at.path, at.line, code, message) for at, code, message in said):
        lines = texts[path]
        source = lines[line - 1] if 0 < line <= len(lines) else ""
        found.setdefault(path, []).append(Diagnostic(line=line, source=source, code=code, message=message, known=False))
    return found


def _found(path: str, paths: frozenset[str]) -> bool:
    """Whether Python still finds the module the file `path` held among the head's `paths`: the file, `pkg.py` where
    `pkg/__init__.py` stood, or a folder of its name, a package or a namespace package. An import of a name such a
    module lacks raises ImportError, and of a module Python finds no more, ModuleNotFoundError. Read by review, and
    run: `from pkg.mod import name` of a removed module was read as the first, and `from pkg import name` once
    `pkg/__init__.py` was removed beside `pkg/sub.py` as the second, where that file defined `name`, and where it only
    passed it on, codegraph naming the file alone as lost."""
    folder = path.removesuffix("__init__.py").rstrip("/") if path.endswith("__init__.py") else path.removesuffix(".py")
    return path in paths or f"{folder}.py" in paths or any(one.startswith(f"{folder}/") for one in paths)


def _misfit(one: codegraph.Misfit) -> str:
    """A call whose arguments cannot fit the definition it runs, as CPython's TypeError says why."""
    said = _MISFITS.get(one.why, "this call cannot run {target}")
    return said.format(target=_named(one.symbol), name=one.name)


def _named(identifier: str) -> str:
    """A definition by its name and file, `path::qualname`, or a module by its file, as a finding names it."""
    path, by_name, qualname = identifier.partition("::")
    return f"`{qualname}` of `{path}`" if by_name else f"the module `{path}`"


def _gone(lost: str, moved: Mapping[str, str], held: Collection[str]) -> str:
    """What a broken use reached, and where it went: a definition by its name and file, or a module by its file; moved
    only where the moved file holds the definition at the head, `held` naming each the head holds. Read by review: a
    function renamed in a moved file was said to be moved there."""
    path, by_name, qualname = lost.partition("::")
    named = _named(lost)
    if path in moved and (not by_name or f"{moved[path]}::{qualname}" in held):
        return f"{named}, which the change moved to `{moved[path]}`"
    return f"{named}, which the change removed"


def callers_text(
    mapped: CodeMap | str | None, tree: Tree | None, files: list[Entry], skipped: Container[str] = ()
) -> str:
    """Who uses the changed code, as the guidelines read it: `uses_text` where codegraph built the map and answered,
    else `callers_of`'s. Read by review: the build was guarded, but a query of the map that raised ended the review."""
    if isinstance(mapped, CodeMap) and tree is not None:
        try:
            return uses_text(mapped, tree, files, skipped)
        except Exception:  # noqa: BLE001 -- codegraph's failure, read as a failed build is
            pass
    return change.callers_of(tree, files)


def callees_text(mapped: CodeMap | str | None, tree: Tree | None, files: list[Entry]) -> str:
    """What the lines the change added call, read or override, as the guidelines and the verifier read it: each call
    and method read from the map where codegraph built it and answered, each override as `callees_of` reads it; else
    `callees_of`'s alone. Measured over 308 commits: the map's held 1,554 of the 1,556 definitions the reviewer's own
    reading showed, and 136 more in 71 commits, a property's getter, a method through an object a declared return
    gives, a class made among them; the two it lacked were the reading's error, a parameter taken for the module another
    function imports."""
    calls = None
    if isinstance(mapped, CodeMap) and tree is not None:
        with contextlib.suppress(Exception):  # codegraph's failure, read as a failed build is
            calls = _calls(mapped, tree, files)
    return change.callees_of(tree, files, calls)


def _calls(mapped: CodeMap, tree: Tree, files: list[Entry]) -> list[change._Relied]:
    """Each project function, class or method a call or a decorator on a line the change added runs, each that only
    may run among them said to, and each property's getter a line it added reads, by the map, as `callees_of` takes
    them. Each module is read once for its definitions: read by review, and measured, a walk of the whole module for
    each call took 19.6 s for 8,000 calls into 4,000 functions."""
    added = {item["path"]: item["added_at"] for item in files if item["added_at"]}
    symbols = {symbol.id: symbol for symbol in mapped.head.symbols}
    held = functools.cache(lambda path: _definitions_in(tree, path))
    found: list[change._Relied] = []
    for use in mapped.head.uses:
        if use.kind not in ("call", "decorator", "read") or not _added(use, added):
            continue
        read = use.kind == "read"
        for target in (use.symbol,) if use.symbol else use.candidates:
            symbol = symbols.get(target)
            if symbol is None or not (_GETTERS & set(symbol.marks) if read else symbol.kind in _DEFINITIONS):
                continue
            if (node := _node(held(symbol.path), symbol)) is not None:
                may = _may(use, symbol.id)
                verb = ("may read" if may else "reads") if read else ("may call" if may else "calls")
                found.append((use.path, use.line, verb, symbol.qualname, (symbol.path, node)))
    return found


#: The marks of a method a read runs, its getter, as codegraph's `callees` reads them.
_GETTERS = frozenset({"property", "cached_property"})


def _definitions_in(tree: Tree, path: str) -> dict[str, list[change._Definition]]:
    """Each function, method and class the head's module `path` defines, by its name; none where the head did not
    read or parse its file."""
    module = change._module_of(tree, path)
    named: defaultdict[str, list[change._Definition]] = defaultdict(list)
    for node in ast.walk(module) if module is not None else ():
        if isinstance(node, change._DEFINITIONS):
            named[node.name].append(node)
    return named


def _node(named: Mapping[str, list[change._Definition]], symbol: codegraph.Symbol) -> change._Definition | None:
    """`symbol`'s definition among its module's, `named`, or None."""
    name = symbol.qualname.rpartition(".")[2]
    return next((node for node in named.get(name, ()) if symbol.first <= node.lineno <= symbol.head), None)


def _added(use: codegraph.Use, added: Mapping[str, frozenset[int]]) -> bool:
    """Whether the change added a line of `use`, a call's to the end of its arguments: it is the diff's to show then.
    Read by review: a call over several lines whose argument the change edited was shown as one it left alone, and a
    constant read on such a call's first line, which it did leave alone, was not shown."""
    lines = added.get(use.path)
    return lines is not None and not lines.isdisjoint(range(use.line, max(use.line, use.last) + 1))


def uses_text(mapped: CodeMap, tree: Tree, files: list[Entry], skipped: Container[str] = ()) -> str:
    """Who uses each definition the change touched, as the guidelines and the verifier read it: the calls, a `with`'s of
    its object's `__enter__` and `__exit__` among them, a class's creation where its `__init__` changed, a property's
    reads, the decorations and the pytest fixtures' requests, one a line, each that only may run it said to, the
    source's before the tests', the first `change.CALLS_SHOWN` with the lines around them and the rest by file and line;
    their callers one step further, outside tests; and the test files that reach it. A use on a line the change added is
    the diff's to show. A use in a file that holds a private key is named by its line, never shown. Every definition's
    shown uses come first, then the lines that name uses by file and line alone, so the guidelines' cut,
    `CALLERS_CAP_CHARS`, takes those first: measured over 328 commits, with each definition's lines together a cut at
    12,000 characters took 270 of the calls the reviewer's own reading showed, and 87 in this order. What uses a
    constant or a class's attribute the change touched comes after all of those, in the same order; and last, so cut
    first, the tests that reach each function of an added file, and each the change touched that no line it left alone
    uses, `_reached`. A file of `skipped`, the operator's skip list's, names nothing of its own: no guideline is shown
    it."""
    added = {item["path"]: item["added_at"] for item in files if item["added_at"]}
    files = [item for item in files if item["path"] not in skipped]
    changed = _changed(mapped, files)
    keyed = functools.cache(lambda path: holds_private_key(tree.sources.get(path, "")))
    lines: list[str] = []
    for kinds in (_DEFINITIONS, _CONSTANTS):
        named: list[str] = []
        for symbol in sorted(changed.values(), key=lambda symbol: (symbol.path, symbol.first)):
            if symbol.kind in kinds:
                first, rest = _uses(mapped.head, tree, symbol, added, keyed)
                lines += first
                named += rest
        lines += named
    return "\n".join(lines + _reached(mapped.head, files, changed, added))


def _reached(
    head: codegraph.Graph,
    files: list[Entry],
    changed: Mapping[str, codegraph.Symbol],
    added: Mapping[str, frozenset[int]],
) -> list[str]:
    """The test files that reach each function and method outside tests that `_uses` names none for: each of a file the
    change added, and each the change touched that no line it left alone uses; a file's together where they share them.
    One that no test is found to reach is not named: a call codegraph cannot resolve may reach it, so its answer is "at
    least"."""
    new = {item["path"] for item in files if item["status"] == "A"}
    shared: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    for symbol in head.symbols:
        if symbol.kind not in ("function", "method") or is_test(symbol.path):
            continue
        if symbol.path not in new and (
            symbol.id not in changed or not all(_added(use, added) for use in head.callers(symbol.id, tests=True))
        ):
            continue
        if tests := _tests(head, symbol):
            shared[symbol.path, tests].append(f"`{symbol.qualname}`")
    return [
        f"- tests that reach {', '.join(names)} of `{squash(path)}`: {tests}"
        for (path, tests), names in sorted(shared.items())
    ]


def _tests(head: codegraph.Graph, symbol: codegraph.Symbol) -> str:
    """The test files that reach `symbol`, through its users and pytest's fixtures, by name; blank where none does. A
    `conftest.py` is none: pytest runs no test of it, and one that requests its fixture is reached itself."""
    reached = {user.partition("::")[0] for user in head.used_by(symbol.id, tests=True, transitive=True)}
    tests = sorted(path for path in reached if is_test(path) and PurePosixPath(path).name != "conftest.py")
    more = len(tests) - TESTS_NAMED
    return ", ".join(f"`{squash(path)}`" for path in tests[:TESTS_NAMED]) + (f", and {more} more" if more > 0 else "")


def _changed(mapped: CodeMap, files: list[Entry]) -> dict[str, codegraph.Symbol]:
    """The innermost function, method or class around each line a changed Python file's change added, at the head, or
    removed, where the base held it, each once and as the head names it; none in a file the change added, whose
    functions' tests `_reached` names. Outside a function and a method, each constant and class's attribute there too,
    `WIDTH, HEIGHT = 80, 24` two: an attribute a method sets is the method's change. A blank or a comment line is never
    a class's change: there it lies between two methods; it is a constant's, as a line of a string may open with `#`.
    Read by review: a removed line placed by the line before it, `class Billing:` above a method's changed first line,
    read as the class's change, and each creation of it was shown; so did a blank line before a method the change added;
    and a function whose string changed in a blank or a `#` line alone showed no caller. Where the base copy was not
    read, a removed line is placed at the head by the line before it, as no base definition holds it, and is no
    constant's change: a line taken out below `LIMIT = 1` read as one."""
    heads, bases = _by_file(mapped.head), _by_file(mapped.base)
    unread = {file.path for file in mapped.base.files if not file.parsed}
    named = {symbol.id: symbol for symbol in mapped.head.symbols}
    found: dict[str, codegraph.Symbol] = {}
    for item in files:
        if item["status"] == "A" or not item["path"].endswith(".py"):
            continue
        path, old = item["path"], item.get("old", item["path"])
        diff = item["diff"] or ""
        if old in unread:
            held = [symbol for symbol in heads[path] if symbol.kind in _DEFINITIONS]
            removed = (held, [(line, raw[1:]) for line, raw in hunk_lines(diff) if raw[:1] == "-"])
        else:
            removed = (bases[old], removed_lines(diff))
        for held, lines in ((heads[path], added_lines(diff)), removed):
            for text, around in _around(held, lines):
                inner = max(
                    (symbol for symbol in around if symbol.kind in _DEFINITIONS),
                    key=lambda symbol: (symbol.first, -symbol.last),
                    default=None,
                )
                if inner is not None and inner.kind != "class":
                    touched = [inner]
                else:
                    touched = [symbol for symbol in around if symbol.kind in _CONSTANTS]
                    if inner is not None and holds_code(text):
                        touched.append(inner)
                for one in touched:
                    if (symbol := named.get(f"{path}::{one.qualname}")) is not None:
                        found[symbol.id] = symbol
    return found


def _by_file(graph: codegraph.Graph) -> defaultdict[str, list[codegraph.Symbol]]:
    """Each function, method, class, constant and attribute `graph` holds, by its file."""
    held: defaultdict[str, list[codegraph.Symbol]] = defaultdict(list)
    for symbol in graph.symbols:
        held[symbol.path].append(symbol)
    return held


def _around(
    symbols: list[codegraph.Symbol], lines: list[tuple[int, str]]
) -> Iterator[tuple[str, list[codegraph.Symbol]]]:
    """The text of each of a file's changed `lines`, in their order, with those of its `symbols` the line stands in.
    Measured: with every symbol asked of every changed line, a change of 12,000 constants took 9 s; and with each line
    of the file indexed, one line changed in a tuple of 8,000 names took 3 GB."""
    left, here = sorted(symbols, key=lambda symbol: symbol.first)[::-1], []  # the first one last, to pop
    for line, text in lines:
        while left and left[-1].first <= line:
            here.append(left.pop())
        here = [symbol for symbol in here if line <= symbol.last]
        yield text, here


def _uses(
    head: codegraph.Graph,
    tree: Tree,
    symbol: codegraph.Symbol,
    added: Mapping[str, frozenset[int]],
    keyed: Callable[[str], bool],
) -> tuple[list[str], list[str]]:
    """One changed definition's users, one step further and its tests, as `uses_text` says: the
    uses shown with the lines around them, and apart, the lines that name the rest by file and line. Each use through
    an object codegraph follows is shown: measured over 308 commits, codegraph 0.5.0 found 322 that today's reading
    did not, and each sampled was real."""
    # One use a line: codegraph 0.5.0 keeps two calls apart where their arguments differ, `f(1) + f(x=2)`, and a line
    # that surely runs `symbol` says so where another call on it only may.
    found: dict[tuple[str, int], codegraph.Use] = {}
    constant = symbol.kind in _CONSTANTS
    for use in head.uses_of(symbol.id, tests=True) if constant else head.callers(symbol.id, tests=True):
        if _added(use, added):
            continue
        held = found.get(key := (use.path, use.line))
        if held is None or (_may(held, symbol.id) and not _may(use, symbol.id)):
            found[key] = use
    users = [*found.values()]
    if not users:
        return [], []
    hidden = {path for path in {use.path for use in users} if keyed(path)}
    seen: defaultdict[str, int] = defaultdict(int)
    ranked = []
    for use in sorted(users, key=lambda use: (is_test(use.path), use.path, use.line)):
        ranked.append(((use.path in hidden, is_test(use.path), seen[use.path]), use))
        seen[use.path] += 1
    ordered = [use for _rank, use in sorted(ranked, key=lambda pair: pair[0])]
    shown = [use for use in ordered if use.path not in hidden][: change.CALLS_SHOWN]
    rest = ordered[len(shown) :]
    lines: list[str] = []
    if rest:
        more = len(rest) - USES_LISTED
        listed = ", ".join(f"`{squash(use.path)}:{use.line}`" for use in rest[:USES_LISTED])
        noun = "use" if len(rest) == 1 else "uses"
        lines.append(
            f"- {len(rest)} more {noun} of {_of(symbol)}: {listed}" + (f", and {more} more" if more > 0 else "")
        )
    if not constant:  # who calls what reads a constant says little of it
        lines += _further(head, symbol, users, added)
    if tests := _tests(head, symbol):
        lines.append(f"- tests that reach {_of(symbol)}: {tests}")
    return [_shown(tree, symbol, use) for use in shown], lines


def _of(symbol: codegraph.Symbol) -> str:
    """`symbol` by its name and its file, for a line apart from the uses shown. Read by review: with two files'
    constants of one name changed, `2 more uses of `TIMEOUT`` said which of neither."""
    return f"`{symbol.qualname}` of `{squash(symbol.path)}`"


def _used(use: codegraph.Use, user: str) -> str:
    """How `use` uses the definition `user`, by its id, as a line one step further names it: a read of a property or
    a call, each that only may run it said so. Read by review: a property's read was said to call it."""
    may, name = _may(use, user), user.partition("::")[2]
    if use.kind == "read":
        return f"{'may read' if may else 'reads'} `{name}`"
    return f"{'may call' if may else 'calls'} `{name}()`"


def _may(use: codegraph.Use, target: str) -> bool:
    """Whether `use` may run the definition `target`, by its id, and need not: it reaches a member of one of several
    classes, or, dispatched, a definition `target` overrides or a class whose subclass `target` makes, which runs only
    where the object is of that class. Read by a simplify pass: `cls()` in a class method read as a sure creation of
    each subclass."""
    if not use.symbol:  # one of its candidates
        return True
    return use.dispatch and use.symbol not in (target, target.rpartition(".")[0])


def _shown(tree: Tree, symbol: codegraph.Symbol, use: codegraph.Use) -> str:
    """One use with the lines around it, numbered as the head numbers them, as `callers_of` shows a call."""
    owner, _, name = symbol.qualname.rpartition(".")
    may = _may(use, symbol.id)
    if symbol.kind in _CONSTANTS:
        verb = f"{'may use' if may else _VERBS.get(use.kind, 'uses')} `{symbol.qualname}`"
    elif use.kind == "fixture":
        verb = f"requests the fixture `{use.name}`"
    elif use.kind == "decorator":
        verb = f"decorates with `{symbol.qualname}`"
    elif use.kind == "read":  # a property's, which runs its getter (codegraph 0.5.0)
        verb = f"{'may read' if may else 'reads'} `{symbol.qualname}`"
    elif name in ("__init__", "__new__") and owner and symbol.id not in (use.symbol, *use.candidates):
        verb = f"{'may create' if may else 'creates'} `{owner}`"
    else:
        verb = f"{'may call' if may else 'calls'} `{symbol.qualname}()`"
    numbered = change.numbered_around(tree, use.path, use.line)
    return f"- `{squash(use.path)}` {verb} from `{squash(symbol.path)}`:\n{numbered}"


def _further(
    head: codegraph.Graph, symbol: codegraph.Symbol, users: list[codegraph.Use], added: Mapping[str, frozenset[int]]
) -> list[str]:
    """The callers, outside tests, of each definition outside tests that uses the changed one, `symbol`: one step
    further, by file and line, at most `FURTHER_SHOWN`, the rest counted, each naming `symbol` and its file. Read by
    review: all come after every definition's shown calls, and with two definitions changed, a line named neither."""
    known = {(use.path, use.line) for use in users}
    found: list[tuple[codegraph.Use, str]] = []
    for user in dict.fromkeys(use.user_id for use in users if use.user and not is_test(use.path)):
        for use in head.callers(user):
            if (use.path, use.line) not in known and not _added(use, added):
                known.add((use.path, use.line))
                found.append((use, user))
    lines = [
        f"- one step further from {_of(symbol)}: `{squash(use.path)}:{use.line}` in "
        f"`{use.user or 'the module'}` {_used(use, user)}"
        for use, user in found[:FURTHER_SHOWN]
    ]
    if (more := len(found) - FURTHER_SHOWN) > 0:
        lines.append(f"- {more} more one step further from {_of(symbol)}, not shown")
    return lines
