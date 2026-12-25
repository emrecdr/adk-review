"""Blast radius: what at the head commit depends on each changed file, read from the syntax tree.

Review depth should follow blast radius. A change to a module half the tree
imports reaches all of it; a change nothing imports reaches nothing. So the
guidelines are told, per file, what depends on it, and the report opens with the
same list, widest first, for the person deciding where to read closely. The
verdict never reads it: severity decides, as before.

Counted by code, from Python's own parser. `ast.parse` reads a module; it
never runs one, and running the reviewed code is the one thing this reviewer
never does. An import is resolved the way the tree spells it:

- a relative import (`from .charge import Charge`) by the importing file's own
  folder, exactly;
- an absolute one (`from payments.charge import charge`) by the last parts of
  a file's path, so a `src/` layout resolves without knowing the path Python
  would search, and only where the folder above those parts is a root:
  Python imports a short name from a root, and neither a folder holding
  `__init__.py` nor any folder inside one is a root, so `from types import`
  lands on no `rules/types.py`, and `import openai` on no `llms/openai.py`
  in a package's folder that lacks an `__init__.py` of its own. The one
  exception is the importing file's own folder, a script's or pytest's root
  for its own files, when that is no package. A name the standard library
  holds (`typing`, `email.utils`) lands only on a file at the top: through a
  root or that folder, it was nearly always the standard library's import,
  so a script's rare shadow of one goes uncounted. Any other name two files
  could answer counts for both: the radius errs wide there, never narrow,
  but where exactly one of them stands in a folder above the importing file,
  the copy Python runs (`_Tree.on_run_path`), as two services that each
  hold a package `app` do; and where that copy is a regular package, a
  submodule only another copy holds is none (`_Tree.pinned`), as Python
  looks for it in that package alone.
  A dotted name of two parts or more that no root answers, imported by a
  file whose own folder is no package or by a test, is read from the
  nearest folder above that file holding its whole path, else from the
  one file that alone answers it (`_Tree.above`): a script or a test whose
  setup puts such a folder on the path, found by cross-checking against
  codegraph; it added no edge in LiteLLM, google-adk, pydantic or httpx;
- and either way an import depends on the module it names and on every
  package on the way to it, because Python runs each package's `__init__.py`
  first: `from pkg.x import y` reaches `pkg/__init__.py` as well as `pkg/x.py`,
  and `from pkg import name` reaches `pkg/name.py` when there is one.

Checked against an exact resolver built on `importlib`, over a 164-file tool
with one import root: no import missed, and every edge the exact one lacked
was real, a test importing `conftest.py` from pytest's own root. Hostile
input is refused, never run: a megabyte of nested brackets, a null byte and
200 levels of indentation each came back unparsed within a millisecond.

What depends on a file counts whether it imports the file itself or imports
something that does; the files named are those that import it themselves,
the call sites a change meets, and they decide what is widest. Measured over
30 installed packages: in 23, most files reach over half the tree through
other files, one of two counts shared by nearly all, so a count of all
alone told the files apart by name; the median file has 1 to 4 importers of
its own. Tests are counted apart from modules: a test that
imports a file is coverage, not exposure. What was not read is never read as
nothing: a file that is not Python is not measured, and when the parser
refused a file, the collector skipped one or the tree could not be listed at
all, a count of zero says the tree was not read whole rather than calling the
file a leaf.
"""

from __future__ import annotations

import ast
import functools
import re
import sys
import warnings
import weakref
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from .evidence import Entry
from .text import IPYTHON_OPENERS, notebook, set_aside, without_bom

#: A file that depends on a changed one is named; past this many, the rest are counted.
NAMES_SHOWN = 5
#: How many modules deep a name is followed where a module only imports it to pass it on, as a package's
#: `__init__.py` does with `from .repo import get_user`, so `from pkg import get_user` reaches the function.
PASSED_ON = 4
#: A dotted name is read to its first parts, and a path looked up by its last, this many: measured by review, 100
#: files 1,000 folders deep took 20 s and 432 MB to index, every tail of every path a key.
_PARTS_READ = 32
#: The steps the radii take in all, one for each component of import cycles a walk from a changed file reaches, its
#: own included: past them a radius is not counted, and says so. Measured by review, a walk from each changed file
#: read a cycle of 4,000 modules again from each, 9.3 s, and litellm's whole project, 2,685 files, 5.0 s.
RADIUS_STEPS = 2_000_000
#: Measured on a namespace package, a folder with no `__init__.py`: its `typing.py` was read as imported by 81 files,
#: where 7 import it. `import typing` is the standard library's, wherever a root is inferred.
_STDLIB = frozenset(sys.stdlib_module_names)


@dataclass(frozen=True)
class Radius:
    """What depends on one changed file at the head: how many modules and tests, directly or through others, and those
    that import it themselves, by name. Counted, never listed: a cycle of thousands of modules listed every one of
    them for each, measured by review at 2.15 GB, where only the counts and the names of its importers are read."""

    path: str
    modules: int = 0
    tests: int = 0
    deleted: bool = False
    #: Of those, the ones that import the file themselves, modules first: the call sites a change meets.
    direct: tuple[str, ...] = ()
    #: False where the radii's steps ran out before it: its importers are named, and what imports them not counted.
    counted: bool = True

    @property
    def measured(self) -> bool:
        """Python is parsed; any other file is named, and not measured."""
        return self.path.endswith(".py")

    @property
    def reach(self) -> int:
        return self.modules + self.tests


