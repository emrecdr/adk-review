"""codegraph's golden resolution cases, held to adk-review's own resolver on every change. The cases are a copy of
`tests/golden/resolution.json` from github.com/emrecdr/codegraph at `GOLDEN_FROM`, refreshed by hand when codegraph
releases: codegraph is a development-time cross-check, never a dependency. A case adk-review reads otherwise is a
finding for both tools, but for the differences both sessions measured and agreed, which the file's own `about` names
and `KNOWN` holds here."""

from __future__ import annotations

import ast
import json
from collections import defaultdict
from pathlib import Path

import pytest

from adk_review.collect import change
from adk_review.core import blast
from adk_review.core.rules import Tree

#: The codegraph commit the copy is of.
GOLDEN_FROM = "92a0bdf (codegraph 0.2.9)"
GOLDEN = json.loads((Path(__file__).parent / "codegraph_golden.json").read_text(encoding="utf-8"))
#: Each case adk-review reads otherwise by agreement, and why: as the golden file's `about` names them.
KNOWN = {
    "a file at a path git never lists answers no import": "adk-review indexes only the paths git lists (amb #762)",
    "a nested class's base in the body around it": "adk-review reads a class's base at module level (amb #791)",
    "a name two imports pass on differently reaches no definition": "adk-review follows no star (amb #744)",
    "a name a module both defines and imports reaches no definition": (
        "adk-review follows the import where the definition is an except handler's fallback, and keeps the module's own"
        " definition where an import of its name follows it (amb #778)"
    ),
}
#: A member adk-review answers otherwise by agreement: the base's method where a method sets the name on `self`, as
#: every such attribute measured wrapped the method (amb #801), where codegraph answers the attribute, as CPython does.
KNOWN_MEMBERS = {("an attribute set in __init__ hides a base's method", "m.py::B", "run"): "m.py::A.run"}


def test_every_known_difference_names_a_case_the_golden_file_holds() -> None:
    """A case codegraph renames or drops leaves its known difference stale: read by review."""
    names = {case["name"] for case in GOLDEN["cases"]}
    assert set(KNOWN) <= names and {name for name, _cls, _member in KNOWN_MEMBERS} <= names


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=[case["name"] for case in GOLDEN["cases"]])
def test_codegraphs_golden_case_agrees_with_the_resolver_but_for_a_known_difference(case: dict) -> None:
    if case["name"] in KNOWN:
        pytest.skip(KNOWN[case["name"]])
    files = case["files"]
    if "importers" in case:
        radius, binding = _importers(files)
        for path, want in case["importers"].items():
            # The golden file reads bindings, and the radius errs wide: an import binds no more, nor the radius less.
            assert binding[path] <= set(want) <= radius[path], (path, want, radius[path], binding[path])
            assert sorted(want) in (sorted(radius[path]), sorted(binding[path])), (path, want)
    if "symbols" in case:
        tree = Tree(files.keys(), files)
        bound = change._bound(tree)
        for path, want in case["symbols"].items():
            got = {
                f"{found[0]}::{found[1].name}"
                for file, name in bound(path).values()
                if name is not None and (found := change._top_level(tree, (file, name), bound))
            }
            # adk-review follows a name to a function or a class alone, and writes an unknown as none.
            assert got == {one for one in want if one and _is_definition(files, one)}, (path, want, got)
    for cls_id, members in case.get("members", {}).items():
        tree = Tree(files.keys(), files)
        bound = change._bound(tree)
        path, name = cls_id.split("::")
        cls = change._top_level(tree, (path, name), bound)
        for member, want in members.items():
            method = change._method(tree, [cls], member, bound) if cls and isinstance(cls[1], ast.ClassDef) else None
            got = f"{method[0]}::{method[2]}.{method[1].name}" if method else None
            if (expected := KNOWN_MEMBERS.get((case["name"], cls_id, member))) is not None:
                assert got == expected, (cls_id, member, got)
            elif got is None:
                assert not any(_is_definition(files, one) for one in want), (cls_id, member, want)
            else:
                assert got in want, (cls_id, member, want, got)


def _importers(files: dict[str, str]) -> tuple[defaultdict[str, set[str]], defaultdict[str, set[str]]]:
    """Each file's importers as adk-review reads them two ways: its blast radius, which errs wide, and the binding of
    each import, `one`, every package's `__init__.py` on the way, as the golden file reads an import."""
    tree = blast.index(files)
    radius: defaultdict[str, set[str]] = defaultdict(set)
    binding: defaultdict[str, set[str]] = defaultdict(set)
    for path, text in files.items():
        if (module := blast.parse(text)) is None:
            continue
        for target in blast._imports(path, module, tree):
            if target != path:
                radius[target].add(path)
        for level, parts in (named for node in blast._statements(module) for named in _reached(node)):
            if parts and (target := tree.one(path, level, parts)) and target != path:
                binding[target].add(path)
    return radius, binding


def _reached(node: ast.stmt) -> list[tuple[int, tuple[str, ...]]]:
    """Each module an import statement reaches, by its dots and its dotted name, every package on the way."""
    if isinstance(node, ast.Import):
        return [
            (0, tuple(alias.name.split("."))[:count])
            for alias in node.names
            for count in range(1, alias.name.count(".") + 2)
        ]
    if isinstance(node, ast.ImportFrom):
        base = tuple(node.module.split(".")) if node.module else ()
        reached = [(node.level, base[:count]) for count in range(1, len(base) + 1)] or [(node.level, ())]
        return reached + [(node.level, (*base, alias.name)) for alias in node.names if alias.name != "*"]
    return []


def _is_definition(files: dict[str, str], one: str) -> bool:
    """Whether `one`, `path::qualname`, names a function or a class its file defines, each owner's body read as the
    resolver runs it: what adk-review follows. Read by review: a walk of the whole tree took a function's local
    definition, and an owner itself, for its member."""
    path, qualname = one.split("::")
    module = blast.parse(files.get(path, ""))
    statements = list(change._run(module.body, handlers=False)) if module else []
    *owners, name = qualname.split(".")
    for owner in owners:
        found = next((node for node in statements if isinstance(node, ast.ClassDef) and node.name == owner), None)
        statements = list(change._class_statements(found)) if found else []
    return any(
        isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and node.name == name
        for node in statements
    )
