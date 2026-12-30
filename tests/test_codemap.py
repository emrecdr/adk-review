"""The code map: codegraph's graph of the base and the head, built from what the review read, and what reads it."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import codegraph
import pytest
from conftest import _committed, _git_in, branched, reviewed


def _module(name: str):
    """A module of the package as it stands when the test runs: the `cli` fixture imports the package afresh, and
    a class imported at this file's top would be another class than the one the code builds."""
    return importlib.import_module(f"adk_review.collect.{name}")


def _evidence(repo: Path, base: str | None = "main", **how) -> dict:
    return _module("git").collect_evidence(str(repo), base, "change", guidelines=True, **how)


def _built(evidence: dict):
    return _module("codemap").built(evidence["preflight"], evidence["tree"], evidence["files"], whole=evidence["whole"])


def test_a_change_to_a_python_file_builds_the_base_and_the_head(tmp_path: Path) -> None:
    repo = branched(tmp_path, {"a.py": "def old():\n    return 1\n"}, {"a.py": "def new():\n    return 1\n"})
    evidence = _evidence(repo)
    code_map = _module("codemap").code_map
    mapped = code_map(evidence)
    assert isinstance(mapped, _module("codemap").CodeMap)
    assert [symbol.id for symbol in mapped.base.definition("old")] == ["a.py::old"]
    assert mapped.head.definition("old") == ()
    assert code_map(evidence) is mapped, "built once a review"


def test_a_file_the_head_read_left_out_is_unread_never_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`big.py` grows past the head read's cap: read as removed, the import of its `thing` would break."""
    monkeypatch.setattr(_module("git"), "MAX_FILE_BYTES", 100)
    before = {"big.py": "def thing():\n    pass\n", "c.py": "from big import thing\n"}
    repo = branched(tmp_path, before, {"big.py": "def thing():\n    pass\n" + "# padding\n" * 20})
    mapped = _built(_evidence(repo))
    assert isinstance(mapped, _module("codemap").CodeMap)
    assert "big.py" in {file.path for file in mapped.head.unparsed()}
    assert codegraph.diff(mapped.base, mapped.head).broken_imports == ()


def test_the_configuration_is_read_at_the_merge_base(tmp_path: Path) -> None:
    before = {
        "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["src"]\n',
        "src/pkg/__init__.py": "",
        "src/pkg/m.py": "def f():\n    return 1\n",
        "tests/test_m.py": "from pkg.m import f\n\n\ndef test_f():\n    assert f() == 1\n",
    }
    after = {
        "pyproject.toml": "[tool.pytest.ini_options]\n",
        "tests/test_m.py": "from pkg.m import f\n\n\ndef test_f():\n    assert f() == 1, 'one'\n",
    }
    mapped = _built(_evidence(branched(tmp_path, before, after)))
    assert isinstance(mapped, _module("codemap").CodeMap)
    [imported] = [one for one in mapped.head.imports if one.path == "tests/test_m.py"]
    assert imported.target == "src/pkg/m.py"


def test_a_configuration_file_the_change_deletes_is_still_read_at_the_merge_base(tmp_path: Path, cli) -> None:
    """Found by an outside audit and reproduced: the base's configuration was looked for by the head's paths, so a
    change that deleted `pytest.ini` beside a rename read no `pythonpath`, and the test's broken import and call went
    unnamed, under `--path` too."""
    before = {
        "pytest.ini": "[pytest]\npythonpath = custom_lib\n",
        "custom_lib/helper.py": "def calc():\n    return 1\n",
        "tests/test_helper.py": "from helper import calc\n\n\ndef test_calc():\n    assert calc() == 1\n",
    }
    repo = branched(tmp_path, before, {"custom_lib/helper.py": "def calc_v2():\n    return 1\n"})
    _git_in(repo, "rm", "-q", "pytest.ini")
    _git_in(repo, "commit", "-qm", "drop the configuration")
    for scope in ((), ("--path", "custom_lib")):
        code, report = _checked(cli, repo, "--head", "change", "--base", "main", *scope)
        found = [(file, line) for file, line, _title in _found(report)]
        assert (code, found) == (1, [("tests/test_helper.py", 1), ("tests/test_helper.py", 5)]), scope


def test_nothing_is_mapped_where_no_python_file_changed_or_under_all(tmp_path: Path) -> None:
    repo = branched(tmp_path, {"a.py": "A = 1\n", "README.md": "one\n"}, {"README.md": "two\n"})
    assert _built(_evidence(repo)) is None
    assert _built(_evidence(repo, base=None)) is None


def test_a_failing_build_is_named_never_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deep(*_args: object, **_kwargs: object) -> None:
        raise RecursionError("deep")

    monkeypatch.setattr(codegraph, "build", deep)
    repo = branched(tmp_path, {"a.py": "def old():\n    return 1\n"}, {"a.py": "def new():\n    return 1\n"})
    assert _built(_evidence(repo)) == "codegraph raised RecursionError: deep"


def _checked(cli, repo: Path, *argv: str) -> tuple[int, dict]:
    """The command running `broken-uses` alone, over `branched`'s change against `main` unless `argv` says otherwise,
    its bar at major, the rule's severity, so a finding is exit 1."""
    report = repo.parent / f"{repo.name}-broken.json"
    scope = list(argv) or ["--head", "change", "--base", "main"]
    checked = ["--check", "rule.broken-uses", "--fail-on", "major", "--json", str(report)]
    code = cli.main([str(repo), *scope, *checked])
    return code, json.loads(report.read_text(encoding="utf-8"))


def _found(report: dict) -> list[tuple[str, int, str]]:
    return [(f["file"], f["line"], f["title"]) for f in report["findings"] if f["check"] == "rule.broken-uses"]


FIXTURE = "import pytest\n\n\n@pytest.fixture\ndef {}():\n    return 1\n"


def test_a_renamed_fixture_still_requested_is_named_at_the_test(tmp_path: Path, cli) -> None:
    before = {"tests/conftest.py": FIXTURE.format("db"), "tests/test_a.py": "def test_x(db):\n    assert db == 1\n"}
    repo = branched(tmp_path, before, {"tests/conftest.py": FIXTURE.format("store")})
    code, report = _checked(cli, repo)
    assert code == 1
    [(file, line, title)] = _found(report)
    assert (file, line) == ("tests/test_a.py", 1)
    assert "requests the fixture `db`" in title


def test_a_method_renamed_and_still_called_through_self_is_named(tmp_path: Path, cli) -> None:
    method = "class A:\n    def {}(self):\n        return 1\n\n    def run(self):\n        return self.old()\n"
    repo = branched(tmp_path, {"a.py": method.format("old")}, {"a.py": method.format("new")})
    code, report = _checked(cli, repo)
    assert code == 1
    assert [(file, line) for file, line, _title in _found(report)] == [("a.py", 6)]


def _moved(tmp_path: Path, caller: str | None) -> Path:
    """`a.py` moved to `b.py` on the branch, `c.py`'s use of it rewritten to `caller` where given."""
    before = {"a.py": "def f():\n    return 1\n", "c.py": "import a\n\n\ndef g():\n    return a.f()\n"}
    tmp_path.mkdir()
    repo = branched(tmp_path, before, {"README.md": "moved\n"})
    _git_in(repo, "mv", "a.py", "b.py")
    if caller is not None:
        (repo / "c.py").write_text(caller, encoding="utf-8", newline="\n")
    _git_in(repo, "commit", "-qam", "move")
    return repo


def test_a_moved_module_still_imported_names_where_it_went(tmp_path: Path, cli) -> None:
    code, report = _checked(cli, _moved(tmp_path / "kept", None))
    assert code == 1
    assert any(title.endswith("which the change moved to `b.py`") for _file, _line, title in _found(report))
    followed = _moved(tmp_path / "followed", "import b\n\n\ndef g():\n    return b.f()\n")
    assert _checked(cli, followed)[0] == 0


