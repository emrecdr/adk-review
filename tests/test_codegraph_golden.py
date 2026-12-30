"""codegraph's golden resolution cases, held to adk-review's own resolver on every change. The cases are a copy of
`tests/golden/resolution.json` from github.com/emrecdr/codegraph at `GOLDEN_FROM`, refreshed by hand when codegraph
releases. They hold adk-review's own resolver, which stays beside codegraph's code map and answers where the map is not
built. A case adk-review reads otherwise is a finding for both tools, but for the differences both sessions measured
and agreed, which the file's own `about` names and `KNOWN` holds here."""

from __future__ import annotations

import ast
import json
from collections import defaultdict
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

from adk_review.collect import change
from adk_review.core import blast
from adk_review.core.rules import Tree

#: The codegraph commit the copy is of.
GOLDEN_FROM = "0c839d3 (codegraph 0.5.10)"
GOLDEN = json.loads((Path(__file__).parent / "codegraph_golden.json").read_text(encoding="utf-8"))
#: Each case adk-review reads otherwise by agreement, and why: as the golden file's `about` names them.
KNOWN = {
    "a file at a path git never lists answers no import": "adk-review indexes only the paths git lists (amb #762)",
    "a nested class's base in the body around it": "adk-review reads a class's base at module level (amb #791)",
    "a name two imports pass on differently reaches no definition": "adk-review follows no star (amb #744)",
    "a name a package's star import passes on before its submodule": (
        "adk-review follows no star, so a submodule stands where only a star may pass its name on (amb #744, #825)"
    ),
    "a star run after a definition binds its name two ways": (
        "adk-review follows no star, so the module's own definition stands (amb #744, #825)"
    ),
    "a star chain however deep binds a name again": (
        "adk-review follows no star, so the module's own definition stands (amb #744, #825)"
    ),
    "a name a module both defines and imports reaches no definition": (
        "adk-review follows the import where the definition is an except handler's fallback, as the import runs; a"
        " name an import binds after its definition reaches none, as both read it (amb #778)"
    ),
    # codegraph 0.2.14's import shapes, kept: measured, the cross-check over litellm, ADK, fsspec and adk-review, 3,744
    # files, gives the same counts with codegraph 0.2.13 and 0.2.14, so no real code there holds them (amb #985).
    "a plain module holds no submodule, by any import's form": (
        "adk-review binds `import a.b` beside a plain a.py to a/b.py, where Python raises (amb #985)"
    ),
    "library code's own root holds a dotted name's first part over another root's folder": (
        "adk-review takes another root's folder where the top's module or package comes first and Python raises"
        " (amb #985)"
    ),
    "library code below a folder of no __init__.py reads its imports from any folder above": (
        "adk-review binds src/foo/bar.py, as Python does, and reaches src/company/foo/__init__.py on the way too"
        " (amb #985)"
    ),
    # codegraph 0.4.0's run-path rule: adk-review takes its part that picks one of several copies, and keeps the one
    # file that alone answers a name off the run path, since only a project's configuration, which it never reads,
    # says whether a run reaches it (amb #1150, #1157).
    "a test reaches no dotted module one file alone holds off its run's path": (
        "adk-review keeps the one file that alone answers it, as a project's configuration may put it on the path"
        " (amb #1150)"
    ),
    "no file reads a file that alone answers a name off its run's path": (
        "adk-review keeps the one file that alone answers it, as a project's configuration may put it on the path"
        " (amb #1150)"
    ),
    "a script reaches no lone copy in a folder off its run's path": (
        "adk-review keeps the one file that alone answers it, as a project's configuration may put it on the path"
        " (amb #1150)"
    ),
    "another project's install root is no answer": (
        "adk-review reads no project's configuration, so it keeps the one file that alone answers it (amb #1150)"
    ),
    "pytest's pythonpath reaches a test, never a script": (
        "adk-review reads no project's configuration, pytest's pythonpath among it (amb #1150)"
    ),
    "a sys.path edit built from __file__ reaches its folder for the imports after it": (
        "adk-review follows no sys.path edit (amb #1150)"
    ),
    # codegraph 0.4.1's configuration: pytest's pythonpath for every file a test session imports, and an install root a
    # project's configuration declares, which adk-review's resolver never reads (amb #1170, #1190, #1202).
    "a regular package comes before a namespace portion of its name, in any order on the path": (
        "adk-review reads no project's configuration, pytest's pythonpath among it (amb #1170)"
    ),
    (
        "a regular package or a module on every run's path hides a namespace portion's file, which then answers no"
        " import"
    ): ("adk-review reads no project's configuration, pytest's pythonpath among it (amb #1170)"),
    "a regular package an install puts on every run's path hides a script's own namespace copy": (
        "adk-review reads no project's configuration, so no install root comes before a script's own folder (amb #1202)"
    ),
    "a file no test imports keeps its own runs: pytest's pythonpath is none of its roots": (
        "adk-review reads no project's configuration, pytest's pythonpath among it (amb #1190)"
    ),
    # codegraph 0.5.0's: a class a function makes, and a stub standing for a compiled module.
    (
        "a class made inside a function reads its base where the function reads the name: a parameter is no class"
        " here, the function's own import and a class it made before are theirs, and the module's name is bound once"
        " the module has run"
    ): "adk-review reads no class made inside a function (amb #1280)",
    "a name a stub does not declare is never missing: the compiled module it stands for may define it": (
        "adk-review indexes Python files alone: a stub is no module an import names (amb #1290)"
    ),
}
#: Each member adk-review answers otherwise by agreement, with its answer: the base's method where a method sets the
#: name on `self`, as every such attribute measured wrapped the method (amb #801), where codegraph answers the
#: attribute, as CPython does; the module's own base, or its import's, where a star import runs between it and the
#: class, since adk-review follows no star (amb #744, #830), where codegraph reads the base as unknown; and the module's
#: last binding of a base's name where it binds the name again after the class, as `_bindings` reads a name once a
#: module, where CPython takes the binding the class statement met: measured, 8 such bases in 10,305 files, of which
#: one file, a class defined twice, answers otherwise (amb #879). codegraph 0.2.14's two star cases are of the same
#: kind, the import's base where a star runs between it and the class (amb #985).
KNOWN_MEMBERS = {
    ("an attribute set in __init__ hides a base's method", "m.py::B", "run"): "m.py::A.run",
    ("a star run between a base's definition and its class leaves the base unknown", "m.py::Sub", "run"): (
        "m.py::Base.run"
    ),
    ("a base an import binds and a later star passes on otherwise is unknown", "m.py::Sub", "run"): "y.py::Base.run",
    ("a base the module defines after its class is not bound yet", "m.py::Sub", "run"): "m.py::Base.run",
    ("a base's import made again after the class hides no star run before it", "m.py::Sub", "run"): "y.py::Base.run",
    (
        "a star chain four deep after a base's import: unknown where it passes another, the import's where the same",
        "m.py::Sub",
        "run",
    ): "y.py::Base.run",
}