@dataclass(frozen=True)
class Blast:
    """Every changed file's radius, widest first — the most modules importing it, then the most reached — and what of
    the tree was not read."""

    radii: tuple[Radius, ...]
    unparsed: tuple[str, ...]  # files the parser refused: what they import is not counted
    skipped: int  # files the collector did not read: over a size cap, past a timeout, or not in a partial clone
    listed: bool = True  # False when the head's tree could not be listed at all, so nothing was read
    #: False when no check that ran reads the head whole — no tree rule, no guideline — so it was not read: measured,
    #: reading and parsing it took 88% of evidence collection on a 625-file tree. Never a floor and never a leaf.
    asked: bool = True

    @property
    def floor(self) -> bool:
        """The tree was not read whole: every count is a floor, and a zero is never a leaf. One fact per run."""
        return bool(self.unparsed or self.skipped or not self.listed)


def _module(path: str) -> tuple[str, ...]:
    """A file's dotted parts: `src/payments/charge.py` is `(src, payments, charge)`; a package is its folder."""
    parts = PurePosixPath(path).with_suffix("").parts
    return parts[:-1] if parts and parts[-1] == "__init__" else parts


@functools.lru_cache(maxsize=4096)
def is_test(path: str) -> bool:
    """A test by the conventions pytest and unittest share: under `tests/` or `test/`, or named `test_*`, `*_test`,
    `conftest`. Cached: four line rules ask it for every added line, and measured over 180,000 lines, the answer for a
    path already seen was 345 ms of each rule's 360."""
    p = PurePosixPath(path)
    in_a_tests_folder = bool({"tests", "test"} & set(p.parts[:-1]))
    return in_a_tests_folder or p.name.startswith("test_") or p.stem.endswith("_test") or p.name == "conftest.py"


#: The name the parser reads each reviewed file under. Python warns about a file's text, an invalid escape among it,
#: under that name, and the filter below silences those warnings alone, from any thread: reproduced, one `"\\d"` in a
#: reviewed file printed Python's own `<unknown>:5: SyntaxWarning` three times on the review's stderr, naming no file,
#: where ruff's W605, which `lint` selects, names it as a finding. `warnings.catch_warnings` would race: files are
#: parsed on several threads.
PARSED_AS = "<reviewed>"
#: Put first at every parse, never once: reproduced, a caller turning warnings into errors inside
#: `warnings.catch_warnings()` put its filter before one installed at import, and a file holding an invalid escape read
#: as one the parser refuses. Putting it first replaces the one already there, under the lock 3.14 holds for filters.
_QUIET = re.escape(PARSED_AS)


def parse(source: str) -> ast.Module | None:
    """The module's syntax tree, or None for one the parser refuses: a syntax error, a null byte, nesting too deep. In a
    notebook, each line Python refuses that opens as IPython's is set aside first, as lint sets it aside: reproduced by
    review, one `%pip` line left a notebook unparsed, and the tree rules skipped it in silence, a call the change
    broke in it unnamed. A `%` that continues an expression parses, so it is never set aside. A byte-order mark goes
    first, as Python's import takes it off: a file as it was before the change, rebuilt from its diff, holds one."""
    source = without_bom(source)
    aside: set[int] = set()
    rows: list[str] = []  # read once, at the first refusal, and only in a notebook: most modules parse at once
    while True:
        try:
            warnings.filterwarnings("ignore", category=SyntaxWarning, module=_QUIET)
            return ast.parse(set_aside(source, aside) if aside else source, filename=PARSED_AS)
        except SyntaxError as exc:
            if not rows:
                if not notebook(source):
                    return None
                rows = source.split("\n")
            line = exc.lineno or 0
            if line in aside or not 0 < line <= len(rows) or not rows[line - 1].lstrip().startswith(IPYTHON_OPENERS):
                return None
            aside.add(line)
        except ValueError, RecursionError, MemoryError:
            return None


def parse_or_stop(source: str) -> ast.Module | int:
    """`source`'s syntax tree, or the line the parser stopped at, 0 where it names none: for a text that is no module,
    a model's suggested change, whose code ends where Python stops reading it."""
    try:
        warnings.filterwarnings("ignore", category=SyntaxWarning, module=_QUIET)
        return ast.parse(source, filename=PARSED_AS)
    except SyntaxError as exc:
        return exc.lineno or 0
    except ValueError, RecursionError, MemoryError:
        return 0


def parsed(sources: Mapping[str, str]) -> dict[str, ast.Module | None]:
    """Every source as Python reads it, by path, None for one the parser refuses: parsed once, at the head's read,
    for the blast radius and the tree rules alike."""
    return {path: parse(source) for path, source in sources.items()}


def _never(_path: str) -> bool:
    """No package's `__init__.py` extends its `__path__`: an index's own default."""
    return False


def _is_package(path: str) -> bool:
    """Whether `path` is a package's `__init__.py`."""
    return path.rpartition("/")[2] == "__init__.py"


