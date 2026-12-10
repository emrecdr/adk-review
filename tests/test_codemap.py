"""The code map: codegraph's graph of the base and the head, built from what the review read, and what reads it."""

from __future__ import annotations

from pathlib import Path

import codegraph
import pytest
from conftest import branched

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