def test_every_known_difference_names_a_case_the_golden_file_holds() -> None:
    """A case codegraph renames or drops leaves its known difference stale: read by review."""
    names = {case["name"] for case in GOLDEN["cases"]}
    assert set(KNOWN) <= names and {name for name, _cls, _member in KNOWN_MEMBERS} <= names


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=[case["name"] for case in GOLDEN["cases"]])
def test_codegraphs_golden_case_agrees_with_the_resolver_but_for_a_known_difference(case: dict) -> None:
    if case["name"] in KNOWN:
        pytest.skip(KNOWN[case["name"]])
    files = case["files"]
    tree = Tree(files.keys(), files)
    bound = change._bound(tree)
    if "importers" in case:
        radius, binding = _importers(tree)
        for path, want in case["importers"].items():
            # The golden file reads bindings, and the radius errs wide: an import binds no more, nor the radius less.
            assert binding[path] <= set(want) <= radius[path], (path, want, radius[path], binding[path])
            assert sorted(want) in (sorted(radius[path]), sorted(binding[path])), (path, want)
    for path, want in case.get("symbols", {}).items():
        got = {
            f"{found[0]}::{found[1].name}"
            for file, name in bound(path).values()
            if name is not None and (found := change._top_level(tree, (file, name), bound))
        }
        # adk-review follows a name to a function or a class alone, and writes an unknown as none.
        assert got == {one for one in want if one and _is_definition(tree, one)}, (path, want, got)
    for cls_id, members in case.get("members", {}).items():
        _members_agree(case["name"], tree, bound, cls_id, members)