def test_a_staged_rename_is_named_under_staged(tmp_path: Path, cli) -> None:
    repo = tmp_path / "staged"
    repo.mkdir()
    _git_in(repo, "init", "-q", "-b", "main")
    (repo / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8", newline="\n")
    (repo / "c.py").write_text("from a import f\n", encoding="utf-8", newline="\n")
    _git_in(repo, "add", "-A")
    _git_in(repo, "commit", "-qm", "base")
    _git_in(repo, "mv", "a.py", "b.py")
    code, report = _checked(cli, repo, "--staged")
    assert code == 1
    assert [file for file, _line, _title in _found(report)] == ["c.py"]


def test_a_failing_map_is_a_hole_never_silence(tmp_path: Path, cli, monkeypatch: pytest.MonkeyPatch) -> None:
    def deep(*_args: object, **_kwargs: object) -> None:
        raise RecursionError("deep")

    monkeypatch.setattr(codegraph, "build", deep)
    repo = branched(tmp_path, {"a.py": "def old():\n    return 1\n"}, {"a.py": "def new():\n    return 1\n"})
    code, report = _checked(cli, repo)
    assert code == 3
    assert "codegraph raised RecursionError" in report["could_not_look"]["rule.broken-uses"]


def test_a_change_that_keeps_every_name_finds_nothing(tmp_path: Path, cli) -> None:
    before = {"a.py": "def f():\n    return 1\n", "c.py": "from a import f\n\nX = f()\n"}
    repo = branched(tmp_path, before, {"a.py": "def f():\n    return 2\n"})
    code, report = _checked(cli, repo)
    assert (code, _found(report)) == (0, [])


def test_a_definition_removed_from_a_moved_file_is_said_removed_never_moved(tmp_path: Path, cli) -> None:
    """Read by review: `a.py` moved to `b.py` and its `f` renamed `g` in one change, and the call of `f` left in `b.py`
    was said to reach what the change moved to `b.py`, a file that holds no `f`."""
    before = {"a.py": "def f():\n    return 1\n\n\ndef h():\n    return f()\n", "c.py": "from a import h\n"}
    repo = branched(tmp_path, before, {"README.md": "moved\n"})
    _git_in(repo, "mv", "a.py", "b.py")
    (repo / "b.py").write_text("def g():\n    return 1\n\n\ndef h():\n    return f()\n", encoding="utf-8", newline="\n")
    _git_in(repo, "commit", "-qam", "move and rename")
    found = {(file, line): title for file, line, title in _found(_checked(cli, repo)[1])}
    assert found[("b.py", 6)] == "broken-uses: this line calls `f` of `a.py`, which the change removed", found
    assert found[("c.py", 1)] == "broken-uses: this import names `h` of `a.py`, which the change moved to `b.py`", found


def test_an_import_a_try_guards_against_import_error_is_left_alone(tmp_path: Path, cli) -> None:
    """Read by review: its fallback runs, where the finding said the code fails. The callers rule leaves it so too.
    Read by review, and reproduced: under `contextlib.suppress(ImportError)`, the same guard, it was named."""
    guarded = "try:\n    from fast import speedup\nexcept ImportError:\n    speedup = None\n"
    held = "import contextlib\n\nspeedup = None\nwith contextlib.suppress(ImportError):\n    from fast import speedup\n"
    before = {
        "fast.py": "def speedup():\n    return 1\n",
        "guarded.py": guarded,
        "held.py": held,
        "plain.py": "from fast import speedup\n",
    }
    repo = branched(tmp_path, before, {"fast.py": "def other():\n    return 1\n"})
    assert [(file, line) for file, line, _title in _found(_checked(cli, repo)[1])] == [("plain.py", 1)]


def test_a_use_after_a_guarded_import_that_fails_in_its_try_is_left_alone(tmp_path: Path, cli) -> None:
    """Found by an outside audit and reproduced: the import was left alone, but a call below it in the same `try` was
    named, though it never runs once the import fails. A use after the `try` stays named."""
    guarded = "try:\n    from fast import speedup\n    VAL = speedup()\nexcept ImportError:\n    VAL = 0\n"
    before = {"fast.py": "def speedup():\n    return 1\n", "guarded.py": guarded + "\nLATER = speedup()\n"}
    repo = branched(tmp_path, before, {"fast.py": "def other():\n    return 1\n"})
    assert [(file, line) for file, line, _title in _found(_checked(cli, repo)[1])] == [("guarded.py", 7)]


def test_the_code_below_a_try_whose_except_leaves_is_left_alone(tmp_path: Path, cli) -> None:
    """Read by review, and reproduced: `except ImportError: return xs`, and the use below the `try` was named, though
    Python reaches it only where the import held. Where another `except` goes on, or the import stands under an `if`,
    the code below runs, and a use there stays named."""

    def lazy(guard: str, body: str = "        from fast import speedup\n") -> str:
        return f"def run(xs):\n    try:\n{body}{guard}    return speedup(xs)\n"

    leaves = "    except ImportError:\n        return xs\n"
    before = {
        "fast.py": "def speedup(xs):\n    return xs\n",
        "leaves.py": lazy(leaves),
        "goes_on.py": lazy(leaves + "    except OSError:\n        print(xs)\n"),
        "maybe.py": lazy(leaves, "        if xs:\n            from fast import speedup\n"),
    }
    repo = branched(tmp_path, before, {"fast.py": "def other():\n    return 1\n"})
    found = [(file, line) for file, line, _title in _found(_checked(cli, repo)[1])]
    assert found == [("goes_on.py", 8), ("maybe.py", 7)]


def test_the_else_of_a_try_whose_import_fails_is_left_alone(tmp_path: Path, cli) -> None:
    """Found by an outside audit and reproduced: a use in the `else:` of the `try` was named, though Python runs an
    `else:` only where the `try` raised nothing. An import under an `if` may not run at all, so the `else:` of its `try`
    may, and a use there stays named. Read by review: the decorator of a function first in the `else:` was named."""
    sure = "try:\n    from fast import speedup\nexcept ImportError:\n    VAL = 0\nelse:\n    VAL = speedup()\n"
    decorated = sure.replace("    VAL = speedup()\n", "    @speedup\n    def run():\n        return 1\n")
    maybe = (
        "import sys\n\ntry:\n    if sys.argv:\n        from fast import speedup\nexcept ImportError:\n    VAL = 0\n"
        "else:\n    VAL = speedup()\n"
    )
    before = {"fast.py": "def speedup():\n    return 1\n", "sure.py": sure, "deco.py": decorated, "maybe.py": maybe}
    repo = branched(tmp_path, before, {"fast.py": "def other():\n    return 1\n"})
    assert [(file, line) for file, line, _title in _found(_checked(cli, repo)[1])] == [("maybe.py", 9)]


def test_an_import_is_read_against_the_innermost_try_that_guards_it(tmp_path: Path, cli) -> None:
    """After an inner `try` whose fallback ran, the outer one goes on, so a use there stays named; and an import in an
    `except` stands in no body its own `try` guards. A `try` in an `else:` or a `finally:` is read as any other."""
    take, change = "from fast import speedup\n", {"fast.py": "def other():\n    return 1\n"}
    inner = f"try:\n    try:\n        {take}    except ImportError:\n        print('slow')\n    speedup()\n"
    lazy = f"        try:\n            {take}        except ImportError:\n            return xs\n        speedup(xs)\n"
    before = {
        "fast.py": "def speedup(xs=()):\n    return xs\n",
        "inner.py": f"{inner}except ImportError:\n    print('none')\n",
        "fallback.py": f"try:\n    import quick\nexcept ImportError:\n    {take}",
        "in_else.py": f"def run(xs):\n    if not xs:\n        return xs\n    else:\n{lazy}",
        "in_finally.py": f"def run(xs):\n    try:\n        xs.sort()\n    finally:\n{lazy}",
    }
    code, report = _checked(cli, branched(tmp_path, before, change))
    named = [(file, line) for file, line, _title in _found(report)]
    assert (code, named) == (1, [("fallback.py", 4), ("inner.py", 6)]), report


def test_an_import_that_breaks_under_the_error_its_test_asks_for_is_named(tmp_path: Path, cli) -> None:
    """Read by review, and reproduced: a test that a call raises ImportError, for a package not installed, passes once
    the change takes the function away, since its import raises the same error, and it tests nothing any more. Read as
    a guard, `pytest.raises` hid both lines. A test that proves that the name is gone is named too, and the guide says
    so."""
    text = "import pytest\n\n\ndef test_it():\n    with pytest.raises(ImportError):\n        from fast import speedup\n"
    before = {"fast.py": "def speedup():\n    import cython\n", "tests/test_fast.py": f"{text}\n        speedup()\n"}
    repo = branched(tmp_path, before, {"fast.py": "def faster():\n    import cython\n"})
    named = [(file, line) for file, line, _title in _found(_checked(cli, repo)[1])]
    assert named == [("tests/test_fast.py", 6), ("tests/test_fast.py", 8)], named


def test_an_except_that_raises_again_guards_no_import(tmp_path: Path, cli) -> None:
    """Read by review, and reproduced: `except ImportError as exc: raise RuntimeError(...)` was read as a fallback, so
    the file that fails where it is imported was named by no rule. Python runs the first `except` that catches it. Read
    by a later review: nor was a script whose `except` ends in `sys.exit(...)`, which ends it at each start."""
    take = "try:\n    from fast import speedup\n"
    again = "except ImportError as exc:\n    raise RuntimeError('install fast') from exc\n"
    before = {
        "fast.py": "def speedup():\n    return 1\n",
        "again.py": take + again,
        "quits.py": f"import sys\n\n{take}except ImportError:\n    sys.exit('install fast')\n",
        "first.py": f"{take}{again}except Exception:\n    speedup = None\n",
        "falls.py": f"{take}except ImportError:\n    speedup = None\n{again.replace('ImportError', 'Exception')}",
    }
    repo = branched(tmp_path, before, {"fast.py": "def other():\n    return 1\n"})
    named = [(file, line) for file, line, _title in _found(_checked(cli, repo)[1])]
    assert named == [("again.py", 2), ("first.py", 2), ("quits.py", 4)], named


#: A link made a file, as git prints it: the link's removal, then a second header, then the file's addition.
TYPECHANGE = (
    "diff --git a/a.py b/a.py\ndeleted file mode 120000\nindex 1add1fa..0000000\n--- a/a.py\n+++ /dev/null\n"
    "@@ -1 +0,0 @@\n-target.py\n\\ No newline at end of file\ndiff --git a/a.py b/a.py\nnew file mode 100644\n"
    "index 0000000..b859599\n--- /dev/null\n+++ b/a.py\n@@ -0,0 +1,2 @@\n+def f():\n+    return 1"
)


def test_a_file_made_another_type_reads_its_second_header_as_no_line() -> None:
    """Found by an outside audit and reproduced: inside the first hunk, the second header's `--- /dev/null` read as a
    removed line and its `+++ b/a.py` as an added one, numbered 1 beside the file's own first line."""
    diff = _module("diff")
    assert diff.removed_lines(TYPECHANGE) == [(1, "target.py")]
    assert diff.added_lines(TYPECHANGE) == [(1, "def f():"), (2, "    return 1")]


def _callers(repo: Path, base: str | None = "main") -> str:
    return _evidence(repo, base)["callers"]


def test_a_changed_init_shows_the_code_that_creates_its_class(tmp_path: Path) -> None:
    """Today's calls showed none here: a class's call runs its `__init__`, and no caller was counted."""
    made = "class Repo:\n    def __init__(self, n):\n        self.n = {}\n"
    before = {"repo.py": made.format("n"), "use.py": "from repo import Repo\n\n\ndef make():\n    return Repo(1)\n"}
    text = _callers(branched(tmp_path, before, {"repo.py": made.format("n * 2")}))
    assert "- `use.py` creates `Repo` from `repo.py`:" in text
    assert "   5 |     return Repo(1)" in text


def test_a_method_whose_first_line_changed_is_the_change_never_its_class(tmp_path: Path) -> None:
    """Read by review: a removed line was placed at the line before it, `class Billing:`, so the class read as
    changed, and every creation of it was shown ahead of the method's own calls. A removed line is read where the
    base held it: in `charge`. A field a dataclass loses still reads as the class's change, its creations shown."""
    for side in ("method", "field"):
        (tmp_path / side).mkdir()
    billing = "class Billing:\n    def charge(self, amount{}):\n        return amount\n"
    use = "from billing import Billing\n\n\ndef make():\n    return Billing()\n\n\ndef pay(bill: Billing):\n"
    before = {"billing.py": billing.format(""), "use.py": use + "    return bill.charge(5)\n"}
    text = _callers(branched(tmp_path / "method", before, {"billing.py": billing.format(", currency='EUR'")}))
    assert "calls `Billing.charge()`" in text and "   9 |     return bill.charge(5)" in text, text
    assert "return Billing()" not in text, text
    model = "from dataclasses import dataclass\n\n\n@dataclass\nclass Outcome:\n    title: str\n"
    before = {
        "model.py": model + "    severity: str = ''\n",
        "make.py": "from model import Outcome\n\nX = Outcome('t')\n",
    }
    text = _callers(branched(tmp_path / "field", before, {"model.py": model}))
    assert "   3 | X = Outcome('t')" in text, text


def test_a_method_added_or_removed_after_a_blank_line_is_never_its_class_s_change(tmp_path: Path) -> None:
    """Read by review: a blank line between two methods lies in the class and in no method, so a method added after
    one, or removed with one, read as the class's change, and each creation of the class was shown."""
    billing = "class Billing:\n    def charge(self, x):\n        return x\n"
    void = "\n    def void(self, x):\n        return 0\n"
    use = "from billing import Billing\n\n\ndef make():\n    return Billing()\n"
    for side, before, after in (("added", billing, billing + void), ("removed", billing + void, billing)):
        (tmp_path / side).mkdir()
        text = _callers(branched(tmp_path / side, {"billing.py": before, "use.py": use}, {"billing.py": after}))
        assert "return Billing()" not in text, (side, text)


def test_a_deleted_function_shows_no_caller_of_the_function_above_it(tmp_path: Path) -> None:
    """Read by review: today's reading, kept beside the map's, placed a removed line by the line before it, so deleting
    `g` read as a change of `f` above it, and `f`'s callers were shown as calls into changed code."""
    before = {
        "lib.py": "def f():\n    return 1\n\n\ndef g():\n    return 2\n",
        "user.py": "from lib import f\n\n\ndef a():\n    return f()\n",
    }
    text = _callers(branched(tmp_path, before, {"lib.py": "def f():\n    return 1\n"}))
    assert "return f()" not in text, text


def test_the_source_s_uses_come_before_the_tests_and_a_fixture_s_requests_are_shown(tmp_path: Path) -> None:
    helper = "import pytest\n\n\ndef helper():\n    return {}\n\n\n@pytest.fixture\ndef db():\n    return {}\n"
    before = {
        "tests/conftest.py": helper.format(1, 1),
        "tests/test_a.py": "from conftest import helper\n\n\ndef test_x(db):\n    assert helper() == db\n",
        "tests/run.py": "",
        "app.py": "def use():\n    from tests.conftest import helper\n\n    return helper()\n",
    }
    text = _callers(branched(tmp_path, before, {"tests/conftest.py": helper.format(2, 2)}))
    assert text.index("- `app.py` calls `helper()`") < text.index("- `tests/test_a.py` calls `helper()`")
    assert "- `tests/test_a.py` requests the fixture `db` from `tests/conftest.py`:" in text


CHAIN = {
    "a.py": "def f():\n    return 1\n",
    "b.py": "from a import f\n\n\ndef g():\n    return f()\n",
    "c.py": "from b import g\n\n\ndef h():\n    return g()\n",
    "tests/test_b.py": "from b import g\n\n\ndef test_g():\n    assert g() == 1\n",
    "tests/test_c.py": "from c import h\n\n\ndef test_h():\n    assert h() == 1\n",
}


def test_one_step_further_lists_the_callers_of_a_caller_outside_tests(tmp_path: Path) -> None:
    text = _callers(branched(tmp_path, CHAIN, {"a.py": "def f():\n    return 2\n"}))
    assert "- `b.py` calls `f()` from `a.py`:" in text
    further = [line for line in text.splitlines() if "one step further" in line]
    assert further == ["- one step further from `f` of `a.py`: `c.py:5` in `h` calls `g()`"]


def test_the_tests_that_reach_a_changed_definition_are_named_without_code(tmp_path: Path) -> None:
    text = _callers(branched(tmp_path, CHAIN, {"a.py": "def f():\n    return 2\n"}))
    assert "- tests that reach `f` of `a.py`: `tests/test_b.py`, `tests/test_c.py`" in text
    assert "def test_" not in text


def test_a_caller_in_a_key_file_is_listed_never_shown(tmp_path: Path) -> None:
    key = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIEow\n-----END " + "RSA PRIVATE KEY-----\n"
    before = {"a.py": "def f():\n    return 1\n", "k.py": f'KEY = """{key}"""\n\nfrom a import f\n\nX = f()\n'}
    text = _callers(branched(tmp_path, before, {"a.py": "def f():\n    return 2\n"}))
    assert "`k.py:8`" in text
    assert "PRIVATE KEY" not in text and "X = f()" not in text


def test_a_failing_map_falls_back_to_today_s_callers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deep(*_args: object, **_kwargs: object) -> None:
        raise RecursionError("deep")

    monkeypatch.setattr(codegraph, "build", deep)
    evidence = _evidence(branched(tmp_path, CHAIN, {"a.py": "def f():\n    return 2\n"}))
    assert evidence["callers"] == _module("change").callers_of(evidence["tree"], evidence["files"]) != ""


def test_a_failing_query_of_the_map_falls_back_to_today_s_callers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read by review: the map's build was guarded, but a query of it raised out of the gathering, and every review
    that runs a guideline ended in an error. A failing query reads the callers as a failing build does."""

    def fails(*_args: object, **_kwargs: object) -> None:
        raise IndexError("probe")

    monkeypatch.setattr(codegraph.Graph, "callers", fails)
    evidence = _evidence(branched(tmp_path, CHAIN, {"a.py": "def f():\n    return 2\n"}))
    assert evidence["callers"] == _module("change").callers_of(evidence["tree"], evidence["files"]) != ""


def test_a_blank_or_comment_line_of_a_string_in_a_function_is_its_change(tmp_path: Path) -> None:
    """Read by review: a line that holds no code was read as no change, so a function whose string changed in a `#` or
    a blank line alone showed no caller. Inside a function every line is read; between a class's methods, none."""
    query = 'def query():\n    return """\nSELECT 1\n# limit{}\n"""\n'
    before = {"q.py": query.format(""), "u.py": "from q import query\n\n\ndef run():\n    return query()\n"}
    text = _callers(branched(tmp_path, before, {"q.py": query.format(" 5")}))
    assert "- `u.py` calls `query()` from `q.py`:" in text


def test_a_line_removed_from_a_file_the_base_read_left_out_is_placed_at_the_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read by review: a removed line is placed where the base held it, and a base copy past the read's cap holds no
    definition, so a change that only removed lines showed no caller. There it is placed by the line before it."""
    monkeypatch.setattr(_module("git"), "MAX_FILE_BYTES", 250)
    base = "# " + "x" * 300 + "\ndef charge(n):\n    if n < 0:\n        return 0\n    return n\n"
    before = {"c.py": base, "u.py": "from c import charge\n\n\ndef pay():\n    return charge(1)\n"}
    text = _callers(branched(tmp_path, before, {"c.py": "def charge(n):\n    return n\n"}))
    assert "- `u.py` calls `charge()` from `c.py`:" in text


def test_under_all_the_callers_are_today_s(tmp_path: Path) -> None:
    evidence = _evidence(branched(tmp_path, CHAIN, {"a.py": "def f():\n    return 2\n"}), base=None)
    assert evidence["callers"] == _module("change").callers_of(evidence["tree"], evidence["files"])


def test_every_shown_use_comes_before_any_line_the_cut_may_take(tmp_path: Path) -> None:
    """Measured over 328 commits: the uses text ran past the guidelines' cut in 59, where today's calls did in 23, and
    the cut, from the end, took a later definition's calls shown with their code. Every definition's shown uses come
    first, then the lines that name a use by its file and line alone, so the cut takes those first."""
    two = "def f():\n    return {}\n\n\ndef g():\n    return {}\n"
    before = {
        "a.py": two.format(1, 1),
        "b.py": "from a import f, g\n\n\ndef h():\n    return f() + g()\n",
        "tests/test_a.py": "from a import f, g\n\n\ndef test_f():\n    assert f() == g()\n",
    }
    text = _callers(branched(tmp_path, before, {"a.py": two.format(2, 2)}))
    lines = text.splitlines()
    shown = [n for n, line in enumerate(lines) if line.startswith("- `") and line.endswith(":")]
    extra = [
        n for n, line in enumerate(lines) if line.startswith(("- tests that reach", "- one step further", "- 1 more"))
    ]
    assert len(shown) >= 2 and extra, text
    assert max(shown) < min(extra), text


def test_two_calls_on_one_line_show_the_line_once(tmp_path: Path) -> None:
    """codegraph 0.5.0 keeps each call's arguments, so two calls of one function on a line, `f(1) + f(x=2)`, are two
    records, and the line was shown twice."""
    before = {
        "lib.py": "def f(x=0):\n    return x\n",
        "user.py": "from lib import f\n\n\ndef a():\n    return f(1) + f(x=2)\n",
    }
    text = _callers(branched(tmp_path, before, {"lib.py": "def f(x=0):\n    return x * 2\n"}))
    assert text.count("calls `f()` from `lib.py`") == 1, text


def test_a_call_that_may_run_an_override_says_it_may(tmp_path: Path) -> None:
    """codegraph 0.5.0 lists a call through `self` under each method overriding the one it reaches, as a subclass's
    object may run it: such a call may run the changed override, and never surely does."""
    shapes = (
        "class Shape:\n    def area(self):\n        return 0\n\n    def show(self):\n        return self.area()\n\n\n"
    )
    square = "class Square(Shape):\n    def area(self):\n        return {}\n"
    text = _callers(
        branched(tmp_path, {"shapes.py": shapes + square.format(1)}, {"shapes.py": shapes + square.format(4)})
    )
    assert "- `shapes.py` may call `Square.area()` from `shapes.py`:" in text, text
    assert "   6 |         return self.area()" in text, text


def test_a_call_the_change_left_alone_that_no_longer_fits_is_named(tmp_path: Path, cli) -> None:
    """codegraph 0.5.0 reads each definition's parameters: a call that gives a changed function too few arguments,
    too many, or a keyword it no longer takes, raises TypeError where it runs."""
    use = "from lib import f\n\n\ndef g():\n    return f(1, key=2)\n\n\ndef h():\n    return f(1)\n"
    before = {"lib.py": "def f(a, key=0):\n    return a\n", "user.py": use}
    repo = branched(tmp_path, before, {"lib.py": "def f(a, b, *, flag=0):\n    return a + b\n"})
    code, report = _checked(cli, repo)
    assert code == 1
    assert _found(report) == [
        ("user.py", 5, "broken-uses: this call gives `f` of `lib.py` the keyword `key`, which it does not take"),
        ("user.py", 9, "broken-uses: this call gives `f` of `lib.py` no value for its parameter `b`"),
    ], report["findings"]


def test_an_import_of_a_name_its_module_never_defined_is_named_unless_a_try_guards_it(tmp_path: Path, cli) -> None:
    """codegraph 0.5.0 reads an import of a name a plain module binds no way as missing: it raises ImportError when
    the module is imported, before any use of it runs. A `try` that catches ImportError runs its fallback instead."""
    guarded = "try:\n    from lib import gone\nexcept ImportError:\n    gone = None\n"
    before = {"lib.py": "def a():\n    return 1\n", "app.py": "from lib import a\n", "safe.py": "X = 1\n"}
    repo = branched(tmp_path, before, {"app.py": "from lib import a, gone\n", "safe.py": "X = 1\n" + guarded})
    code, report = _checked(cli, repo)
    assert code == 1
    assert _found(report) == [("app.py", 1, "broken-uses: this import names `gone`, which `lib.py` does not define")]


def test_a_read_of_a_changed_property_is_said_to_read_it(tmp_path: Path) -> None:
    """codegraph 0.5.0 lists each read of a property as a caller of its getter, as reading it runs the getter: the
    line reads the property, and calls nothing by its name."""
    box = "class Box:\n    @property\n    def size(self):\n        return {}\n\n"
    box += "    def total(self):\n        return self.size + 1\n"
    text = _callers(branched(tmp_path, {"box.py": box.format(1)}, {"box.py": box.format(2)}))
    assert "- `box.py` reads `Box.size` from `box.py`:" in text, text
    assert "   7 |         return self.size + 1" in text, text


def test_a_use_through_an_object_codegraph_follows_to_its_class_is_shown(tmp_path: Path) -> None:
    """Measured over 308 commits: codegraph 0.5.0 held every call the reviewer's own reading found, and of the uses
    through an object that only it found, which were hidden, every one sampled was real. A parameter's declared class
    and a function's return are followed, and a property read so is shown."""
    box = (
        "class Box:\n    @property\n    def size(self):\n        return {}\n\n\ndef make() -> Box:\n    return Box()\n"
    )
    use = "from box import Box, make\n\n\ndef total(box: Box):\n    return box.size + 1\n\n\nX = make().size\n"
    text = _callers(branched(tmp_path, {"box.py": box.format(1), "use.py": use}, {"box.py": box.format(2)}))
    assert "- `use.py` reads `Box.size` from `box.py`:" in text, text
    assert "   5 |     return box.size + 1" in text and "   8 | X = make().size" in text, text


def test_a_call_through_a_type_hint_naming_two_classes_is_said_once_and_may_run_it(tmp_path: Path) -> None:
    """Read by a simplify pass: a call through a type hint naming two classes read as a sure call, and twice where two
    calls share its line."""
    billing = "class Billing:\n    def charge(self, x):\n        return {}\n\n\n"
    billing += "class Card:\n    def charge(self, x):\n        return x\n"
    use = "from billing import Billing, Card\n\n\ndef pay(bill: Billing | Card):\n"
    use += "    return bill.charge(1) + bill.charge(2)\n"
    text = _callers(
        branched(tmp_path, {"billing.py": billing.format("x"), "use.py": use}, {"billing.py": billing.format(0)})
    )
    assert text.count("- `use.py` may call `Billing.charge()` from `billing.py`:") == 1, text
    assert "calls `Billing.charge()`" not in text, text


def test_a_call_through_a_type_hint_naming_a_class_that_answers_any_name_is_no_call_of_the_other_s_method(
    tmp_path: Path,
) -> None:
    """codegraph's golden case: `Lazy` answers any name through `__getattr__`, so `x.go()` may run what it returns
    and never surely `A.go`, and codegraph lists no caller of `A.go` there."""
    lib = "class A:\n    def go(self):\n        return {}\n\n\nclass Lazy:\n    def __getattr__(self, name):\n"
    lib += "        return lambda: 'lazy'\n"
    use = "from lib import A, Lazy\n\n\ndef f(x: A | Lazy):\n    return x.go()\n"
    text = _callers(branched(tmp_path, {"lib.py": lib.format(1), "use.py": use}, {"lib.py": lib.format(2)}))
    assert "use.py" not in text, text


def test_a_class_method_s_call_of_cls_may_create_a_subclass(tmp_path: Path) -> None:
    """Read by a simplify pass: `cls()` in `Base.make` runs `Sub.__init__` only where `Sub.make()` was called, and it
    read as a sure creation of `Sub`."""
    base = "class Base:\n    def __init__(self):\n        self.n = 0\n\n"
    base += "    @classmethod\n    def make(cls):\n        return cls()\n"
    sub = "\n\nclass Sub(Base):\n    def __init__(self):\n        self.n = {}\n"
    text = _callers(branched(tmp_path, {"shapes.py": base + sub.format(1)}, {"shapes.py": base + sub.format(2)}))
    assert "- `shapes.py` may create `Sub` from `shapes.py`:" in text, text


def test_an_added_call_on_an_object_a_function_declares_it_returns_shows_the_method_it_runs(tmp_path: Path) -> None:
    """The reviewer's own reading follows no call's return: measured over 308 commits, the map's calls showed 136
    definitions more in 71 of them, this shape among them."""
    lib = "class Repo:\n    def save(self):\n        return None\n\n\ndef open_repo() -> Repo:\n    return Repo()\n"
    use = "from lib import open_repo\n\n\ndef run():\n    return {}\n"
    repo = branched(tmp_path, {"lib.py": lib, "use.py": use.format(1)}, {"use.py": use.format("open_repo().save()")})
    callees = _evidence(repo)["callees"]
    assert "- `use.py` calls `Repo.save()`, defined in `lib.py`:" in callees, callees
    assert "   3 |         return None" in callees, callees


def test_an_added_read_of_a_property_shows_its_getter(tmp_path: Path) -> None:
    box = "class Box:\n    @property\n    def size(self):\n        return None\n"
    use = "from box import Box\n\n\ndef grow(box: Box):\n    return {}\n"
    repo = branched(tmp_path, {"box.py": box, "use.py": use.format(1)}, {"use.py": use.format("box.size + 1")})
    callees = _evidence(repo)["callees"]
    assert "- `use.py` reads `Box.size`, defined in `box.py`:" in callees, callees


def test_an_added_read_through_a_type_hint_naming_two_classes_may_read_each_getter(tmp_path: Path) -> None:
    """Read by a simplify pass: the read was said to read each class's property surely, where the callers say it may."""
    box = "class Box:\n    @property\n    def size(self):\n        return None\n\n\n"
    box += "class Bag:\n    @property\n    def size(self):\n        return 0\n"
    use = "from box import Bag, Box\n\n\ndef grow(box: Box | Bag):\n    return {}\n"
    repo = branched(tmp_path, {"box.py": box, "use.py": use.format(1)}, {"use.py": use.format("box.size + 1")})
    callees = _evidence(repo)["callees"]
    assert "- `use.py` may read `Box.size`, defined in `box.py`:" in callees, callees
    assert "- `use.py` may read `Bag.size`, defined in `box.py`:" in callees, callees


def test_a_parameter_named_as_a_module_another_function_imports_is_never_followed(tmp_path: Path) -> None:
    """Measured on a real test file: `audit` in `_invoke` is its own parameter, which the reviewer's own reading took
    for the module `_patched` imports, and showed `audit_command` as a definition the call runs."""
    lib = "def audit_command(**kwargs):\n    return kwargs\n"
    use = "def _patched():\n    import audit\n\n    return audit\n\n\ndef _invoke(audit, **kwargs):\n    return {}\n"
    repo = branched(
        tmp_path, {"audit.py": lib, "use.py": use.format(1)}, {"use.py": use.format("audit.audit_command(**kwargs)")}
    )
    assert "audit_command" not in _evidence(repo)["callees"]


def test_the_callees_are_read_as_before_where_the_map_cannot_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A query of the map that raises is read as a failed build is: the reviewer's own reading answers."""
    lib = "def helper():\n    return None\n"
    use = "from lib import helper\n\n\ndef run():\n    return {}\n"
    repo = branched(tmp_path, {"lib.py": lib, "use.py": use.format(1)}, {"use.py": use.format("helper()")})

    def broken(*_: object) -> list:
        raise RuntimeError("codegraph failed")

    monkeypatch.setattr(_module("codemap"), "_calls", broken)
    evidence = _evidence(repo)
    assert evidence["callees"] == _module("change").callees_of(evidence["tree"], evidence["files"])
    assert "- `use.py` calls `helper()`, defined in `lib.py`:" in evidence["callees"]


def test_a_guard_catching_module_not_found_alone_leaves_an_import_of_a_missing_name_named(tmp_path: Path, cli) -> None:
    """Read by review, and run: Python raises ImportError for a name a module lacks, never ModuleNotFoundError, so
    such a guard does not catch it and the import still fails."""
    guard = "try:\n    from lib import {0}\nexcept ModuleNotFoundError:\n    {0} = None\n"
    before = {"lib.py": "def a():\n    return 1\n", "old.py": guard.format("a"), "safe.py": "X = 1\n"}
    after = {"lib.py": "def b():\n    return 1\n", "safe.py": "X = 1\n" + guard.format("gone")}
    found = _found(_checked(cli, branched(tmp_path, before, after))[1])
    assert sorted((file, line) for file, line, _title in found) == [("old.py", 2), ("safe.py", 3)], found


def test_an_added_decorator_call_shows_the_function_it_calls(tmp_path: Path) -> None:
    """Read by review: codegraph records `@retry(3)` as a decorator, not a call, and the map's calls lost it."""
    lib = "def retry(times):\n    def wrap(f):\n        return f\n\n    return wrap\n"
    use = "from lib import retry\n\n\n{}def run():\n    return 1\n"
    repo = branched(tmp_path, {"lib.py": lib, "use.py": use.format("")}, {"use.py": use.format("@retry(3)\n")})
    callees = _evidence(repo)["callees"]
    assert "- `use.py` calls `retry()`, defined in `lib.py`:" in callees, callees


def test_an_added_reference_to_a_plain_method_is_no_read_of_a_getter(tmp_path: Path) -> None:
    """Read by review: a method passed on, which the line never runs, was said to be read as a property is."""
    lib = "class Billing:\n    def charge(self, x):\n        return x\n"
    use = "from lib import Billing\n\n\ndef run(b: Billing):\n    return {}\n"
    repo = branched(
        tmp_path, {"lib.py": lib, "use.py": use.format(1)}, {"use.py": use.format("list(map(b.charge, [1]))")}
    )
    callees = _evidence(repo)["callees"]
    assert "Billing.charge" not in callees, callees


def test_a_definition_one_added_line_surely_calls_is_said_to_be_called_where_another_only_may(tmp_path: Path) -> None:
    """Read by review: the first line's `may call` was kept, though a later added line calls it surely."""
    billing = "class Billing:\n    def charge(self, x):\n        return x\n\n\n"
    billing += "class Card:\n    def charge(self, x):\n        return x\n"
    use = "from billing import Billing, Card\n\n\ndef pay(bill: Billing | Card):\n"
    body = "    a = bill.charge(1)\n    b = Billing().charge(2)\n    return a + b\n"
    repo = branched(tmp_path, {"billing.py": billing, "use.py": use + "    return 0\n"}, {"use.py": use + body})
    callees = _evidence(repo)["callees"]
    assert "- `use.py` calls `Billing.charge()`, defined in `billing.py`:" in callees, callees
    assert "may call `Billing.charge()`" not in callees, callees


def test_a_module_many_added_calls_reach_is_read_for_its_definitions_once(tmp_path: Path, monkeypatch) -> None:
    """Read by review, and measured: each call's definition was found by a walk of its whole module, 19.6 s for
    8,000 calls into 4,000 functions."""
    lib = "".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(20))
    use = "from lib import " + ", ".join(f"f{i}" for i in range(20)) + "\n\n\ndef run():\n"
    calls = "".join(f"    f{i}()\n" for i in range(20))
    repo = branched(
        tmp_path, {"lib.py": lib, "use.py": use + "    return 0\n"}, {"use.py": use + calls + "    return 0\n"}
    )
    change, read = _module("change"), []
    real = change._module_of
    monkeypatch.setattr(change, "_module_of", lambda tree, path: read.append(path) or real(tree, path))
    _evidence(repo)
    assert read.count("lib.py") <= 1, read