@functools.lru_cache(maxsize=4096)
def _folders(importer: str) -> frozenset[tuple[str, ...]]:
    """Each folder above `importer` by its parts, the tree's top `()` among them: where a run of it may start a name.
    Cached, as `is_test` is: every import of a file asks it."""
    folder = PurePosixPath(importer).parent.parts
    return frozenset(folder[:end] for end in range(len(folder) + 1))


class _Tree:
    """The files an import may name, indexed both ways an import names one."""

    def __init__(self, paths: Iterable[str], extends: Callable[[str], bool] = _never) -> None:
        held = set(paths)
        # Whether a package's `__init__.py`, by its path, may extend its `__path__`: read once a file. Measured by
        # review, read again for each import through it, litellm's bindings took 95 s where they had taken 0.5 s.
        self.extends = functools.cache(extends)
        self.exact: dict[tuple[str, ...], str] = {}
        self.module_of: dict[str, tuple[str, ...]] = {}  # each indexed file's dotted parts, `exact` read back
        self.by_tail: dict[tuple[str, ...], set[str]] = defaultdict(set)
        self.tails: dict[tuple[str, ...], set[str]] = defaultdict(set)
        self.packages = {PurePosixPath(p).parent for p in held if PurePosixPath(p).name == "__init__.py"}
        trie: dict = {}  # the packages' folders, a part a level, `None` marking one that is a package
        for folder in self.packages:
            node = trie
            for part in folder.parts:
                node = node.setdefault(part, {})
            node[None] = True
        # A module beside a package of its name, `pkg/repo.py` beside `pkg/repo/__init__.py`, is no import's target:
        # Python imports the package. Found by codegraph's golden cases: which of the two an import named turned on the
        # order of a set.
        shadowed = {path for path in held if path.endswith(".py") and f"{path[:-3]}/__init__.py" in held}
        for path in held - shadowed:
            parts = _module(path)
            if parts:
                self.exact[parts] = path
                self.module_of[path] = parts
                # Each root above the first package, where a short name is looked up, and a tail no longer than an
                # import is read: the first package found in one walk down the path's folders.
                first, node = len(parts), trie
                for start in range(len(parts)):
                    if None in node:
                        first = start
                        break
                    node = node.get(parts[start], {})
                for start in range(max(0, len(parts) - _PARTS_READ), first):
                    self.by_tail[parts[start:]].add(path)
                for start in range(max(0, len(parts) - _PARTS_READ), len(parts) - 1):  # each dotted tail, two parts up
                    self.tails[parts[start:]].add(path)

    def absolute(self, importer: str, dotted: str | None, names: list[str]) -> set[str]:
        """What `import a.b` or `from a.b import c` names, by the last parts of a path, and from the importing file's
        own folder when that is no package: a script's folder, or pytest's root for its own files. Of several copies,
        the one in a folder above the importer, where exactly one is (`on_run_path`)."""
        base = tuple(dotted.split(".")) if dotted else ()
        if base and base[0] in _STDLIB:  # the standard library's, unless a file at the top stands in for it
            return _resolve(self.exactly, base, names)
        folder = PurePosixPath(importer).parent
        own = None if folder in self.packages else folder.parts

        def lookup(key: tuple[str, ...]) -> set[str]:
            found = self.by_tail.get(key, set())
            return self.on_run_path(importer, key, found if own is None else found | self.exactly((*own, *key)))

        found = _resolve(lookup, base, names)
        if base and not lookup(base):
            # The package's own name, else the first submodule it is asked for: read by cross-checking against
            # codegraph, `from standards_audit import ledger` is a name of two parts though the package's is one.
            reached = [(*base, name) for name in names if name and name != "*"]
            above = next((at for parts in (base, *reached) if (at := self.above(importer, parts)) is not None), None)
            if above is not None:
                found |= _resolve(lambda key: self.exactly((*above, *key)), base, names)
        return found

    def above(self, importer: str, parts: tuple[str, ...]) -> tuple[str, ...] | None:
        """The folder a dotted name of two parts or more is read from, where no root answers it, for a file Python may
        run with a folder above it on its path, one whose own folder is no package, or a test: the nearest folder above
        the file that holds the name's whole path, else the one folder whose files alone answer it. Found by
        cross-checking against codegraph over six repositories: a script importing `src.hardware.csi` from a folder
        above it, which the script or a test's setup puts on the path, was read as importing nothing (ruview 326
        edges, adk 284), and a test importing what a project's own configuration puts on the path (adk 437), which
        the reviewer never reads. A single name is never looked for above: inside a package it is nearly always an
        installed package's, as measured on LiteLLM. Nor is the one folder alone asked for a file with a package
        above its folder, a test aside: read by an outside audit, and agreed with codegraph as a golden case, such a
        module importing the installed `openai.types` was read as importing a test's fixture. Measured on six
        repositories and four libraries: no edge lost. Nor is a folder read where a run reaches the name's top package
        (`pinned`): Python's answer is that package's, or none."""
        folder = PurePosixPath(importer).parent
        if len(parts) < 2 or (folder in self.packages and not is_test(importer)):
            return None
        if self.pinned(importer, parts) is not None:  # `()`, a package at the tree's top, is a root too
            return None
        for parent in (folder, *folder.parents):
            if self.exactly((*parent.parts, *parts)):
                return parent.parts
        if not is_test(importer) and any(parent in self.packages for parent in folder.parents):
            return None  # library code inside a package: an absolute name starts at a root
        alone = self.tails.get(parts, set())
        return self.root(next(iter(alone)), parts) if len(alone) == 1 else None

    def relative(self, importer: str, level: int, dotted: str | None, names: list[str]) -> set[str]:
        """What `from .x import y` names, by the importing file's own folder: exact, never by a path's tail."""
        folder = PurePosixPath(importer).parent.parts
        if level - 1 > len(folder):
            return set()
        base = folder[: len(folder) - (level - 1)] + (tuple(dotted.split(".")) if dotted else ())
        return _resolve(self.exactly, base, names)

    def on_run_path(self, importer: str, key: tuple[str, ...], found: set[str]) -> set[str]:
        """Of several files that answer `key`, the one a run of `importer` reaches, where exactly one stands in a
        folder above it: Python puts the folder of a file it runs, or a test, or the root above its package, on the
        path, never a folder beside them. Measured on probes, as the owner asked that a review find every file a change
        may break: two services each holding a package named `app` read `app` as two files', so a call a change broke
        in either service was named by no rule. It is codegraph's run-path rule, checked against CPython. With none
        above, or two, every file stays: which runs turns on how the file is run. Nor is a copy picked where a package
        on the way may extend its `__path__`, so another copy answers through it, nor one whose root holds a plain
        module of a name on the way, `a.py` beside `a/`, which Python imports instead. Where the top of `key` is a
        regular package a run reaches (`pinned`), only a file of that package answers."""
        if (pinned := self.pinned(importer, key)) is not None:
            return self.exactly((*pinned, *key))
        if len(found) < 2:
            return found
        above = _folders(importer)
        picked: set[str] = set()
        for path in found:
            root = self.root(path, key)
            way = self.way(root, key)
            # Any copy's, the importer's folder above it or not: checked against CPython, a copy first on the path that
            # extends its `__path__` over the importer's folder runs the importer as its own package's module.
            if self.extended(way):
                return found
            plain = any(file.endswith(".py") and not _is_package(file) for file in way[:-1])
            if root in above and not plain:
                picked.add(path)
        return picked if len(picked) == 1 else found

    def root(self, path: str, key: tuple[str, ...]) -> tuple[str, ...]:
        """The folder the indexed file `path` answers `key` from: its dotted parts, those of `key` taken off the end."""
        whole = self.module_of[path]
        return whole[: len(whole) - len(key)]

    def way(self, root: tuple[str, ...], key: tuple[str, ...]) -> list[str]:
        """The file each leading part of `key` names from `root`, the packages on the way and then `key`'s own: an
        empty string where the tree holds none."""
        return [self.exact.get((*root, *key[:end]), "") for end in range(1, len(key) + 1)]

    def extended(self, way: list[str]) -> bool:
        """Whether a package on `way` may extend its `__path__`, so another copy's modules answer through it."""
        return any(_is_package(file) and self.extends(file) for file in way)

    def pinned(self, importer: str, key: tuple[str, ...]) -> tuple[str, ...] | None:
        """The root of the regular package the top of a dotted `key` names, where a run of `importer` reaches it: the
        one copy in a folder above it, where neither it nor a package of it on the way may extend its `__path__`.
        Python looks for a submodule in that package alone, so another copy's file is no answer. Measured on probes:
        two services each holding a package named `app`, one moved `app/repo.py`, and its `from app.repo import` was
        read as the other service's lone `repo.py`, so the import Python fails was named by no rule. codegraph's golden
        case reads it so. None where the importer's own folder, a script's or a test's, answers `key`: read by review,
        Python puts that folder first, and a regular package above it overrode its own copy."""
        if len(key) < 2:
            return None
        folder = PurePosixPath(importer).parent
        if folder not in self.packages and self.exactly((*folder.parts, *key)):
            return None
        above = _folders(importer)
        held = [path for path in self.by_tail.get(key[:1], set()) if self.root(path, key[:1]) in above]
        if len(held) != 1 or not _is_package(held[0]):
            return None
        root = self.root(held[0], key[:1])
        return None if self.extended(self.way(root, key[:-1])) else root  # the way's first file is `held[0]`

    def exactly(self, key: tuple[str, ...]) -> set[str]:
        """The one file `key` names from the tree's top, or none."""
        return {self.exact[key]} if key in self.exact else set()

    def one(self, importer: str, level: int, parts: tuple[str, ...]) -> str | None:
        """The one file a module's dotted name names from `importer`, `level` dots before it, or None where none or
        several do: what a call through an import is held to, where the radius errs wide. The importing file's own
        folder is searched only where Python searches it, a script's outside any package and a test's, as pytest's
        default mode puts it on the path, and first, as Python puts it first. Measured over litellm: a module in a
        folder with no `__init__.py`, inside a package, had its import of an installed package held to a folder of that
        name beside it. Found by cross-checking definitions against codegraph: a script beside `game.py`, with more
        `game.py` elsewhere, read the six as ambiguous and bound nothing. Of several copies, the one in a folder above
        the importer, where exactly one is (`on_run_path`)."""
        if level:
            folder = PurePosixPath(importer).parent.parts
            if level - 1 > len(folder):
                return None
            found = self.exactly(folder[: len(folder) - (level - 1)] + parts)
        elif parts and parts[0] in _STDLIB:
            found = self.exactly(parts)
        else:
            folder = PurePosixPath(importer).parent
            below = not is_test(importer) and any(parent in self.packages for parent in folder.parents)
            inside = folder in self.packages or below
            found = (set() if inside else self.exactly((*folder.parts, *parts))) or self.by_tail.get(parts, set())
            found = self.on_run_path(importer, parts, found)
            if not found and (above := self.above(importer, parts)) is not None:
                found = self.exactly((*above, *parts))
        return next(iter(found)) if len(found) == 1 else None


