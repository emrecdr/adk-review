"""The code map: codegraph's graph of the change's base and of its head, built once a review from what the review
read already, the head's texts and parses and the base's texts of the files the change touched, with the project's
configuration as the merge base held it. The one module that imports codegraph. What reads it: the `broken-uses` rule,
through the tool adapter `broken`, and the calls the guidelines and the verifier are shown, `uses_text`.

The configuration is the merge base's for both graphs, read as text and never run: a branch cannot change how its own
imports resolve for its review. codegraph reads in it what pytest and the project's layout put on a file's path.
"""

from __future__ import annotations

import ast
import functools
import hashlib
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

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
#: The definitions a changed line is read as touching: the innermost function, method or class around it.
_DEFINITIONS = ("function", "method", "class")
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

    def gone(lost: str) -> str:
        return _gone(lost, mapped.moved, held)

    said = [
        *(
            (one.head, "broken-use", f"this line {_VERBS.get(one.head.kind, 'uses')} {gone(one.lost)}")
            for one in delta.broken_uses
        ),
        *((one.head, "broken-import", f"this import names {gone(one.lost)}") for one in delta.broken_imports),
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


def callers_text(mapped: CodeMap | str | None, tree: Tree | None, files: list[Entry]) -> str:
    """Who uses the changed code, as the guidelines read it: `uses_text` where codegraph built the map and answered,
    else `callers_of`'s. Read by review: the build was guarded, but a query of the map that raised ended the review."""
    if isinstance(mapped, CodeMap) and tree is not None:
        try:
            return uses_text(mapped, tree, files)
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
    if isinstance(mapped, CodeMap) and tree is not None:
        try:
            return change.callees_of(tree, files, _calls(mapped, tree, files))
        except Exception:  # noqa: BLE001 -- codegraph's failure, read as a failed build is
            pass
    return change.callees_of(tree, files)


def _calls(mapped: CodeMap, tree: Tree, files: list[Entry]) -> list[tuple[str, int, str, str, tuple[str, _Node]]]:
    """Each project function, class or method a call on a line the change added runs, each that only may run among
    them said to, and each method a line it added reads, a property's getter, by the map, as `callees_of` takes them."""
    added = {item["path"]: set(item["added_at"]) for item in files if item["path"].endswith(".py") and item["added_at"]}
    symbols = {symbol.id: symbol for symbol in mapped.head.symbols}
    found: list[tuple[str, int, str, str, tuple[str, _Node]]] = []
    for use in mapped.head.uses:
        lines = added.get(use.path)
        if (
            not lines
            or use.kind not in ("call", "read")
            or lines.isdisjoint(range(use.line, max(use.line, use.last) + 1))
        ):
            continue
        for target in (use.symbol,) if use.symbol else use.candidates:
            symbol = symbols.get(target)
            if symbol is None or symbol.kind not in (("method",) if use.kind == "read" else _CALLED):
                continue
            if (node := _node(tree, symbol)) is not None:
                verb = "reads" if use.kind == "read" else "calls" if use.symbol else "may call"
                found.append((use.path, use.line, verb, symbol.qualname, (symbol.path, node)))
    return found


#: What a call may run, by the kind of its definition.
_CALLED = ("function", "method", "class")

type _Node = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def _node(tree: Tree, symbol: codegraph.Symbol) -> _Node | None:
    """`symbol`'s definition as the head's module holds it; None where the head did not read or parse its file."""
    module = change._module_of(tree, symbol.path)
    name = symbol.qualname.rpartition(".")[2]
    for node in ast.walk(module) if module is not None else ():
        if isinstance(node, _Node.__value__) and node.name == name and symbol.first <= node.lineno <= symbol.head:
            return node
    return None


def uses_text(mapped: CodeMap, tree: Tree, files: list[Entry]) -> str:
    """Who uses each definition the change touched, as the guidelines and the verifier read it: the calls, a class's
    creation where its `__init__` changed, a property's reads, the decorations and the pytest fixtures' requests, one
    a line, each that only may run it said to, the source's before the
    tests', the first `change.CALLS_SHOWN` with the lines around them and the rest by file and line; their callers one
    step further, outside tests; and the test files that reach it. A use on a line the change added is the diff's to
    show. A use in a file that holds a private key is named by its line, never shown. Every definition's shown uses
    come first, then the lines that name uses by file and line alone, so the guidelines' cut, `CALLERS_CAP_CHARS`,
    takes those first: measured over 328 commits, with each definition's lines together a cut at 12,000 characters
    took 270 of the calls the reviewer's own reading showed, and 87 in this order."""
    added = {item["path"]: _spanned(tree, item["path"], item["added_at"]) for item in files if item["added_at"]}
    # Today's calls of each definition the map reads as changed, with the map's: codegraph 0.5.0 follows no type a
    # union of two classes declares, `bill: Billing | Card`, which `callers_of` follows to each. Measured over 308
    # commits, the map held all 4,160 calls today's reading found, so this adds only such a call. Never today's
    # touched definitions: read by review, a removed line placed by the line before it read deleting `g` as a change
    # of `f` above it.
    ours = change.call_sites(tree, files)
    changed = _changed(mapped, files)
    definitions = _definitions(mapped.head)
    keyed = functools.cache(lambda path: holds_private_key(tree.sources.get(path, "")))
    shown: list[str] = []
    named: list[str] = []
    for symbol in sorted(changed.values(), key=lambda symbol: (symbol.path, symbol.first)):
        sites = ours.get((symbol.path, symbol.qualname), [])
        first, rest = _uses(mapped.head, tree, symbol, added, sites, keyed, definitions)
        shown += first
        named += rest
    return "\n".join(shown + named)


def _spanned(tree: Tree, path: str, added: frozenset[int]) -> frozenset[int]:
    """The first line of each call in a changed file that runs over a line the change added, with the added lines: a
    call codegraph names by its first line is the diff's to show where any of its lines is. Read by review of today's
    calls: one over several lines whose argument the change edited was shown as one the change left alone."""
    module = tree.parsed.get(path)
    if not isinstance(module, ast.Module):
        return added
    firsts = {
        node.lineno
        for node in ast.walk(module)
        if isinstance(node, ast.Call) and not added.isdisjoint(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    }
    return added | firsts


def _changed(mapped: CodeMap, files: list[Entry]) -> dict[str, codegraph.Symbol]:
    """The innermost function, method or class around each line a changed Python file's change added, at the head, or
    removed, where the base held it, each once and as the head names it; none in a file the change added, which no
    code the change left alone uses. A blank or a comment line is never a class's change: there it lies between two
    methods. Read by review: a removed line placed by the line before it, `class Billing:` above a method's changed
    first line, read as the class's change, and each creation of it was shown; so did a blank line before a method the
    change added; and a function whose string changed in a blank or a `#` line alone showed no caller. Where the base
    copy was not read, a removed line is placed at the head by the line before it, as no base definition holds it."""
    heads, bases = _definitions(mapped.head), _definitions(mapped.base)
    unread = {file.path for file in mapped.base.files if not file.parsed}
    named = {symbol.id: symbol for symbol in mapped.head.symbols if symbol.kind in _DEFINITIONS}
    found: dict[str, codegraph.Symbol] = {}
    for item in files:
        if item["status"] == "A" or not item["path"].endswith(".py"):
            continue
        path, old = item["path"], item.get("old", item["path"])
        diff = item["diff"] or ""
        if old in unread:
            removed = (heads[path], [(line, raw[1:]) for line, raw in hunk_lines(diff) if raw[:1] == "-"])
        else:
            removed = (bases[old], removed_lines(diff))
        for held, lines in ((heads[path], added_lines(diff)), removed):
            for line, text in lines:
                inner = _innermost(held, line)
                if inner is None or (inner.kind == "class" and not holds_code(text)):
                    continue
                if (symbol := named.get(f"{path}::{inner.qualname}")) is not None:
                    found[symbol.id] = symbol
    return found


def _innermost(held: Iterable[codegraph.Symbol], line: int) -> codegraph.Symbol | None:
    """The innermost of `held` around `line`, or None."""
    around = [symbol for symbol in held if symbol.first <= line <= symbol.last]
    return max(around, key=lambda symbol: (symbol.first, -symbol.last)) if around else None


def _definitions(graph: codegraph.Graph) -> defaultdict[str, list[codegraph.Symbol]]:
    """Each function, method and class `graph` holds, by its file."""
    held: defaultdict[str, list[codegraph.Symbol]] = defaultdict(list)
    for symbol in graph.symbols:
        if symbol.kind in _DEFINITIONS:
            held[symbol.path].append(symbol)
    return held


def _uses(
    head: codegraph.Graph,
    tree: Tree,
    symbol: codegraph.Symbol,
    added: Mapping[str, frozenset[int]],
    ours: list[tuple[str, int]],
    keyed: Callable[[str], bool],
    definitions: Mapping[str, list[codegraph.Symbol]],
) -> tuple[list[str], list[str]]:
    """One changed definition's users, `ours` among them, one step further and its tests, as `uses_text` says: the
    uses shown with the lines around them, and apart, the lines that name the rest by file and line. Each use through
    an object codegraph follows is shown: measured over 308 commits, codegraph 0.5.0 found 322 that today's reading
    did not, and each sampled was real."""
    # One use a line: codegraph 0.5.0 keeps two calls apart where their arguments differ, `f(1) + f(x=2)`, and a line
    # that surely runs `symbol` says so where another call on it only may.
    found: dict[tuple[str, int], codegraph.Use] = {}
    for use in head.callers(symbol.id, tests=True):
        if use.line in added.get(use.path, ()):
            continue
        held = found.get(key := (use.path, use.line))
        if held is None or (_may(held, symbol) and not _may(use, symbol)):
            found[key] = use
    for path, line in ours:
        found.setdefault((path, line), _call(definitions.get(path, []), symbol, path, line))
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
            f"- {len(rest)} more {noun} of `{symbol.qualname}`: {listed}" + (f", and {more} more" if more > 0 else "")
        )
    lines += _further(head, symbol, users, added)
    reached = {user.partition("::")[0] for user in head.used_by(symbol.id, tests=True, transitive=True)}
    if tests := sorted(path for path in reached if is_test(path)):
        named = ", ".join(f"`{squash(path)}`" for path in tests[:TESTS_NAMED])
        more = len(tests) - TESTS_NAMED
        lines.append(f"- tests that reach `{symbol.qualname}`: {named}" + (f", and {more} more" if more > 0 else ""))
    return [_shown(tree, symbol, use) for use in shown], lines


def _may(use: codegraph.Use, symbol: codegraph.Symbol) -> bool:
    """Whether `use` may run `symbol` and need not: it reaches a member of one of several classes, or, dispatched, a
    definition `symbol` overrides or a class whose subclass `symbol` makes, which runs only where the object is of
    that class. Read by a simplify pass: `cls()` in a class method read as a sure creation of each subclass."""
    if not use.symbol:  # one of its candidates
        return True
    return use.dispatch and use.symbol not in (symbol.id, symbol.id.rpartition(".")[0])


def _call(held: Iterable[codegraph.Symbol], symbol: codegraph.Symbol, path: str, line: int) -> codegraph.Use:
    """A call `callers_of` found and codegraph did not, as a use of `symbol` by the innermost definition `held` in its
    file around it: one that may run it, as `symbol` is then one of the classes a type hint names."""
    inner = _innermost(held, line)
    user = inner.qualname if inner is not None else ""
    name = symbol.qualname.rpartition(".")[2]
    return codegraph.Use(
        path=path, user=user, line=line, name=name, kind="call", status="local", candidates=(symbol.id,)
    )


def _shown(tree: Tree, symbol: codegraph.Symbol, use: codegraph.Use) -> str:
    """One use with the lines around it, numbered as the head numbers them, as `callers_of` shows a call."""
    owner, _, name = symbol.qualname.rpartition(".")
    may = _may(use, symbol)
    if use.kind == "fixture":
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
    further, by file and line, at most `FURTHER_SHOWN`, the rest counted, each naming `symbol`. Read by review: all
    come after every definition's shown calls, and with two definitions changed, a line named neither."""
    known = {(use.path, use.line) for use in users}
    found: list[tuple[codegraph.Use, str]] = []
    for user in dict.fromkeys(use.user_id for use in users if use.user and not is_test(use.path)):
        for use in head.callers(user):
            if (use.path, use.line) not in known and use.line not in added.get(use.path, ()):
                known.add((use.path, use.line))
                found.append((use, user.partition("::")[2]))
    lines = [
        f"- one step further from `{symbol.qualname}`: `{squash(use.path)}:{use.line}` in "
        f"`{use.user or 'the module'}` calls `{called}()`"
        for use, called in found[:FURTHER_SHOWN]
    ]
    if (more := len(found) - FURTHER_SHOWN) > 0:
        lines.append(f"- {more} more one step further from `{symbol.qualname}`, not shown")
    return lines