def test_a_guard_catching_module_not_found_leaves_an_import_from_a_removed_module_alone(tmp_path: Path, cli) -> None:
    """Read by review, and run: `from pkg.mod import name` raises ModuleNotFoundError where the change removed
    `pkg/mod.py`, which such a guard catches. The same import with no guard stays named."""
    guard = "try:\n    from pkg.mod import name\nexcept ModuleNotFoundError:\n    name = None\n"
    before = {
        "pkg/__init__.py": "",
        "pkg/mod.py": "def name():\n    return 1\n",
        "app.py": guard,
        "plain.py": "from pkg.mod import name\n",
    }
    repo = branched(tmp_path, before, {"pkg/other.py": "X = 1\n"})
    _git_in(repo, "rm", "-q", "pkg/mod.py")
    _git_in(repo, "commit", "-qm", "remove")
    found = _found(_checked(cli, repo)[1])
    assert [(file, line) for file, line, _title in found] == [("plain.py", 1)], found


def test_a_call_expected_to_raise_type_error_is_no_broken_use(tmp_path: Path, cli) -> None:
    """Read by review, and run: a test that checks a call raises TypeError was named a major break, and so was a call
    in a `try` whose `except` catches it, where the fallback runs. A call outside both stays named."""
    head = "import pytest\n\nfrom lib import g\n"
    added = (
        "\n\ndef test_g():\n    with pytest.raises(TypeError):\n        g(1, 2)\n"
        "\n\ndef test_h():\n    try:\n        g(1, 2)\n    except TypeError:\n        pass\n"
        "\n\ndef test_i():\n    g(1, 2)\n"
    )
    before = {"lib.py": "def g(a):\n    return a\n", "tests/test_g.py": head}
    found = _found(_checked(cli, branched(tmp_path, before, {"tests/test_g.py": head + added}))[1])
    assert [(file, line) for file, line, _title in found] == [("tests/test_g.py", 19)], found