def _members_agree(
    name: str, tree: Tree, bound: Callable[[str], Mapping], cls_id: str, members: dict[str, list[str]]
) -> None:
    """Each member of the class `cls_id` names, as `_method` finds it, held to the golden file's answer."""
    path, cls_name = cls_id.split("::")
    cls = change._top_level(tree, (path, cls_name), bound)
    for member, want in members.items():
        method = change._method(tree, [cls], member, bound) if cls and isinstance(cls[1], ast.ClassDef) else None
        got = f"{method[0]}::{method[2]}.{method[1].name}" if method else None
        if (expected := KNOWN_MEMBERS.get((name, cls_id, member))) is not None:
            assert got == expected, (cls_id, member, got)
        elif got is None:
            assert not any(_is_definition(tree, one) for one in want), (cls_id, member, want)
        else:
            assert got in want, (cls_id, member, want, got)


def _importers(tree: Tree) -> tuple[defaultdict[str, set[str]], defaultdict[str, set[str]]]:
    """Each file's importers as adk-review reads them two ways: its blast radius, which errs wide, and the file each
    import binds, as `Tree.imports` reads it, every package's `__init__.py` on the way, as the golden file reads an
    import."""
    index = tree._index
    radius: defaultdict[str, set[str]] = defaultdict(set)
    binding: defaultdict[str, set[str]] = defaultdict(set)
    for path, module in tree.modules():
        for target in blast._imports(path, module, index):
            radius[target].add(path)
        bound = {file for file, _name in tree.imports(path).values()}
        on_the_way = {
            package
            for node in blast._statements(module)
            for level, whole in _named(node)
            for package in _packages(index, path, level, whole)
        }
        for target in (bound | on_the_way) - {path}:
            binding[target].add(path)
    return radius, binding


def _named(node: ast.AST) -> list[tuple[int, tuple[str, ...]]]:
    """Each whole dotted name an import statement runs, by its dots: the names it binds are `Tree.imports`'."""
    if isinstance(node, ast.Import):
        return [(0, tuple(alias.name.split("."))) for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.module:
        return [(node.level, tuple(node.module.split(".")))]
    return []


def _packages(index: Any, path: str, level: int, whole: tuple[str, ...]) -> set[str]:
    """Each file an import of `whole` runs on the way, `import a.b`'s `a.b` among them, each part of the name read
    alone. Where the whole name binds a file, a part counts only as the package in a folder holding it, as Python
    runs it: read by codegraph's golden cases, `python services/b/main.py` binds `app.repo` to its own folder's
    namespace copy, and runs no regular `app` package at the root, which `app` alone names."""
    reached = {count: index.one(path, level, whole[:count]) for count in range(1, len(whole) + 1)}
    if (bound := reached[len(whole)]) is None:
        return {file for file in reached.values() if file is not None}
    module = PurePosixPath(bound)
    folders = [top := module.parent if module.name == "__init__.py" else module.with_suffix(""), *top.parents]
    return {
        file
        for count, file in reached.items()
        if file is not None and (count == len(whole) or file == str(folders[len(whole) - count] / "__init__.py"))
    }


def _is_definition(tree: Tree, one: str) -> bool:
    """Whether `one`, `path::qualname`, names a function or a class its file defines, each owner's body read as the
    resolver runs it: what adk-review follows. Read by review: a walk of the whole tree took a function's local
    definition, and an owner itself, for its member."""
    path, qualname = one.split("::")
    owner: ast.Module | ast.ClassDef | None = tree.parsed.get(path)
    *owners, name = qualname.split(".")
    for wanted in owners:
        if owner is None:
            return False
        owner = next(
            (node for node in change._body(owner) if isinstance(node, ast.ClassDef) and node.name == wanted), None
        )
    return owner is not None and any(
        isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and node.name == name
        for node in change._body(owner)
    )