def index(paths: Iterable[str], gone: Iterable[str] = (), extends: Callable[[str], bool] = _never) -> _Tree:
    """The files an import may name, indexed once for a tree: what `bindings` reads. A Python file `gone`, which the
    change moved or removed, is indexed only where `paths` hold no file for its module: read by review, a deleted
    package shadowed the module that took its place, which read as a leaf. `extends` says whether a package's
    `__init__.py` may extend its `__path__` (`extends_path`)."""
    held = set(paths)
    modules = {_module(path) for path in held}
    return _Tree(held | {path for path in gone if path.endswith(".py") and _module(path) not in modules}, extends)


def extends_path(module: ast.Module | None) -> bool:
    """Whether a package's `__init__.py` may extend its `__path__`, so another copy's modules answer through it:
    one that names `__path__`, as `pkgutil.extend_path` is called, or calls `declare_namespace`, or one not read,
    which may. Found by codegraph's golden cases, checked against CPython. Read by review: setuptools' own line,
    `__import__('pkg_resources').declare_namespace(__name__)`, calls it on a call, which no dotted name spells, and
    `sys.modules[__name__].__path__` names it as an attribute."""
    if module is None:
        return True
    return any(
        (isinstance(node, ast.Name) and node.id in ("__path__", "declare_namespace"))
        or (isinstance(node, ast.Attribute) and node.attr in ("__path__", "declare_namespace"))
        for node in ast.walk(module)
    )