def test_a_source_line_that_may_call_a_definition_is_kept_over_a_test_that_surely_calls_it(tmp_path: Path) -> None:
    """Read by review: a test's sure call took the place of the source's line, which correctness and security judge."""
    billing = "class Billing:\n    def charge(self, x):\n        return x\n\n\n"
    billing += "class Card:\n    def charge(self, x):\n        return x\n"
    use = "from billing import Billing, Card\n\n\ndef pay(bill: Billing | Card):\n"
    test = "from billing import Billing\n\n\ndef test_pay():\n"
    before = {"billing.py": billing, "use.py": use + "    return 0\n", "tests/test_pay.py": test + "    assert True\n"}
    after = {
        "use.py": use + "    return bill.charge(1)\n",
        "tests/test_pay.py": test + "    assert Billing().charge(2)\n",
    }
    callees = _evidence(branched(tmp_path, before, after))["callees"]
    assert "- `use.py` may call `Billing.charge()`, defined in `billing.py`:" in callees, callees


def test_a_use_one_step_further_says_it_reads_a_property(tmp_path: Path) -> None:
    """Read by review: a read of a property that calls the changed function was said to call the property."""
    acct = (
        "def fee():\n    return {}\n\n\nclass Account:\n    @property\n    def balance(self):\n        return fee()\n"
    )
    report = "from acct import Account\n\n\ndef render(acct: Account):\n    return acct.balance\n"
    text = _callers(branched(tmp_path, {"acct.py": acct.format(1), "report.py": report}, {"acct.py": acct.format(2)}))
    assert "in `render` reads `Account.balance`" in text, text


