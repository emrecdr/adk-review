"""The code map: codegraph's graph of the change's base and of its head, built once a review from what the review
read already, the head's texts and parses and the base's texts of the files the change touched, with the project's
configuration as the merge base held it. The one module that imports codegraph. What reads it: the `broken-uses` rule,
through the tool adapter `broken`, and the calls the guidelines and the verifier are shown, `uses_text`.

The configuration is the merge base's for both graphs, read as text and never run: a branch cannot change how its own
imports resolve for its review. codegraph reads in it what pytest and the project's layout put on a file's path.
"""

from __future__ import annotations

import ast
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import codegraph
from codegraph.config import NAMES

from ..core.evidence import Entry, Evidence
from ..core.rules import Diagnostic, Tree
from ..core.text import lines_of
from .git import GitError, base_files

#: The statuses under which a file's base text differs from its head's: what the base graph reads anew.
_ALTERED = ("M", "T", "R", "D")
#: Said of each Python file the head's read left out, which codegraph lists as unparsed, never as missing.
_UNREAD_HEAD = "was not read whole at the head"
_UNREAD_BASE = "was not read whole at the base"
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
    config = base_files(resolved, {path for path in tree.paths if PurePosixPath(path).name in NAMES})
    head_texts = {path: text for path, text in tree.sources.items() if path.endswith(".py")}
    facts = {
        path: codegraph.facts_of(path, text, module)
        for path, text in head_texts.items()
        if isinstance(module := tree.parsed.get(path), ast.Module)
    }
    head = codegraph.build(
        head_texts,
        commit="head",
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
        if f["status"] in ("A", "C", "R"):
            base_texts.pop(path, None)
        if f["status"] in _ALTERED:
            base_texts.pop(path, None)
            if old in held:
                base_texts[old] = held[old]
            elif old.endswith(".py"):
                unread[old] = _UNREAD_BASE
    kept = {path: one for path, one in facts.items() if path in base_texts and base_texts[path] == head_texts[path]}
    base = codegraph.build(base_texts, commit="base", extracted=kept, unread=unread, config=config)
    moved = {f["old"]: f["path"] for f in files if f["status"] == "R" and "old" in f}
    return CodeMap(base=base, head=head, moved=moved)


def code_map(evidence: Evidence) -> CodeMap | str | None:
    """The review's code map, built at its first use and kept on the evidence until `_release` lets it go: the rule
    and the guidelines' calls read one map."""
    if "codemap" not in evidence:
        resolved, whole = evidence.get("preflight") or {}, bool(evidence.get("whole"))
        evidence["codemap"] = built(resolved, evidence.get("tree"), evidence["files"], whole=whole)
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
    """The `codegraph-diff` tool: each use and each import at the head that reached, at the base, a definition or a
    module the head no longer holds, by its path at the head, or why the map could not be built. A use codegraph reads
    as ambiguous, or as possibly broken by a name it cannot resolve, is not named: measured, those were mostly noise."""
    mapped = code_map(evidence)
    if not isinstance(mapped, CodeMap):
        return mapped or {}
    tree = evidence["tree"]
    sources = tree.sources if tree is not None else {}
    delta = codegraph.diff(mapped.base, mapped.head, mapped.moved)
    found: dict[str, list[Diagnostic]] = {}
    said = [
        *(
            (one.head.path, one.head.line, "broken-use", f"This line {_VERBS.get(one.head.kind, 'uses')}", one.lost)
            for one in delta.broken_uses
        ),
        *(
            (one.head.path, one.head.line, "broken-import", "This import names", one.lost)
            for one in delta.broken_imports
        ),
    ]
    for path, line, code, opening, lost in sorted(said):
        lines = lines_of(sources.get(path, ""))
        source = lines[line - 1] if 0 < line <= len(lines) else ""
        message = f"{opening} {_gone(lost, mapped.moved)}"
        found.setdefault(path, []).append(Diagnostic(line=line, source=source, code=code, message=message, known=False))
    return found


def _gone(lost: str, moved: Mapping[str, str]) -> str:
    """What a broken use reached, and where it went: a definition by its name and file, or a module by its file."""
    path, by_name, qualname = lost.partition("::")
    named = f"`{qualname}` of `{path}`" if by_name else f"the module `{path}`"
    return (
        f"{named}, which the change moved to `{moved[path]}`."
        if path in moved
        else f"{named}, which the change removed."
    )