def bindings(
    tree: _Tree, path: str, module: ast.Module, parsed: Mapping[str, ast.Module | None]
) -> dict[str, tuple[str, str | None]]:
    """Each name an import in `module` binds, at any depth, to the one file it names and the name it takes from that
    file, None for the module itself: `import a.b` binds `a.b`, as a call spells it; `from a import b` binds `b` to
    `a/b.py` where the tree holds that file, `a` is a package, and it binds no `b` of its own, as `parsed` reads it,
    else to `b` in `a`'s file. A name bound to two things binds nothing, unless each reaches one definition through
    modules that only pass the name on: found by cross-checking against codegraph, fsspec's `AbstractFileSystem`,
    imported from `.spec` and from the package that passes it on, bound nothing. An import two files could answer, and
    `*`, bind nothing."""
    bound: defaultdict[str, set[tuple[str, str | None] | None]] = defaultdict(set)
    for node in _statements(module):
        if isinstance(node, ast.Import):
            for alias in node.names:
                file = tree.one(path, 0, tuple(alias.name.split(".")))
                bound[alias.asname or alias.name].add((file, None) if file else None)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    bound[alias.asname or alias.name].add(_taken(tree, path, node, alias, parsed))
    held: dict[str, tuple[str, str | None]] = {}
    for name, targets in bound.items():
        if len(targets) > 1:  # read again where each leads: two ways that meet are one
            targets = {_passed_on(tree, target, parsed) for target in targets}
        if len(targets) == 1 and (target := next(iter(targets))) is not None:
            held[name] = target
    return held


def _taken(
    tree: _Tree, path: str, node: ast.ImportFrom, alias: ast.alias, parsed: Mapping[str, ast.Module | None]
) -> tuple[str, str | None] | None:
    """What `from ... import name` in `path` binds, as `bindings` reads it: the submodule, where a package holds one
    and binds no such name itself, else the name in the module's file; None where the tree holds neither."""
    parts = tuple(node.module.split(".")) if node.module else ()
    base = tree.one(path, node.level, parts)
    sub = tree.one(path, node.level, (*parts, alias.name)) if _holds_submodules(base) else None
    if sub and not (base and base != path and _binds_itself(tree, base, parsed.get(base), alias.name, sub)):
        return sub, None
    return (base, alias.name) if base else None


def _passed_on(
    tree: _Tree, target: tuple[str, str | None] | None, parsed: Mapping[str, ast.Module | None]
) -> tuple[str, str | None] | None:
    """Where `target` leads, followed `PASSED_ON` files deep through each module that binds the name by one import at
    its top alone, as `pkg/__init__.py`'s `from .spec import Base` passes `Base` on."""
    for _ in range(PASSED_ON):
        if target is None or target[1] is None or (module := parsed.get(target[0])) is None:
            break
        held = _top_names(module).get(target[1], [])
        if len(held) != 1 or not isinstance(node := held[0][0], ast.ImportFrom) or (alias := held[0][1]) is None:
            break
        if (passed := _taken(tree, target[0], node, alias, parsed)) in (None, target):
            break
        target = passed
    return target