def test_a_call_that_cannot_fit_stays_named_unless_a_test_expects_it_to_raise(tmp_path: Path, cli) -> None:
    """Read by review, and run: every line of a `try` catching Exception was left alone, in source too, where the
    `except` hides the TypeError, and every line of a `pytest.raises(TypeError)` block, a broken setup call among them.
    The call a test expects to raise is the block's last statement."""
    head = "import pytest\n\nfrom lib import g\n"
    test = head + "\n\ndef test_g():\n    with pytest.raises(TypeError):\n        x = g(1, 2)\n        g(x, 3)\n"
    app = "from lib import g\n\n\ndef run():\n    try:\n        return g(1, 2)\n"
    app += "    except Exception:\n        return None\n"
    app += "\n\ndef walk():\n    try:\n        return g(3, 4)\n    except TypeError:\n        return None\n"
    before = {"lib.py": "def g(a):\n    return a\n", "tests/test_g.py": head, "app.py": "X = 1\n"}
    found = _found(_checked(cli, branched(tmp_path, before, {"tests/test_g.py": test, "app.py": app}))[1])
    assert [(file, line) for file, line, _title in found] == [("app.py", 6), ("app.py", 13), ("tests/test_g.py", 8)], (
        found
    )


def test_a_call_a_test_expects_to_raise_type_error_in_any_spelling_is_no_broken_use(tmp_path: Path, cli) -> None:
    """Read by review: `assertRaisesRegex`, its older `assertRaisesRegexp`, pytest's `expected_exception` keyword and
    `RaisesExc` ask for TypeError too, and so does `assertRaises` given the call in a lambda."""
    head = "import unittest\n\nimport pytest\n\nfrom lib import g\n"
    added = "\n\nclass T(unittest.TestCase):\n    def test_g(self):\n"
    added += "        with self.assertRaisesRegex(TypeError, 'one'):\n            g(1, 2)\n"
    added += "        with self.assertRaisesRegexp(TypeError, 'one'):\n            g(1, 2)\n"
    added += "        self.assertRaises(TypeError, lambda: g(1, 2))\n"
    added += "\n\ndef test_h():\n    with pytest.raises(expected_exception=TypeError):\n        g(1, 2)\n"
    added += "    with pytest.RaisesExc(TypeError):\n        g(1, 2)\n"
    before = {"lib.py": "def g(a):\n    return a\n", "tests/test_g.py": head}
    assert _found(_checked(cli, branched(tmp_path, before, {"tests/test_g.py": head + added}))[1]) == []


@pytest.mark.parametrize("package", ["def name():\n    return 1\n", "from pkg.sub import name\n"])
def test_a_guard_catching_module_not_found_leaves_an_import_from_a_package_left_without_its_init_named(
    tmp_path: Path, cli, package: str
) -> None:
    """Read by review, and run: with `pkg/__init__.py` removed and `pkg/sub.py` kept, `pkg` is a namespace package,
    and `from pkg import name` raises ImportError, which such a guard does not catch. So it is where the package's file
    only passed the name on, a break codegraph 0.5.7 names by the module that went, not by the definition. `import pkg`
    raises nothing there, and stays left alone."""
    guard = "try:\n    from pkg import name\nexcept ModuleNotFoundError:\n    name = None\n"
    whole = "try:\n    import pkg\nexcept ModuleNotFoundError:\n    pkg = None\n"
    sub = "def name():\n    return {}\n"
    before = {"pkg/__init__.py": package, "pkg/sub.py": sub.format(1), "app.py": guard, "whole.py": whole}
    repo = branched(tmp_path, before, {"pkg/sub.py": sub.format(2)})
    _git_in(repo, "rm", "-q", "pkg/__init__.py")
    _git_in(repo, "commit", "-qm", "remove")
    found = _found(_checked(cli, repo)[1])
    assert [(file, line) for file, line, _title in found] == [("app.py", 2)], found


@pytest.mark.parametrize(("was", "now"), [("pkg.py", "pkg/__init__.py"), ("pkg/__init__.py", "pkg.py")])
def test_a_name_a_module_lost_as_it_turned_into_a_package_or_back_is_named_where_it_is_imported(
    tmp_path: Path, cli, was: str, now: str
) -> None:
    """To Python `pkg.py` and `pkg/__init__.py` are one module, so an import of a name it lost raises ImportError,
    which `except ModuleNotFoundError` does not catch, and so does one behind a file that passes the name on."""
    before = {
        was: "def name():\n    return 1\n",
        "app.py": "try:\n    from pkg import name\nexcept ModuleNotFoundError:\n    name = None\n",
        "far.py": "from mid import name\n",
        "mid.py": "from pkg import name\n",
    }
    repo = branched(tmp_path, before, {now: "LIMIT = 1\n"})
    _git_in(repo, "rm", "-q", was)
    _git_in(repo, "commit", "-qm", "turn")
    found = _found(_checked(cli, repo)[1])
    assert [(file, line) for file, line, _title in found] == [("app.py", 2), ("far.py", 1), ("mid.py", 1)], found


def test_a_guard_around_two_imports_on_one_line_is_read_for_each(tmp_path: Path, cli) -> None:
    """Read by review, and run: the first import raises ImportError, which `except ModuleNotFoundError` does not
    catch, and the second's guarded error hid it."""
    guard = "try:\n    from pkg.other import keep; from pkg.mod import name\n"
    guard += "except ModuleNotFoundError:\n    name = keep = None\n"
    before = {
        "pkg/__init__.py": "",
        "pkg/mod.py": "def name():\n    return 1\n",
        "pkg/other.py": "def keep():\n    return 1\n",
        "app.py": guard,
    }
    repo = branched(tmp_path, before, {"pkg/other.py": "def kept():\n    return 1\n"})
    _git_in(repo, "rm", "-q", "pkg/mod.py")
    _git_in(repo, "commit", "-qm", "remove")
    found = _found(_checked(cli, repo)[1])
    assert [(file, line) for file, line, _title in found] == [("app.py", 2)], found


