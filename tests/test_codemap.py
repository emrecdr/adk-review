"""The code map: codegraph's graph of the base and the head, built from what the review read, and what reads it."""

from __future__ import annotations

import json
from pathlib import Path

import codegraph
import pytest
from conftest import _git_in, branched

from adk_review.collect import git
from adk_review.collect.codemap import CodeMap, built, code_map


def _evidence(repo: Path, base: str | None = "main") -> dict:
    return git.collect_evidence(str(repo), base, "change", guidelines=True)


def _built(evidence: dict) -> CodeMap | str | None:
    return built(evidence["preflight"], evidence["tree"], evidence["files"], whole=evidence["whole"])


def test_a_change_to_a_python_file_builds_the_base_and_the_head(tmp_path: Path) -> None:
    repo = branched(tmp_path, {"a.py": "def old():\n    return 1\n"}, {"a.py": "def new():\n    return 1\n"})
    evidence = _evidence(repo)
    mapped = code_map(evidence)
    assert isinstance(mapped, CodeMap)
    assert [symbol.id for symbol in mapped.base.definition("old")] == ["a.py::old"]
    assert mapped.head.definition("old") == ()
    assert code_map(evidence) is mapped, "built once a review"


def test_a_file_the_head_read_left_out_is_unread_never_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`big.py` grows past the head read's cap: read as removed, the import of its `thing` would break."""
    monkeypatch.setattr(git, "MAX_FILE_BYTES", 100)
    before = {"big.py": "def thing():\n    pass\n", "c.py": "from big import thing\n"}
    repo = branched(tmp_path, before, {"big.py": "def thing():\n    pass\n" + "# padding\n" * 20})
    mapped = _built(_evidence(repo))
    assert isinstance(mapped, CodeMap)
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
    assert isinstance(mapped, CodeMap)
    [imported] = [one for one in mapped.head.imports if one.path == "tests/test_m.py"]
    assert imported.target == "src/pkg/m.py"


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
    assert any(title.endswith("which the change moved to `b.py`.") for _file, _line, title in _found(report))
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