def _holds_submodules(base: str | None) -> bool:
    """Whether what an import names may hold submodules: a package, or a folder with no `__init__.py`, which Python
    imports as a namespace. A module holds none: `a.py` beside a folder `a/` is what `import a` finds, and `from a
    import b` takes `b` from it, never `a/b.py` (agreed with codegraph 0.2.11 as a golden case, against CPython)."""
    return base is None or PurePosixPath(base).name == "__init__.py"


def _binds_itself(tree: _Tree, path: str, module: ast.Module | None, name: str, sub: str) -> bool:
    """Whether the package at `path` binds `name` at its top to what is not its submodule `sub`: a definition, an
    assignment, or a name or a module an import takes from elsewhere. `from pkg import name` runs `pkg/__init__.py` and
    takes its attribute, so where `from .spinner import spinner` set it, the import is the function, never the
    submodule. Where the package imports the submodule itself under the name, `from . import name`, it stands, and so
    it does where the name is bound only for a type checker or inside a function, which `_body` never reads. What a
    package that does not parse binds is unknown, never the submodule. Found by cross-checking against codegraph
    0.2.10 and 0.2.11, which agreed each answer with CPython: 4 imports over nine codebases."""
    if module is None:
        return True
    held = _top_names(module).get(name, [])
    imported = [(node, alias) for node, alias in held if isinstance(node, ast.Import | ast.ImportFrom)]
    if imported:
        return all(_imported_module(tree, path, node, alias) != sub for node, alias in imported)
    return bool(held)


def _imported_module(tree: _Tree, path: str, node: ast.stmt, alias: ast.alias | None) -> str | None:
    """The file an import in `path` binds under its name as a module: `import a.b as mod`'s `a/b.py`, `import a`'s
    `a`, `from . import mod`'s `mod.py`. None where it binds a name from a module, or a module the tree lacks."""
    if alias is None:
        return None
    if isinstance(node, ast.Import):
        dotted = alias.name.split(".") if alias.asname else alias.name.split(".")[:1]
        return tree.one(path, 0, tuple(dotted))
    if isinstance(node, ast.ImportFrom):
        parts = tuple(node.module.split(".")) if node.module else ()
        return tree.one(path, node.level, (*parts, alias.name))
    return None


#: What each module binds at its top, by name, kept while its syntax tree lives: many files import from one package.
_TOP_NAMES: weakref.WeakKeyDictionary[ast.Module, dict[str, list[tuple[ast.stmt, ast.alias | None]]]] = (
    weakref.WeakKeyDictionary()
)


def _top_names(module: ast.Module) -> dict[str, list[tuple[ast.stmt, ast.alias | None]]]:
    """Each name `module` binds at its top, as `_body` reads it, with each statement that binds it, and the alias of
    an import's."""
    if (held := _TOP_NAMES.get(module)) is None:
        held = _TOP_NAMES[module] = {}
        for node in _body(module):
            if isinstance(node, ast.Import | ast.ImportFrom):
                for alias in node.names:
                    if alias.name != "*":
                        held.setdefault(alias.asname or alias.name.partition(".")[0], []).append((node, alias))
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                held.setdefault(node.name, []).append((node, None))
            else:
                for bound in _stored(node):
                    held.setdefault(bound, []).append((node, None))
    return held


def _resolve(lookup: Callable[[tuple[str, ...]], set[str]], base: tuple[str, ...], names: list[str]) -> set[str]:
    """The files an import depends on: every package on the way to `base`, `base` itself, and each name that is a
    submodule of it. One rule for both lookups; measured before it, a changed `pkg/__init__.py` that three files
    reached through `pkg.x` was called a leaf."""
    found: set[str] = set()
    base = base[:_PARTS_READ]
    for depth in range(1, len(base) + 1):  # each package on the way runs its `__init__.py`; `base` is the last
        found |= lookup(base[:depth])
    for name in names:
        if name and name != "*":
            found |= lookup((*base, name))
    return found


#: The fields of a node that hold statements; no expression holds one.
_BODIES = ("body", "orelse", "finalbody", "handlers", "cases")


def _statements(module: ast.Module) -> Iterator[ast.AST]:
    """Every statement in `module` at any depth, and the handlers and cases that hold more: an import is always a
    statement, and statements are a tenth of a module's nodes. Measured on a 1,737-module head: `ast.walk` took 732 ms
    to find the imports, this 129 ms, the same ones."""
    stack: list[ast.AST] = list(module.body)
    while stack:
        node = stack.pop()
        yield node
        for field in _BODIES:
            stack.extend(getattr(node, field, ()))