def test_a_call_a_test_expects_to_raise_before_it_fails_is_no_broken_use(tmp_path: Path, cli) -> None:
    """Read by review, and run: unittest's `try: call; self.fail()`, `except TypeError`, was named a major break, the
    `fail` being the block's last statement."""
    head = "import unittest\n\nfrom lib import g\n"
    added = "\n\nclass T(unittest.TestCase):\n    def test_g(self):\n        try:\n            g(1, 2)\n"
    added += "            self.fail('no TypeError')\n        except TypeError:\n            pass\n"
    before = {"lib.py": "def g(a):\n    return a\n", "tests/test_g.py": head}
    assert _found(_checked(cli, branched(tmp_path, before, {"tests/test_g.py": head + added}))[1]) == []


def test_a_method_named_fail_is_the_call_a_test_expects_to_raise(tmp_path: Path, cli) -> None:
    """Read by review: `job.fail()` was read as failing the test and skipped, so the broken setup call above it was
    left alone. Only `self.fail`, `pytest.fail`, `assert False` and `raise AssertionError` fail the test."""
    head = "import pytest\n\nfrom lib import g\n"
    added = "\n\ndef test_g():\n    with pytest.raises(TypeError):\n        job = g(1, 2)\n        job.fail()\n"
    before = {"lib.py": "def g(a):\n    return a\n", "tests/test_g.py": head}
    found = _found(_checked(cli, branched(tmp_path, before, {"tests/test_g.py": head + added}))[1])
    assert [(file, line) for file, line, _title in found] == [("tests/test_g.py", 8)], found


def test_a_source_file_expects_no_type_error(tmp_path: Path, cli) -> None:
    """Read by review: a source's call of a helper named `raises`, given TypeError and a lambda, hid a broken call."""
    app = "from lib import g\n\n\ndef run(helper):\n    return helper.raises(TypeError, lambda: g(1, 2))\n"
    before = {"lib.py": "def g(a):\n    return a\n", "app.py": "X = 1\n"}
    found = _found(_checked(cli, branched(tmp_path, before, {"app.py": app}))[1])
    assert [(file, line) for file, line, _title in found] == [("app.py", 5)], found


def test_a_renamed_method_is_named_through_an_object_whose_class_codegraph_reads_from_its_source(
    tmp_path: Path, cli
) -> None:
    """codegraph 0.5.2 reads an object's class from a module function's or a fixture's undeclared return, a part of a
    tuple and `Annotated`: a call there of a method the change renamed was named nowhere before it."""
    lib = "class Repo:\n    def {}(self, uid):\n        return uid\n\n\ndef make_repo():\n    return Repo()\n"
    app = (
        "from typing import Annotated\n\nfrom lib import Repo, make_repo\n\n\n"
        "def run(given: Annotated[Repo, 'dependency']):\n    repo = make_repo()\n    first, second = Repo(), 2\n"
        "    repo.get_user(1)\n    first.get_user(second)\n    return given.get_user(3)\n"
    )
    conftest = "import pytest\n\nfrom lib import Repo\n\n\n@pytest.fixture\ndef repo():\n    return Repo()\n"
    before = {
        "lib.py": lib.format("get_user"),
        "app.py": app,
        "tests/conftest.py": conftest,
        "tests/test_repo.py": "def test_get(repo):\n    assert repo.get_user(1) == 1\n",
    }
    found = _found(_checked(cli, branched(tmp_path, before, {"lib.py": lib.format("fetch_user")}))[1])
    assert [(file, line) for file, line, _title in found] == [
        ("app.py", 9),
        ("app.py", 10),
        ("app.py", 11),
        ("tests/test_repo.py", 2),
    ], found


def test_a_long_chain_of_calls_in_one_file_leaves_the_code_map_whole(tmp_path: Path, cli) -> None:
    """Before codegraph 0.5.4, a function that set `cfg = replace(cfg, a=1)` many times over passed Python's recursion
    limit, and the whole map was lost with that one file: a use the change broke elsewhere was named nowhere."""
    lib, app = "def {}():\n    return 1\n", "from lib import get_user\n\n\ndef show():\n    return get_user()\n"
    chain = "import dataclasses\n\n\n@dataclasses.dataclass\nclass Cfg:\n    a: int = 0\n\n\n"
    chain += (
        "def build():\n    cfg = Cfg()\n" + "    cfg = dataclasses.replace(cfg, a=1)\n" * 1_000 + "    return cfg\n"
    )
    before = {"lib.py": lib.format("get_user"), "app.py": app, "chain.py": chain}
    outcome = _checked(cli, branched(tmp_path, before, {"lib.py": lib.format("fetch_user")}))
    assert "app.py" in {file for file, _line, _title in _found(outcome[1])}, outcome


def test_a_call_through_a_type_alias_or_a_returned_class_is_read_as_a_call_of_the_class(tmp_path: Path, cli) -> None:
    """codegraph 0.5.3 reads `Alias = Repo` and a function's undeclared return of the class as the class: a call of
    either that no longer fits what the change made `__init__` take was named nowhere before it, nor shown as a use."""
    models = "class Repo:\n    def __init__(self{}):\n        self.n = 0\n\n\nAlias = Repo\n"
    models += "\n\ndef kind():\n    return Repo\n"
    use = "from models import Alias, kind\n\nK = kind()\n\n\ndef make():\n    return Alias()\n"
    use += "\n\ndef other():\n    return K()\n"
    repo = branched(tmp_path, {"models.py": models.format(""), "use.py": use}, {"models.py": models.format(", n")})
    found = _found(_checked(cli, repo)[1])
    assert [(file, line) for file, line, _title in found] == [("use.py", 7), ("use.py", 11)], found
    assert "- `use.py` creates `Repo` from `models.py`:" in _callers(repo)


def test_a_call_through_a_fixture_declared_a_module_is_read_as_a_call_of_the_module_s_function(
    tmp_path: Path, cli
) -> None:
    """codegraph 0.5.5 reads a fixture declared `-> ModuleType` as the module it imports: before it, a test's call
    through one that no longer fits its function was named nowhere, nor shown as a use."""
    conftest = "import importlib\nfrom types import ModuleType\n\nimport pytest\n\n\n@pytest.fixture\n"
    conftest += 'def app() -> ModuleType:\n    return importlib.import_module("app")\n'
    test = "from types import ModuleType\n\n\ndef test_run(app: ModuleType):\n    assert app.run() == 1\n"
    code = "def run({}):\n    return 1\n"
    before = {"app.py": code.format(""), "tests/conftest.py": conftest, "tests/test_app.py": test}
    repo = branched(tmp_path, before, {"app.py": code.format("n")})
    found = _found(_checked(cli, repo)[1])
    assert [(file, line) for file, line, _title in found] == [("tests/test_app.py", 5)], found
    assert "- `tests/test_app.py` calls `run()` from `app.py`:" in _callers(repo)


def test_a_with_is_read_as_the_two_calls_it_makes(tmp_path: Path, cli) -> None:
    """codegraph 0.5.6 reads `with Client():` as a call of its `__enter__` and of its `__exit__`: before it, no
    guideline was shown the `with` of a method the change edited, and one the change removed was named by `radius-types`
    alone."""
    client = "class Client:\n    def __enter__(self):\n        return self\n{}"
    leave = "\n    def __exit__(self, *exc):\n        return {}\n"
    use = "from client import Client\n\n\ndef run():\n    with Client():\n        return 1\n"
    before = {"client.py": client.format(leave.format(None)), "app.py": use}
    repo = branched(tmp_path, before, {"client.py": client.format(leave.format(True))})
    assert "- `app.py` calls `Client.__exit__()` from `client.py`:" in _callers(repo)
    _committed(repo, "client.py", client.format(""))
    gone = "broken-uses: this line calls `Client.__exit__` of `client.py`, which the change removed"
    assert _found(_checked(cli, repo)[1]) == [("app.py", 5, gone)]


def test_a_name_asked_for_with_an_answer_where_it_is_missing_is_no_broken_use(tmp_path: Path, cli) -> None:
    """Read by review, and run: once `old` is gone, `hasattr` answers False and `getattr` with a default gives it, where
    each was said to fail; `getattr` with none raises AttributeError. codegraph 0.5.6 reads them so."""
    app = "import lib\n\nHELD = hasattr(lib, 'old')\nELSE = getattr(lib, 'old', None)\nSURE = getattr(lib, 'old')\n"
    repo = branched(tmp_path, {"lib.py": "def old():\n    return 1\n", "app.py": app}, {"lib.py": "X = 1\n"})
    found = _found(_checked(cli, repo)[1])
    assert [(file, line) for file, line, _title in found] == [("app.py", 5)], found


def test_a_break_in_an_import_over_several_lines_is_one_finding_on_its_name_s_line(tmp_path: Path, cli) -> None:
    """codegraph 0.5.6 puts each name of an import on its own line, where `callers` and `radius-types` name it: before
    it, `broken-uses` named the statement's first line, and one break stood in the report twice."""
    before = {"lib.py": "KEPT = 1\nOLD = 2\n", "app.py": "from lib import (\n    KEPT,\n    OLD,\n)\n\nX = KEPT\n"}
    _code, whole = reviewed(cli, branched(tmp_path, before, {"lib.py": "KEPT = 1\n"}))
    assert [(f["file"], f["line"]) for f in whole["findings"]] == [("app.py", 3)], whole["findings"]
    named = {f["check"] for f in [*whole["findings"], *whole["folded"]]}
    assert named == {"rule.broken-uses", "rule.callers", "rule.radius-types"}, whole["folded"]


def test_an_import_behind_a_broken_one_is_named_too(tmp_path: Path, cli) -> None:
    """codegraph 0.5.7 follows a name through each module that only passes it on: `from mid import old` fails where the
    import of `old` in `mid.py` does, and that one alone was named. Behind a fallback, nothing fails."""
    before = {
        "base.py": "def old():\n    return 1\n",
        "mid.py": "from base import old\n",
        "app.py": "from mid import old\n",
        "safe.py": "try:\n    from base import old\nexcept ImportError:\n    old = None\n",
        "user.py": "from safe import old\n",
    }
    found = _found(_checked(cli, branched(tmp_path, before, {"base.py": "X = 1\n"}))[1])
    assert [(file, line) for file, line, _title in found] == [("app.py", 1), ("mid.py", 1)], found


