"""Hold adk-review's resolver to codegraph's over real code: `uv run python scripts/codegraph_crosscheck.py
CODEGRAPH TARGET... [--show N]`.

codegraph (github.com/emrecdr/codegraph) resolves Python's names as adk-review does, written apart from it, so where
the two answer differently one of them is wrong. CODEGRAPH is a checkout of it, read from its `src` folder at run
time, before the copy the lock installs, so a release is checked before the lock pins it. Each TARGET is a
repository, read at its head as git lists it, or a folder of installed code, such as a package in site-packages.

Two things are compared. Definitions: each import that binds a name in a project file, followed to the function or
class it reaches, as `callees_of` follows a call. Members: each name a top-level class or one of its bases defines,
looked up as `_method` looks it up for the callers and callees shown. Each count says how many agree and how many
differ, and the first differences of each kind are printed. The differences both sides have measured and agreed are
named in `tests/test_codegraph_golden.py` (`KNOWN`, `KNOWN_MEMBERS`) and in codegraph's golden file: a stub only a
type checker reads, a name a file binds two ways, and the one pick in a diamond. Run it after each codegraph release,
and after a change to `collect/change.py` or `core/blast.py`. It reads code and writes nothing.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from adk_review.collect import change  # noqa: E402  (the checkout's own package, before any installed copy)
from adk_review.core.rules import Tree  # noqa: E402

#: Folders read as no project code: a virtual environment, built copies, codegraph's own cache.
SKIP = ("/.venv/", "/venv/", "/node_modules/", "/site-packages/", "/build/", "/dist/", "/.codegraph/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare adk-review's definitions and members with codegraph's, over real code."
    )
    parser.add_argument("codegraph", type=Path, help="a checkout of codegraph")
    parser.add_argument("targets", nargs="+", type=Path, help="a repository, or a folder of installed code")
    parser.add_argument("--show", type=int, default=8, help="differences printed of each kind (default 8)")
    args = parser.parse_args(argv)
    if not (args.codegraph / "src" / "codegraph").is_dir():
        parser.error(f"{args.codegraph} holds no src/codegraph folder. Give the path of a codegraph checkout")
    sys.path.insert(0, str(args.codegraph / "src"))
    codegraph = importlib.import_module("codegraph")
    tests = importlib.import_module("codegraph.build").looks_like_test
    for target in args.targets:
        texts = _sources(target)
        graph = codegraph.build(texts, commit="cross-check", tests=tests)
        tree = Tree(texts.keys(), texts)
        bound = change._bound(tree)
        definitions, differ = _definitions(graph, tree, bound)
        members, other = _members(graph, tree, bound)
        print(f"== {target.name}: {len(texts):,} files | definitions {dict(definitions)} | members {dict(members)}")
        for row in differ[: args.show]:
            print("   definition", *row)
        for row in other[: args.show]:
            print("   member", *row)
    return 0


def _sources(target: Path) -> dict[str, str]:
    """Each Python file of `target` by its path: a repository's as git lists them at the head, else every file under
    the folder, named from the folder above it, as an import of the package names it."""
    if (target / ".git").exists():
        listed = subprocess.run(
            ["git", "-C", str(target), "ls-files", "-z", "--", "*.py"],
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout.split("\0")
        paths = {path: target / path for path in listed if path and not any(skip in f"/{path}" for skip in SKIP)}
    else:
        paths = {
            Path(folder, name).relative_to(target.parent).as_posix(): Path(folder, name)
            for folder, _folders, names in os.walk(target)
            for name in names
            if name.endswith(".py")
        }
    texts = {}
    for path, full in paths.items():
        try:
            texts[path] = full.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            continue
    return texts


def _definitions(graph: Any, tree: Tree, bound: Any) -> tuple[Counter[str], list[tuple]]:
    """Each import that binds a name to a top-level function or class, as both read it: agreed, or which side alone
    found one, or the two found different ones."""
    kinds = {symbol.id: symbol.kind for symbol in graph.symbols}
    counts: Counter[str] = Counter()
    differ: list[tuple] = []
    for imported in graph.imports:
        if imported.status != "local" or not imported.bound or "." in imported.bound:
            continue
        theirs = imported.symbol or ""
        if kinds.get(theirs) not in ("function", "class") or "." in theirs.partition("::")[2]:
            theirs = ""
        ours = ""
        if (target := bound(imported.path).get(imported.bound)) and target[1] is not None:
            found = change._top_level(tree, target, bound)
            ours = f"{found[0]}::{found[1].name}" if found else ""
        if theirs or ours:
            alone = "only codegraph" if theirs else "only adk-review"
            kind = "agree" if theirs == ours else "differ" if theirs and ours else alone
            counts[kind] += 1
            if kind != "agree":
                differ.append((kind, f"{imported.path}:{imported.line}", imported.bound, theirs, ours))
    return counts, differ


def _members(graph: Any, tree: Tree, bound: Any) -> tuple[Counter[str], list[tuple]]:
    """Each name a top-level class or a base of it defines, looked up by both: agreed, a known difference, or not."""
    kinds = {symbol.id: symbol.kind for symbol in graph.symbols}
    owned: dict[str, set[str]] = {}
    for symbol in graph.symbols:
        if "." in symbol.qualname:
            owner, _, name = symbol.qualname.rpartition(".")
            owned.setdefault(f"{symbol.path}::{owner}", set()).add(name)
    counts: Counter[str] = Counter()
    differ: list[tuple] = []
    for cls in (symbol for symbol in graph.symbols if symbol.kind == "class" and "." not in symbol.qualname):
        node = change._tops_of(tree, cls.path).get(cls.qualname)
        if not isinstance(node, ast.ClassDef):
            continue
        for name in sorted(_names_up(graph, cls.id, owned)):
            theirs = list(graph.lookup(cls.id, name))
            found = change._method(tree, [(cls.path, node)], name, bound)
            ours = f"{found[0]}::{found[2]}.{found[1].name}" if found else ""
            kind = _member_kind(theirs, ours, kinds)
            counts[kind] += 1
            if kind == "differ":
                differ.append((cls.id, name, theirs, ours))
    return counts, differ


def _names_up(graph: Any, start: str, owned: dict[str, set[str]]) -> set[str]:
    """Each name the class `start` or any project base of it defines, each class read once."""
    names: set[str] = set()
    seen: set[str] = set()
    waiting = [start]
    while waiting:
        if (here := waiting.pop()) in seen:
            continue
        seen.add(here)
        names |= owned.get(here, set())
        waiting += [base for base in graph.parents(here) if "::" in base]
    return names


def _member_kind(theirs: list[str], ours: str, kinds: dict[str, str]) -> str:
    """How the two lookups of one member compare, the differences both sides agreed named as known."""
    if ours and ours in theirs:
        return "agree" if len(theirs) == 1 else "diamond (known)"
    if not ours and not any(kinds.get(found) == "method" for found in theirs):
        return "agree (no method)"
    if ours and theirs and all(kinds.get(found) == "variable" for found in theirs):
        return "attribute over a method (known)"
    return "differ"


if __name__ == "__main__":
    sys.exit(main())