def _dotted(node: ast.expr) -> str:
    """A called name as written, dotted, `find_user` or `users.find_user`; empty for anything else. Read without
    recursion, so no chain of attributes the parser accepts can stop it."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else ""


def _type_checking(test: ast.expr) -> bool | None:
    """True for `TYPE_CHECKING` however its module is named, `typing.TYPE_CHECKING` or `t.TYPE_CHECKING`, False for
    `not` it, each `not` turning it, None for any other test. A loop, never recursion: a test may hold as many `not`s as
    the parser takes."""
    negated = False
    while isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        negated, test = not negated, test.operand
    return (not negated) if _dotted(test).rpartition(".")[2] == "TYPE_CHECKING" else None


def _body(owner: ast.Module | ast.ClassDef) -> Iterator[ast.stmt]:
    """The statements of a module's or a class's body in the order Python runs them, those of a block inside it too,
    never a nested function's or class's, nor what only a type checker reads: an `if TYPE_CHECKING:` block runs its
    `else` alone, and `if not TYPE_CHECKING:` its body. An except handler is never read: its def stands in for what
    the `try` runs, an import or a definition. Read by a review of codegraph's `lookup`: a stub under
    `if TYPE_CHECKING:` read as the class's method, where Python finds its base's; and by review, a class's handler
    stood for the method its `try` defines."""
    waiting: list[Iterator[ast.stmt]] = [iter(owner.body)]
    while waiting:
        if (node := next(waiting[-1], None)) is None:
            waiting.pop()
            continue
        yield node
        blocks: list[list[ast.stmt]] = []
        if isinstance(node, ast.If) and (checked := _type_checking(node.test)) is not None:
            blocks = [node.orelse] if checked else [node.body]
        elif isinstance(node, ast.If | ast.For | ast.AsyncFor | ast.While):
            blocks = [node.body, node.orelse]
        elif isinstance(node, ast.With | ast.AsyncWith):
            blocks = [node.body]
        elif isinstance(node, ast.Try | ast.TryStar):
            blocks = [node.body, node.orelse, node.finalbody]
        elif isinstance(node, ast.Match):
            blocks = [case.body for case in node.cases]
        if blocks:
            waiting.append(iter([statement for block in blocks for statement in block]))


def _stored(node: ast.stmt) -> Iterator[str]:
    """The names a statement binds itself: what it assigns, a loop's or a `with`'s target, an import, a walrus. None of
    a block inside it, which `_body` reads, nor of a comprehension or a lambda, scopes of their own, nor of a bare
    annotation, which binds no name."""
    if isinstance(node, ast.Import | ast.ImportFrom):
        yield from (alias.asname or alias.name.partition(".")[0] for alias in node.names if alias.name != "*")
    elif not (isinstance(node, ast.AnnAssign) and node.value is None):
        waiting = list(ast.iter_child_nodes(node))
        while waiting:
            child = waiting.pop()
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                yield child.id
            elif not isinstance(child, _OWN_SCOPES):
                waiting += ast.iter_child_nodes(child)


#: What `_stored` never reads inside: a statement, which `_body` reads, and a scope of its own.
_OWN_SCOPES = (ast.stmt, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _imports(path: str, module: ast.Module, tree: _Tree) -> set[str]:
    """Every file in the tree `path` imports, itself excluded."""
    found: set[str] = set()
    for node in _statements(module):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found |= tree.absolute(path, alias.name, [])
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            if node.level:
                found |= tree.relative(path, node.level, node.module, names)
            else:
                found |= tree.absolute(path, node.module, names)
    return found - {path}


def blast_radius(
    modules: Mapping[str, ast.Module | None],
    changed: Sequence[Entry],
    unread: Collection[str] = (),
    *,
    listed: bool = True,
) -> Blast:
    """Each changed file's radius over the Python files at the head, `modules` as parsed by path, None for one the
    parser refused; `unread` were not read, yet still what an import names, and `listed` is False when the tree could
    not be listed, so `modules` is empty for want of looking.

    A file the change deleted is still looked for: what at the head imports it
    now imports nothing, which is the widest radius of all.
    """
    deleted = {c["path"] for c in changed if c["status"] == "D" and c["path"].endswith(".py")}
    tree = index(
        {*modules, *(path for path in unread if path.endswith(".py"))},
        deleted,
        # A package the change deleted is read as a regular one, as the rules read it: not as one not read.
        lambda path: path not in deleted and extends_path(modules.get(path)),
    )
    dependents: dict[str, set[str]] = defaultdict(set)
    unparsed: list[str] = []
    for path, module in modules.items():
        if module is None:
            unparsed.append(path)
            continue
        for target in _imports(path, module, tree):
            dependents[target].add(path)

    # Asked once per file, never per file reached: measured as --all reads 4,340 files, the radii took 20.6 s, now 7.4.
    test_files = {path for path in modules if is_test(path)}
    measured = [entry["path"] for entry in changed if entry["path"].endswith(".py")]
    component = _components(dependents, measured)
    reached = _Reached(dependents, component, test_files)
    radii = []
    for entry in changed:
        path = entry["path"]
        if not path.endswith(".py"):
            radii.append(Radius(path))
            continue
        importers = dependents.get(path, set())  # each one also reached, so `direct` is a part of the counts
        direct = (*sorted(importers - test_files), *sorted(importers & test_files))
        counts = reached.counts(component[path])  # what imports the file, or imports something that does
        if counts is None:
            radii.append(Radius(path, deleted=path in deleted, direct=direct, counted=False))
            continue
        modules_reached, tests_reached = counts
        own = (0, 1) if path in test_files else (1, 0)  # the file itself, in its own component, is no dependent
        radii.append(Radius(path, modules_reached - own[0], tests_reached - own[1], path in deleted, direct))
    # Widest first: the most modules importing it themselves, then the most reached. By reach alone, measured on ADK,
    # its `__init__.py`, which 613 modules import, came after 88 files reaching one module more, one imported once.
    radii.sort(
        key=lambda r: (not r.measured, not r.counted, -len(set(r.direct) - test_files), -r.modules, -r.tests, r.path)
    )
    return Blast(tuple(radii), tuple(sorted(unparsed)), len(unread), listed)


def _components(edges: Mapping[str, set[str]], roots: Iterable[str]) -> dict[str, int]:
    """Each file a walk from `roots` along `edges` reaches, by the number of its component: files that reach each other
    share one, a cycle of imports read as one. Only what the roots reach is read."""
    found = _Tarjan(edges)
    for root in roots:
        found.walk(root)
    return found.component


class _Tarjan:
    """Tarjan's components, an edge a turn on a list of its own, so a cycle of any length costs no recursion."""

    def __init__(self, edges: Mapping[str, set[str]]) -> None:
        self.edges = edges
        self.index: dict[str, int] = {}
        self.low: dict[str, int] = {}
        self.stack: list[str] = []
        self.held: set[str] = set()
        self.component: dict[str, int] = {}

    def walk(self, root: str) -> None:
        work = [] if root in self.index else [self._enter(root)]
        while work:
            node, onward = work[-1]
            nxt = next(onward, None)
            if nxt is None:  # every edge of it read
                work.pop()
                if work:
                    self.low[work[-1][0]] = min(self.low[work[-1][0]], self.low[node])
                self._leave(node)
            elif nxt not in self.index:
                work.append(self._enter(nxt))
            elif nxt in self.held:
                self.low[node] = min(self.low[node], self.index[nxt])

    def _enter(self, node: str) -> tuple[str, Iterator[str]]:
        self.index[node] = self.low[node] = len(self.index)
        self.stack.append(node)
        self.held.add(node)
        return node, iter(self.edges.get(node, ()))

    def _leave(self, node: str) -> None:
        """A component's root takes itself and all above it on the stack, numbered by it."""
        if self.low[node] == self.index[node]:
            member = ""
            while member != node:
                member = self.stack.pop()
                self.held.discard(member)
                self.component[member] = self.index[node]