def test_a_name_only_a_handler_binds_is_none_to_import_or_to_patch(tmp_path: Path, cli) -> None:
    """Found by us, and read so from codegraph 0.5.8 on: Python deletes an exception's name as its handler ends. A test
    that patches `lib.old` fails where `lib.py` lost `old` and binds the name by an `except … as old:` alone. So does
    `from front import old` where `front.py` falls back to such a module. Neither was named; the import `front.py`
    guards is left alone, as any guarded one."""
    handler = "try:\n    raise ValueError\nexcept ValueError as old:\n    pass\n"
    before = {
        "core.py": "def old():\n    return 1\n",
        "lib.py": "def old():\n    return 1\n",
        "kept.py": handler,
        "front.py": "try:\n    from core import old\nexcept ImportError:\n    from kept import old\n",
        "use.py": "from front import old\n",
        "test_lib.py": "import lib\n\n\ndef test_old(monkeypatch):\n    monkeypatch.setattr(lib, 'old', 1)\n",
    }
    found = _found(_checked(cli, branched(tmp_path, before, {"core.py": "X = 1\n", "lib.py": handler}))[1])
    assert [(file, line) for file, line, _title in found] == [("test_lib.py", 5), ("use.py", 1)], found


def test_a_removed_member_its_object_s_class_may_still_answer_is_left_alone(tmp_path: Path, cli) -> None:
    """Found by us, and read so from codegraph 0.5.9 on: Python asks a class's `__getattr__`, or a base's, for a name an
    object lacks, so `user.name` runs once the property is gone. werkzeug put one in place of its properties, and 27
    uses that ran were named, measured. Python never asks it for a name read through the class or `super()`, so each of
    those still fails, and is named. From 0.5.10 on, a patch of the class under an import's other name is named too, and
    an object that goes by the class's own name is left alone, as any other object."""
    user = "class Late:\n    def __getattr__(self, name):\n        return 'ada'\n\n\nclass User(Late):\n"
    removed = "    @property\n    def name(self):\n        return 'ada'\n\n    def old(self):\n        return 1\n"
    before = {
        "user.py": user + removed,
        "app.py": "from user import User\n\n\ndef run(user: User):\n    return user.name\n",
        "raw.py": "from user import User\n\n\ndef run():\n    return User.old(User())\n",
        "sub.py": "from user import User\n\n\nclass Sub(User):\n    def go(self):\n        return super().old()\n",
        "held.py": "from user import User\n\n\nclass Page:\n    def __init__(self):\n        self.User = User()\n\n"
        "    def go(self):\n        return self.User.old()\n",
        "test_user.py": "from user import User as U\n\n\ndef test_old(monkeypatch):\n"
        "    monkeypatch.setattr(U, 'old', 1)\n",
    }
    repo = branched(tmp_path, before, {"user.py": user + "    pass\n"})
    found = _found(_checked(cli, repo)[1])
    named = [(file, line) for file, line, _title in found]
    assert named == [("raw.py", 5), ("sub.py", 6), ("test_user.py", 5)], found


def test_a_use_through_a_module_that_no_longer_imports_the_name_is_named(tmp_path: Path, cli) -> None:
    """Read so from codegraph 0.5.10 on: `mid.old` raises AttributeError once `mid.py` drops its import of `old`, though
    `base.py` still defines it. Measured on a commit of pip: a test patched such a name, and no rule named it. Known
    limits, each run and named in the guide: a use under `hasattr(mid, "old")` never runs then, and one of a name that a
    loop at the module's top binds again works, yet both are named."""
    before = {
        "base.py": "def old():\n    return 1\n\n\ndef kept():\n    return 2\n",
        "mid.py": "from base import kept, old\n",
        "loop.py": "from base import old\n",
        "app.py": "import mid\n\n\ndef run():\n    return mid.kept() + mid.old()\n",
        "test_text.py": "from unittest import mock\n\n\n@mock.patch('mid.old')\ndef test_old(old):\n    assert old\n",
        "test_mid.py": "import mid\n\n\ndef test_old(monkeypatch):\n    monkeypatch.setattr(mid, 'old', 1)\n",
        "asked.py": "import mid\n\n\ndef run():\n    if hasattr(mid, 'old'):\n        return mid.old()\n",
        "again.py": "import loop\n\n\ndef run():\n    return loop.old()\n",
    }
    loop = "import base\n\nfor old in [base.old]:\n    pass\n"
    found = _found(_checked(cli, branched(tmp_path, before, {"mid.py": "from base import kept\n", "loop.py": loop}))[1])
    fails, limits = {("app.py", 5), ("test_mid.py", 5), ("test_text.py", 4)}, {("again.py", 5), ("asked.py", 6)}
    assert {(file, line) for file, line, _title in found} == fails | limits, found


def test_a_method_object_itself_answers_is_left_alone_once_its_class_drops_it(tmp_path: Path, cli) -> None:
    """Read so from codegraph 0.5.10 on, and run: once `User` drops its `__init__` and `__repr__`, `super().__init__()`
    and `super().__repr__()` run `object`'s, and each was said to fail. `object` has no `old`, so that one does."""
    kept, dropped = "class User:\n    kept = 1\n", ("__init__", "__repr__", "old")
    kid = "from user import User\n\n\nclass Kid(User):\n"
    before = {
        "user.py": kept + "".join(f"\n    def {name}(self):\n        return None\n" for name in dropped),
        "kid.py": kid + "\n".join(f"    def {name}(self):\n        return super().{name}()\n" for name in dropped),
    }
    found = _found(_checked(cli, branched(tmp_path, before, {"user.py": kept}))[1])
    assert [(file, line) for file, line, _title in found] == [("kid.py", 12)], found


def test_an_import_only_a_type_checker_reads_is_named_too(tmp_path: Path, cli) -> None:
    """Run: Python skips an import under `if TYPE_CHECKING:`, and pyrefly fails there once its name is gone, as the
    guide says. Where the module passes the name on under its own `TYPE_CHECKING`, pyrefly finds it, and nothing is
    named."""
    asked = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from web import Request\n"
    held, gone = "class Request:\n    pass\n", "class Kept:\n    pass\n"
    repo = branched(tmp_path, {"web.py": held + gone, "app.py": asked}, {"web.py": gone})
    assert [(file, line) for file, line, _title in _found(_checked(cli, repo)[1])] == [("app.py", 4)]
    passed_on = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from core import Request\n"
    _committed(repo, "core.py", held)
    _committed(repo, "web.py", passed_on)
    assert _found(_checked(cli, repo)[1]) == []


READ = {
    "limits.py": "LIMIT = 100\n\n\nclass Box:\n    size: int = 3\n\n    def __init__(self):\n        self.kept = 1\n",
    "page.py": "from limits import LIMIT, Box\n\n\ndef page(rows):\n    return rows[:LIMIT]\n\n\n"
    "def fits(box: Box, n):\n    return n <= box.size + box.kept\n",
    "tests/test_page.py": "import limits\n\n\ndef test_limit():\n    assert limits.LIMIT\n",
}


def test_a_changed_constant_shows_the_code_that_reads_it(tmp_path: Path) -> None:
    """Measured over 304 commits of three projects: 98 changed a constant and left a reader of it alone, and a
    guideline was shown none, as only the uses of a function, a method or a class were read. The source's reads come
    before the tests', and an import of the name is no read."""
    text = _callers(branched(tmp_path, READ, {"limits.py": READ["limits.py"].replace("100", "5")}))
    assert "- `page.py` reads `LIMIT` from `limits.py`:" in text and "   5 |     return rows[:LIMIT]" in text, text
    assert text.index("`page.py` reads") < text.index("`tests/test_page.py` reads"), text
    assert text.count("reads `LIMIT`") == 2, text


def test_a_changed_class_attribute_shows_its_reads(tmp_path: Path) -> None:
    text = _callers(branched(tmp_path, READ, {"limits.py": READ["limits.py"].replace("= 3", "= 4")}))
    assert "- `page.py` reads `Box.size` from `limits.py`:" in text, text


def test_each_constant_one_statement_binds_shows_its_reads(tmp_path: Path) -> None:
    """Read by review: of the names `WIDTH, HEIGHT = 80, 24` binds, the first by name alone showed its readers."""
    size = "WIDTH, HEIGHT = 80, {0}\nA = B = {0}\n\n\nclass Box:\n    low, high = 1, {0}\n"
    use = "from size import A, B, HEIGHT, WIDTH, Box\n\n\ndef use():\n"
    use += "".join(f"    print({name})\n" for name in ("A", "B", "HEIGHT", "WIDTH", "Box.low", "Box.high"))
    text = _callers(branched(tmp_path, {"size.py": size.format(24), "use.py": use}, {"size.py": size.format(25)}))
    for name in ("A", "B", "HEIGHT", "WIDTH", "Box.low", "Box.high"):
        assert f"- `use.py` reads `{name}` from `size.py`:" in text, f"{name}: {text}"


def test_only_a_constant_the_base_held_and_the_change_gave_another_line_shows_its_reads(tmp_path: Path) -> None:
    """An attribute a method sets is its method's change; a comment above a constant changes none; and a constant the
    change adds has no reader it left alone."""
    after = {
        "method": READ["limits.py"].replace("kept = 1", "kept = 2"),
        "comment": READ["limits.py"].replace("LIMIT = 100\n", "LIMIT = 100\n# rows a page\n"),
        "added": READ["limits.py"] + "\n\nOTHER = 1\n",
    }
    for name, limits in after.items():
        (tmp_path / name).mkdir()
        text = _callers(branched(tmp_path / name, READ, {"limits.py": limits}))
        assert " reads `" not in text, f"{name}: {text}"


def test_a_line_removed_below_a_constant_in_a_base_that_did_not_parse_is_no_change_of_it(tmp_path: Path) -> None:
    """Read by review: such a line is placed at the head by the line before it, and `LIMIT`, the same on both sides,
    showed its reader as code the change touched."""
    before = {"a.py": 'LIMIT = 1\nprint "x"\n', "use.py": "from a import LIMIT\n\n\ndef f():\n    return LIMIT\n"}
    text = _callers(branched(tmp_path, before, {"a.py": 'LIMIT = 1\nprint("x")\n'}))
    assert "LIMIT" not in text, text


def test_a_line_a_change_takes_out_of_a_constant_shows_its_reads(tmp_path: Path) -> None:
    table = "RATES = {\n    'EUR': 1,\n    'USD': 2,\n}\n"
    before = {"rates.py": table, "use.py": "from rates import RATES\n\n\ndef rate(code):\n    return RATES[code]\n"}
    text = _callers(branched(tmp_path, before, {"rates.py": table.replace("    'USD': 2,\n", "")}))
    assert "- `use.py` reads `RATES` from `rates.py`:" in text, text


def test_a_constant_s_reads_come_after_every_line_of_a_changed_function(tmp_path: Path) -> None:
    """The guidelines' cut takes the text's end, so what they were shown before the constants came is taken last."""
    code = "LIMIT = {0}\n\n\ndef f():\n    return {0}\n"
    before = {
        "a.py": code.format(1),
        "b.py": "from a import LIMIT, f\n\n\ndef g():\n    return f()\n\n\ndef h():\n    return LIMIT\n",
        "tests/test_a.py": "from b import g\n\n\ndef test_g():\n    assert g()\n",
    }
    text = _callers(branched(tmp_path, before, {"a.py": code.format(2)}))
    assert text.index("- tests that reach `f`") < text.index("reads `LIMIT`"), text


def test_a_read_on_the_first_line_of_a_call_the_change_edited_below_is_shown(tmp_path: Path) -> None:
    """Read by review: a call counts as the change's where any of its lines is, and a constant read on its first line,
    which the change left alone, was taken for part of it: neither the diff nor this text showed the read."""
    rows = "".join(f"    {row},\n" for row in range(12))
    use = f"from b import build\nfrom limits import LIMIT\n\napp = build(LIMIT,\n{rows}    {{0}})\n"
    before = {**READ, "b.py": "def build(*rows):\n    return rows\n", "u.py": use.format(1)}
    after = {"b.py": before["b.py"].replace("return rows", "return list(rows)"), "u.py": use.format(2)}
    text = _callers(branched(tmp_path, before, {**after, "limits.py": READ["limits.py"].replace("100", "5")}))
    assert "- `u.py` reads `LIMIT` from `limits.py`:" in text, text
    assert "calls `build()`" not in text, "the call itself holds a line the change added, which the diff shows"


def test_the_uses_past_those_shown_name_the_file_each_name_is_of(tmp_path: Path) -> None:
    """Read by review: with two files' constants of one name changed, a line of further uses said which of neither."""
    reads = "".join(
        f"\n\ndef {name}{at}():\n    return {name}.TIMEOUT\n" for name in ("dev", "prod") for at in range(5)
    )
    names = ("dev.py", "prod.py")
    before = {**dict.fromkeys(names, "TIMEOUT = 1\n"), "u.py": f"import dev\nimport prod\n{reads}"}
    text = _callers(branched(tmp_path, before, dict.fromkeys(names, "TIMEOUT = 2\n")))
    assert "- 2 more uses of `TIMEOUT` of `dev.py`: `u.py:18`, `u.py:22`" in text, text
    assert "- 2 more uses of `TIMEOUT` of `prod.py`: `u.py:38`, `u.py:42`" in text, text


def test_a_generated_file_the_skip_list_names_shows_no_use_of_its_own_names(tmp_path: Path) -> None:
    """Read by review: no guideline is shown such a file, and its constants' readers and its functions' tests filled
    the text. A line it holds is still the change's own, never one left alone."""
    before = {
        "a.py": "def f():\n    return 1\n",
        "x_pb2.py": "X = 1\n",
        "u.py": "from a import f\nfrom x_pb2 import X\n\n\ndef g():\n    return f() + X\n",
    }
    after = {
        "a.py": "def f():\n    return 2\n",
        "x_pb2.py": "from a import f\n\nX = f()\n",
        "s_pb2_grpc.py": "def made():\n    return 1\n",
        "tests/test_s.py": "from s_pb2_grpc import made\n\n\ndef test_s():\n    assert made()\n",
    }
    text = _evidence(branched(tmp_path, before, after), skip=("*_pb2.py", "*_pb2_grpc.py"))["callers"]
    assert "- `u.py` calls `f()` from `a.py`:" in text and "x_pb2.py` calls" not in text, text
    assert "`X`" not in text and "made" not in text, text


def test_a_file_no_guideline_is_shown_calls_nothing_and_what_it_defines_is_shown(tmp_path: Path) -> None:
    """Read by the simplify pass, and reproduced: a file the skip list leaves out was said to call a function, and a
    function it defines was left out as shown by its diff, which no guideline reads. So was one of a file past the
    room the guidelines have, or of one that holds a private key, which is named and never shown."""
    find = "def find(key):\n    return None\n"
    key = "-----BEGIN RSA PRIVATE " + "KEY-----\nMIIE\n-----END RSA PRIVATE " + "KEY-----"
    before = {"a.py": "def f():\n    return 1\n", "u.py": "x = 1\n"}
    after = {
        "x_pb2.py": "from a import f\n\nX = f()\n",
        "made_pb2.py": find,
        "keyed.py": f'KEY = """{key}"""\n\n\n{find.replace("find", "sign")}',
        "u.py": "from keyed import sign\nfrom made_pb2 import find\n\nx = find(1)['name'] + sign(2)\n",
    }
    text = _evidence(branched(tmp_path, before, after), skip=("*_pb2.py",))["callees"]
    assert "x_pb2.py" not in text, text
    assert "- `u.py` calls `find()`, defined in `made_pb2.py`:\n   1 | def find(key):\n   2 |     return None" in text
    assert "- `u.py` calls `sign()`, defined in `keyed.py`, a file that holds a private key: not shown" in text, text


def test_a_changed_alias_or_partial_says_how_each_line_uses_it(tmp_path: Path) -> None:
    kinds = "from functools import partial\n\nRow = dict[str, int]\nshow = partial(print, 1)\n"
    use = "from kinds import Row, show\n\n\ndef total(row: Row) -> int:\n    show(row)\n    return 1\n"
    changed = kinds.replace("int]", "str]").replace("1)", "2)")
    text = _callers(branched(tmp_path, {"kinds.py": kinds, "use.py": use}, {"kinds.py": changed}))
    assert "- `use.py` names in a type `Row` from `kinds.py`:" in text, text
    assert "- `use.py` calls `show` from `kinds.py`:" in text, text


def test_a_constant_names_no_caller_one_step_further(tmp_path: Path) -> None:
    """Measured over 157 commits of three projects: as many lines named who calls a function that reads the constant
    as named a line that reads it, and what they say of the constant is little."""
    before = {**READ, "app.py": "from page import page\n\n\ndef show(rows):\n    return page(rows)\n"}
    text = _callers(branched(tmp_path, before, {"limits.py": READ["limits.py"].replace("100", "5")}))
    assert "reads `LIMIT`" in text and "one step further" not in text, text


def test_the_tests_that_reach_an_added_function_are_named_once_for_those_they_share(tmp_path: Path) -> None:
    """Measured over 122 commits of three projects: 196 functions a change added or touched had no user it left alone
    and a test that reached them, and a guideline was shown none of those tests. Both of `a.py`'s new ones share theirs,
    and `idle`, which nothing reaches, is not named: codegraph's answer is "at least"."""
    before = {
        "a.py": "def total(rows):\n    return sum(rows)\n",
        "tests/test_a.py": "from a import total\n\n\ndef test_total():\n    assert total([1]) == 1\n",
    }
    after = {
        "a.py": "from b import scale\n\n\ndef total(rows):\n    return scale(clean(rows))\n\n\n"
        "def clean(rows):\n    return keep(rows)\n\n\ndef keep(rows):\n    return rows\n\n\n"
        "def idle():\n    return 0\n",
        "b.py": "def scale(rows):\n    return sum(rows)\n",
    }
    text = _callers(branched(tmp_path, before, after))
    assert "- tests that reach `clean`, `keep` of `a.py`: `tests/test_a.py`" in text, text
    assert "- tests that reach `scale` of `b.py`: `tests/test_a.py`" in text, text
    assert "idle" not in text and text.count("tests that reach") == 3, text


def test_a_function_of_an_added_file_names_its_tests_where_code_left_alone_uses_it_too(tmp_path: Path) -> None:
    """Read by review: a function moved to a new file, or an override in one, that a line the change left alone may run
    showed neither its uses, since no function of an added file is one the change touched, nor its tests."""
    before = {
        "old.py": "def made():\n    return 1\n",
        "tests/test_old.py": "from old import made\n\n\ndef test_made():\n    assert made() == 1\n",
        "a.py": "class A:\n    def run(self):\n        return 1\n\n\ndef go(a: A):\n    return a.run()\n",
    }
    after = {
        "old.py": "from new import made\n",
        "new.py": before["old.py"],
        "b.py": "from a import A\n\n\nclass B(A):\n    def run(self):\n        return 2\n",
        "tests/test_b.py": "from b import B\n\n\ndef test_run():\n    assert B().run() == 2\n",
    }
    text = _callers(branched(tmp_path, before, after))
    assert "- tests that reach `made` of `new.py`: `tests/test_old.py`" in text, text
    assert "- tests that reach `B.run` of `b.py`: `tests/test_b.py`" in text, text


def test_a_conftest_is_no_test_that_reaches_a_function(tmp_path: Path) -> None:
    """Read by review: pytest runs no test of a `conftest.py`, and a function only its unused fixture calls was said to
    be reached by a test."""
    before = {
        "a.py": "def unuser():\n    return 1\n\n\ndef user():\n    return 1\n",
        "tests/conftest.py": "import pytest\n\nimport a\n\n\n@pytest.fixture\ndef idle():\n    return a.unuser()\n\n\n"
        "@pytest.fixture\ndef busy():\n    return a.user()\n",
        "tests/test_a.py": "def test_a(busy):\n    assert busy\n",
    }
    text = _callers(branched(tmp_path, before, {"a.py": before["a.py"].replace("return 1", "return 2")}))
    assert "- tests that reach `user` of `a.py`: `tests/test_a.py`" in text, text
    assert "that reach `unuser`" not in text, text


def test_a_test_s_own_function_names_no_test_that_reaches_it(tmp_path: Path) -> None:
    before = {"a.py": "def f():\n    return 1\n", "tests/test_a.py": "def test_f():\n    assert made()\n"}
    after = {
        "a.py": "def f():\n    return 2\n",
        "tests/test_a.py": "def test_f():\n    assert made()\n\n\ndef made():\n    return other()\n\n\n"
        "def other():\n    return 1\n",
    }
    assert "other" not in _callers(branched(tmp_path, before, after))


def test_the_tests_of_added_functions_come_after_every_use(tmp_path: Path) -> None:
    before = {**READ, "a.py": "def f():\n    return 1\n", "tests/test_a.py": "from a import f\n\nassert f()\n"}
    after = {
        "limits.py": READ["limits.py"].replace("100", "5"),
        "a.py": "def f():\n    return g()\n\n\ndef g():\n    return 1\n",
    }
    text = _callers(branched(tmp_path, before, after))
    assert text.index("reads `LIMIT`") < text.index("- tests that reach `g` of `a.py`"), text