class _Reached:
    """How many modules and tests each component reaches, its own members included: walked once a component, shared by
    every changed file in it, every walk spending the radii's `RADIUS_STEPS`. None past them."""

    def __init__(self, edges: Mapping[str, set[str]], component: Mapping[str, int], tests: set[str]) -> None:
        self.onward: dict[int, set[int]] = defaultdict(set)
        self.members: dict[int, list[int]] = defaultdict(lambda: [0, 0])  # a component's modules and tests
        for node, number in component.items():
            self.members[number][node in tests] += 1
            self.onward[number].update(component[nxt] for nxt in edges.get(node, ()) if component[nxt] != number)
        self.known: dict[int, tuple[int, int]] = {}
        self.steps = RADIUS_STEPS

    def counts(self, start: int) -> tuple[int, int] | None:
        if start in self.known:
            return self.known[start]
        seen, frontier, totals = {start}, [start], [0, 0]
        while frontier:
            if self.steps <= 0:
                return None
            self.steps -= 1
            number = frontier.pop()
            totals[0] += self.members[number][0]
            totals[1] += self.members[number][1]
            for nxt in self.onward[number] - seen:
                seen.add(nxt)
                frontier.append(nxt)
        self.known[start] = (totals[0], totals[1])
        return self.known[start]


def _names(radius: Radius) -> str:
    """The files that import it themselves, `NAMES_SHOWN` of them named and the rest counted."""
    shown = ", ".join(radius.direct[:NAMES_SHOWN])
    return shown + (f", and {len(radius.direct) - NAMES_SHOWN} more" if len(radius.direct) > NAMES_SHOWN else "")


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def describe(radius: Radius, floor: bool) -> str:
    """One line a guideline or a person reads: what depends on the file, by name, or why nothing was counted.

    `floor` is the run's `Blast.floor`: over a tree not read whole, a zero is never a leaf, deleted or not.
    """
    if not radius.measured:
        return "not measured: not a Python file"
    if not radius.counted:
        named = f". Direct importers: {_names(radius)}" if radius.direct else ""
        return f"not counted: the radii spent the {RADIUS_STEPS:,} steps they take in all before it{named}"
    if not radius.reach:
        if floor:
            said = "nothing read imports it. The review did not read the tree whole"
        else:
            said = "nothing at the head imports it"
        if radius.deleted:
            return f"deleted by this change. {said[:1].upper()}{said[1:]}"
        return said if floor else f"a leaf: {said}"
    parts = [_count(radius.modules, "module")] if radius.modules else []
    parts += [_count(radius.tests, "test")] if radius.tests else []
    who = " and ".join(parts)
    # The counts are all that depends on it; the names are those that import it themselves, the call sites to read.
    shown = _names(radius)
    directly = f", {len(radius.direct)} of them directly" if len(radius.direct) < radius.reach else ""
    verb = "depends" if radius.reach == 1 else "depend"
    at_least = " (at least: the tree was not read whole)" if floor else ""
    if radius.deleted:
        return f"deleted by this change, yet {who} at the head still {verb} on it{directly}{at_least}: {shown}"
    return f"{who} {verb} on it at the head{directly}{at_least}: {shown}"
