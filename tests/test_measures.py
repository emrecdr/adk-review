"""What a review measures beside the verdict, and never feeds it: each changed file's blast radius, and under `--all`
the project's health."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from conftest import (
    BASE,
    FORGED,
    HEAD,
    _committed,
    _git_in,
    missing_objects,
    run_review,
)


class TestTheBlastRadius:
    """What depends on each changed file at the head, read from the syntax tree: never run, never guessed narrow."""

    PAYMENTS = {  # noqa: RUF012 -- a fixture tree, read only
        "src/payments/__init__.py": "",
        "src/payments/charge.py": "from dataclasses import dataclass\n",
        "src/payments/refund.py": "from .charge import Charge\n",
        "src/payments/report.py": "",
        "tests/test_charge.py": "from payments.charge import charge\n",
    }

    def test_relative_and_src_layout_imports_both_reach_the_changed_file(self) -> None:
        from adk_review.core.blast import blast_radius, describe, parsed

        changed = [{"path": "src/payments/charge.py", "status": "M"}, {"path": "src/payments/report.py", "status": "A"}]
        blast = blast_radius(parsed(self.PAYMENTS), changed)
        charge, report = blast.radii
        assert (charge.modules, charge.tests, charge.direct) == (
            1,
            1,
            ("src/payments/refund.py", "tests/test_charge.py"),
        )
        assert describe(charge, blast.floor) == (
            "1 module and 1 test depend on it at the head: src/payments/refund.py, tests/test_charge.py"
        )
        assert describe(report, blast.floor) == "a leaf: nothing at the head imports it"

    def test_what_depends_through_another_file_counts_and_the_widest_comes_first(self) -> None:
        from adk_review.core.blast import blast_radius, parsed

        sources = {"a.py": "import b\n", "b.py": "from c import thing\n", "c.py": ""}
        radii = blast_radius(parsed(sources), [{"path": "a.py", "status": "M"}, {"path": "c.py", "status": "M"}]).radii
        assert [(r.path, r.modules, r.direct) for r in radii] == [("c.py", 2, ("b.py",)), ("a.py", 0, ())]

    def test_the_names_are_what_imports_it_and_the_most_imported_comes_first(self) -> None:
        """Measured over 30 installed trees: in 23, most files reach over half the tree through other files, one
        of two counts shared by nearly all (419 of ADK's 507 such files), so the widest came first by its name;
        the median file has 1 to 4 importers of its own. A reach of 5 through one file reads as what it is, and the
        file three import comes first; a deleted file names the imports it breaks."""
        from adk_review.core.blast import blast_radius, describe, parsed

        sources = {"hub.py": "", "deep.py": "", "one.py": "import deep\n"}
        sources |= dict.fromkeys(("x.py", "y.py", "z.py"), "import hub\n")
        sources |= dict.fromkeys(("p.py", "q.py", "r.py", "s.py"), "import one\n")
        sources |= {"user.py": "import gone\n", "top.py": "import user\n"}
        changed = [{"path": "deep.py", "status": "M"}, {"path": "hub.py", "status": "M"}]
        radii = blast_radius(parsed(sources), [*changed, {"path": "gone.py", "status": "D"}]).radii
        assert [(r.path, describe(r, floor=False)) for r in radii] == [
            ("hub.py", "3 modules depend on it at the head: x.py, y.py, z.py"),
            ("deep.py", "5 modules depend on it at the head, 1 of them directly: one.py"),
            (
                "gone.py",
                "deleted by this change, yet 2 modules at the head still depend on it, 1 of them directly: user.py",
            ),
        ]

    def test_an_import_reaches_what_it_names_and_every_package_on_the_way(self) -> None:
        """Python runs `pkg/__init__.py` before `pkg.x`. Measured with "the submodule, else the package": the changed
        `__init__.py` read as reached by `other.py` alone, and with no one importing `pkg` by name, as a leaf."""
        from adk_review.core.blast import blast_radius, parsed

        sources = {
            "pkg/__init__.py": "thing = 1\n",
            "pkg/x.py": "",
            "pkg/y.py": "from . import x\n",
            "user.py": "from pkg import x\n",
            "other.py": "from pkg import thing\n",
        }
        changed = [{"path": "pkg/x.py", "status": "M"}, {"path": "pkg/__init__.py", "status": "M"}]
        by_path = {r.path: (r.modules, r.direct) for r in blast_radius(parsed(sources), changed).radii}
        assert by_path == {
            "pkg/x.py": (2, ("pkg/y.py", "user.py")),
            "pkg/__init__.py": (3, ("other.py", "pkg/y.py", "user.py")),
        }

    def test_a_cycle_of_imports_is_walked_once_and_counted_whole(self) -> None:
        """Measured by review: a walk from each changed file read a cycle of 4,000 modules again from each, 9.3 s, every
        module listed in every radius. Its members reach each other, so the cycle is walked once, each counted."""
        import time

        from adk_review.core.blast import blast_radius, parsed

        n = 3_000
        sources = {f"m{i}.py": f"import m{(i + 1) % n}\n" for i in range(n)}
        modules, changed = parsed(sources), [{"path": path, "status": "M"} for path in sources]
        started = time.perf_counter()
        radii = blast_radius(modules, changed).radii
        assert time.perf_counter() - started < 2.0, "once, where it was once a file"
        assert {(r.modules, r.tests, len(r.direct)) for r in radii} == {(n - 1, 0, 1)}

    def test_a_radius_past_the_steps_is_not_counted_and_says_so(self, monkeypatch) -> None:
        """A chain of imports is no cycle, and a walk from each of its files reads the rest: past the steps the radii
        take in all, a radius is not counted, and says so, its own importers named; never a leaf."""
        from adk_review.core import blast

        monkeypatch.setattr(blast, "RADIUS_STEPS", 10)
        sources = {f"m{i}.py": f"import m{i + 1}\n" for i in range(9)} | {"m9.py": ""}
        changed = [{"path": f"m{i}.py", "status": "M"} for i in (9, 1)]
        found = blast.blast_radius(blast.parsed(sources), changed)
        by_path = {r.path: r for r in found.radii}
        assert (by_path["m9.py"].modules, by_path["m9.py"].counted) == (9, True), "ten steps, one a module"
        assert not by_path["m1.py"].counted and by_path["m1.py"].direct == ("m0.py",)
        said = blast.describe(by_path["m1.py"], found.floor)
        assert said == "not counted: the radii spent the 10 steps they take in all before it. Direct importers: m0.py"

    def test_a_deep_path_is_found_by_its_last_parts_and_indexed_by_no_more(self) -> None:
        """Measured by review: 100 files 1,000 folders deep took 20 s and 432 MB to index, every tail of every path a
        key. A tail no import is long enough to name is no key, and a short name still finds its file."""
        import time

        from adk_review.core.blast import blast_radius, parsed

        deep = "/".join(["a"] * 1_000)
        sources = {f"{deep}/f{i}.py": "x = 1\n" for i in range(100)} | {"app.py": "import f7\n"}
        started = time.perf_counter()
        (radius,) = blast_radius(parsed(sources), [{"path": f"{deep}/f7.py", "status": "M"}]).radii
        assert time.perf_counter() - started < 2.0, "a key no longer than an import"
        assert radius.direct == ("app.py",), radius

    def test_what_was_not_read_is_named_and_never_reads_as_a_leaf(self) -> None:
        from adk_review.core.blast import blast_radius, describe, parsed

        sources = {"user.py": "import old\n", "broken.py": "def (\n", "lonely.py": ""}
        changed = [
            {"path": "README.md", "status": "M"},
            {"path": "old.py", "status": "D"},
            {"path": "gone.py", "status": "D"},
            {"path": "lonely.py", "status": "A"},
        ]
        blast = blast_radius(parsed(sources), changed, unread=("big.py", "huge.py"))
        by_path = {r.path: describe(r, blast.floor) for r in blast.radii}
        assert blast.unparsed == ("broken.py",) and blast.skipped == 2 and blast.floor
        assert by_path["README.md"] == "not measured: not a Python file"
        assert by_path["old.py"] == (
            "deleted by this change, yet 1 module at the head still depends on it"
            " (at least: the tree was not read whole): user.py"
        )
        assert by_path["lonely.py"] == "nothing read imports it. The review did not read the tree whole"
        assert by_path["gone.py"] == (  # measured before: a deleted file said "nothing imports it" over a partial read
            "deleted by this change. Nothing read imports it. The review did not read the tree whole"
        )

    @pytest.mark.parametrize("clone", ["cut_off_clone", "partial_clone"])
    def test_a_file_a_partial_clone_lacks_is_counted_never_fetched(self, clone: str, request) -> None:
        """`ls-tree -l` and `cat-file --batch` read sizes and contents a partial clone lacks. Measured before the fix:
        with the origin there, git fetched them into the repository under review, 4 missing objects to 0; with it
        gone, the listing failed. Fetching nothing, git lists a lacking blob's size as "BAD": the file is unread and
        counted, the rest is read, and every count is a floor, never "a leaf"."""
        from adk_review.collect import change, git
        from adk_review.core.blast import describe
        from adk_review.deliver.report import _blast

        repo = request.getfixturevalue(clone)
        missing = missing_objects(repo)
        resolved = git.preflight(str(repo), BASE, HEAD)
        blast = change.radius_of(git.tree_at_head(resolved, git.head_listing(resolved)), git.list_changed(resolved))
        assert blast.listed and blast.skipped and missing_objects(repo) == missing
        said = [describe(r, blast.floor) for r in blast.radii if r.measured]
        assert said and [s for s in said if "a leaf" in s] == []
        assert any("or not in the clone. Every count above is a floor" in line for line in _blast(blast))

    def test_the_audited_code_is_parsed_never_run(self, tmp_path: Path) -> None:
        from adk_review.core.blast import blast_radius, parsed

        tripwire = tmp_path / "ran"
        sources = {"payload.py": f"import pathlib\npathlib.Path({str(tripwire)!r}).write_text('ran')\n"}
        blast_radius(parsed(sources), [{"path": "payload.py", "status": "A"}])
        assert not tripwire.exists(), "a module was executed to learn its imports"

    def test_a_script_or_test_reaches_a_dotted_module_under_the_nearest_folder_above_it(self) -> None:
        """Found by cross-checking against codegraph over six repositories: a script outside any package, or a test,
        importing `src.hardware.csi` from a folder above it that a script or a test setup puts on the path, was read as
        importing nothing (ruview: 326 such edges, adk: 284), since a folder holding `__init__.py` is never a root."""
        from adk_review.core.blast import index

        tree = index(
            [
                "archive/v1/__init__.py",
                "archive/v1/src/__init__.py",
                "archive/v1/src/hardware/__init__.py",
                "archive/v1/src/hardware/csi.py",
                "archive/v1/data/proof/verify.py",
                "apps/__init__.py",
                "apps/app_07/release/__init__.py",
                "apps/app_07/release/agent.py",
                "apps/app_07/demo.py",
            ]
        )
        assert "archive/v1/src/hardware/csi.py" in tree.absolute(
            "archive/v1/data/proof/verify.py", "src.hardware.csi", ["X"]
        )
        assert (
            tree.one("archive/v1/data/proof/verify.py", 0, ("src", "hardware", "csi"))
            == "archive/v1/src/hardware/csi.py"
        )
        assert tree.one("apps/app_07/demo.py", 0, ("app_07", "release", "agent")) == "apps/app_07/release/agent.py"

    def test_a_test_reaches_a_dotted_module_one_file_alone_holds_anywhere(self) -> None:
        """Found by the same cross-check: a test at the top importing `app_01.support.lookup`, which a project's own
        configuration puts on the path from `apps/` (adk: 437 such edges); the reviewer reads no configuration, so a
        dotted name of two parts or more that one file alone answers is that file. Two files answering it, none."""
        from adk_review.core.blast import index

        tree = index(
            [
                "apps/__init__.py",
                "apps/app_01/support/__init__.py",
                "apps/app_01/support/lookup.py",
                "tests/test_app_01.py",
            ]
        )
        assert tree.one("tests/test_app_01.py", 0, ("app_01", "support", "lookup")) == "apps/app_01/support/lookup.py"
        assert "apps/app_01/support/lookup.py" in tree.absolute("tests/test_app_01.py", "app_01.support.lookup", ["x"])
        twice = index([*tree.exact.values(), "old/__init__.py", "old/app_01/support/lookup.py"])
        assert twice.one("tests/test_app_01.py", 0, ("app_01", "support", "lookup")) is None

    def test_library_code_never_reaches_a_folder_above_it_nor_a_lone_file_by_an_absolute_name(self) -> None:
        """The guard both rules keep, measured on LiteLLM before: inside a package an absolute import starts at a root,
        so `from openai.types import X` in `pkg/llms/xyz/handler.py` is the installed openai's, never
        `pkg/llms/openai/types.py` above it. A single name, `import office`, is never looked for above a folder."""
        from adk_review.core.blast import index

        tree = index(
            [
                "pkg/__init__.py",
                "pkg/llms/__init__.py",
                "pkg/llms/openai/__init__.py",
                "pkg/llms/openai/types.py",
                "pkg/llms/xyz/__init__.py",
                "pkg/llms/xyz/handler.py",
                "lib/__init__.py",
                "lib/office.py",
                "lib/tools/run/script.py",
            ]
        )
        assert tree.absolute("pkg/llms/xyz/handler.py", "openai.types", ["X"]) == set()
        assert tree.one("pkg/llms/xyz/handler.py", 0, ("openai", "types")) is None
        assert tree.one("lib/tools/run/script.py", 0, ("office",)) is None

    def test_library_code_in_a_packages_plain_folder_reads_no_file_that_alone_answers_anywhere(self) -> None:
        """Read by an outside audit, and narrowed with codegraph's session as a golden case both resolvers hold: a
        module in a folder with no `__init__.py`, inside a package, importing the installed `openai.types` was read as
        importing a test's fixture, the one file of that name. The nearest folder above is still read, as a script in
        such a folder may run with it on the path; a script outside any package still reaches the lone file. Measured
        on six repositories and four libraries: no import edge lost."""
        from adk_review.core.blast import index

        tree = index(
            [
                "pkg/__init__.py",
                "pkg/sub/client.py",
                "scripts/run.py",
                "tests/__init__.py",
                "tests/fixtures/openai/types.py",
            ]
        )
        assert tree.one("pkg/sub/client.py", 0, ("openai", "types")) is None
        assert tree.absolute("pkg/sub/client.py", "openai", ["types"]) == set()
        assert tree.one("scripts/run.py", 0, ("openai", "types")) == "tests/fixtures/openai/types.py"

    def test_a_package_turned_back_into_a_module_keeps_its_importers(self) -> None:
        """Read by review, and reproduced: with `pkg/repo/__init__.py` deleted and `pkg/repo.py` added, the deleted
        package shadowed the head's module, which read as a leaf. A path the change deleted is looked for only where the
        head holds no file for its module, as `Tree._index_before` reads one."""
        from adk_review.core.blast import blast_radius, describe, parsed

        sources = {"pkg/__init__.py": "", "pkg/repo.py": "x = 1\n", "pkg/u.py": "from pkg import repo\n"}
        changed = [{"path": "pkg/repo.py", "status": "A"}, {"path": "pkg/repo/__init__.py", "status": "D"}]
        by_path = {r.path: describe(r, floor=False) for r in blast_radius(parsed(sources), changed).radii}
        assert "pkg/u.py" in by_path["pkg/repo.py"], by_path

    def test_a_head_module_not_read_whole_keeps_the_package_it_replaced_out_and_its_importers_in(self) -> None:
        """Read by review: the radius indexed the parsed files alone, where the resolver indexes every Python file at
        the head. A module past the size cap showed no importer, and the package it replaced came back, so its
        importers read as importing the deleted one."""
        from adk_review.core.blast import blast_radius, describe, parsed

        sources = {"pkg/__init__.py": "", "pkg/u.py": "from pkg import repo\n"}
        changed = [{"path": "pkg/repo.py", "status": "A"}, {"path": "pkg/repo/__init__.py", "status": "D"}]
        blast = blast_radius(parsed(sources), changed, unread=("pkg/repo.py",))
        by_path = {r.path: describe(r, floor=False) for r in blast.radii}
        assert "pkg/u.py" in by_path["pkg/repo.py"], by_path
        assert "pkg/u.py" not in by_path["pkg/repo/__init__.py"], by_path
        assert blast.skipped == 1

    def test_a_scripts_or_a_tests_own_folder_comes_before_every_other_file_of_the_name(self) -> None:
        """Found by cross-checking definitions against codegraph over six repositories: a script beside `game.py`
        importing `game`, with five more `game.py` in other folders, bound nothing, the six read as ambiguous, where
        Python runs a script with its own folder first, as pytest puts a test's. In arjancodes-examples, 377 imports."""
        from adk_review.core.blast import index

        tree = index(
            ["a/game.py", "a/main.py", "b/game.py", "c/game.py", "tests/helpers.py", "tests/test_x.py", "x/helpers.py"]
        )
        assert tree.one("a/main.py", 0, ("game",)) == "a/game.py"
        assert tree.one("tests/test_x.py", 0, ("helpers",)) == "tests/helpers.py"
        assert tree.one("x/helpers.py", 0, ("game",)) is None, "a file with no game.py beside it still reads several"

    def test_of_two_copies_the_one_in_a_folder_above_the_importer_is_its_answer(self) -> None:
        """Measured on probes, as the owner asked that a review find every file a change may break: two services each
        holding a package named `app`, as FastAPI projects do, read `app` as two files', so each service's import bound
        nothing and its radius held the other service's files too. Python runs the copy in a folder above the importer:
        codegraph's run-path rule, checked against CPython. Where no folder above holds a copy, or two do, which runs
        turns on how the file is run, and none is picked."""
        from adk_review.core.blast import index

        services = [
            f"services/{name}/app/{file}" for name in ("billing", "orders") for file in ("__init__.py", "config.py")
        ]
        tree = index([*services, "tools/run.py", "lib/app/__init__.py", "lib/x/app/__init__.py", "lib/x/y/run.py"])
        assert tree.one("services/orders/app/main.py", 0, ("app", "config")) == "services/orders/app/config.py"
        assert tree.one("services/billing/app/main.py", 0, ("app", "config")) == "services/billing/app/config.py"
        assert tree.one("tools/run.py", 0, ("app", "config")) is None, "no copy in a folder above it"
        assert tree.one("lib/x/y/run.py", 0, ("app",)) is None, "lib/ and lib/x/ both hold one above it"
        radius = tree.absolute("services/orders/app/main.py", "app.config", ["get_settings"])
        assert "services/orders/app/config.py" in radius
        assert "services/billing/app/config.py" not in radius, radius

    def test_a_submodule_only_another_copy_holds_is_no_answer_where_the_importers_own_package_lacks_it(self) -> None:
        """Measured on probes: two services each holding a package named `app`, one moved `app/repo.py` away, and its
        `from app.repo import` was read as the other service's lone `repo.py`. Python finds `app` in the importer's own
        service, a regular package, and looks for `repo` there alone: the import fails. codegraph's golden case reads
        it so, checked against CPython. A package on the way that may extend its `__path__` keeps the other copy."""
        from adk_review.core.blast import index

        paths = [
            "services/billing/app/__init__.py",
            "services/billing/app/repo.py",
            "services/orders/app/__init__.py",
            "services/orders/app/storage/__init__.py",
            "services/orders/app/storage/repo.py",
        ]
        tree = index(paths)
        assert tree.one("services/orders/app/main.py", 0, ("app", "repo")) is None
        assert tree.one("services/orders/tests/test_main.py", 0, ("app", "repo")) is None, "a test: none found above"
        assert tree.one("services/billing/app/main.py", 0, ("app", "repo")) == "services/billing/app/repo.py"
        assert tree.one("tools/run.py", 0, ("app", "repo")) == "services/billing/app/repo.py", "no `app` above it"
        assert "services/billing/app/repo.py" not in tree.absolute("services/orders/app/main.py", "app.repo", ["Repo"])
        extended = index(paths, extends=lambda path: path == "services/orders/app/__init__.py")
        assert extended.one("services/orders/app/main.py", 0, ("app", "repo")) == "services/billing/app/repo.py"
        deeper = [*paths, "services/orders/app/sub/__init__.py", "services/billing/app/sub/__init__.py"]
        deeper.append("services/billing/app/sub/mod.py")
        below = index(deeper, extends=lambda path: path == "services/orders/app/sub/__init__.py")
        assert below.one("services/orders/app/main.py", 0, ("app", "sub", "mod")) == "services/billing/app/sub/mod.py"

    @pytest.mark.parametrize(
        "text",
        [
            "__path__ = __import__('pkgutil').extend_path(__path__, __name__)\n",
            "import pkg_resources\npkg_resources.declare_namespace(__name__)\n",
            "__import__('pkg_resources').declare_namespace(__name__)\n",
            "from pkg_resources import declare_namespace\ndeclare_namespace(__name__)\n",
            "import sys\n\nsys.modules[__name__].__path__.append('../shared/app')\n",
        ],
        ids=["pkgutil", "pkg_resources", "setuptools-one-line", "imported-alone", "through-sys-modules"],
    )
    def test_a_package_that_extends_its_path_by_a_common_line_is_read_so(self, text: str) -> None:
        """Read by review: setuptools' own line, `__import__('pkg_resources').declare_namespace(__name__)`, was read as
        a regular package's, so an import across two copies of a namespace package bound nothing, where it had bound
        the copy that holds the module."""
        from adk_review.core.blast import extends_path, parse

        assert extends_path(parse(text))

    def test_a_scripts_own_copy_answers_before_a_regular_package_in_a_folder_above(self) -> None:
        """Read by review: a script whose own folder holds `app/` with no `__init__.py`, beside a regular `app/` at the
        tree's top, had `from app.repo import` bound to the top's copy, or to nothing where the top lacked `repo.py`,
        as every folder above it was read as reached. `python services/b/main.py` puts its own folder first, and the
        top not at all: its own copy answers, as before."""
        from adk_review.core.blast import index

        for top in ([], ["app/repo.py"]):
            tree = index(["app/__init__.py", "services/b/app/repo.py", "services/b/main.py", *top])
            assert tree.one("services/b/main.py", 0, ("app", "repo")) == "services/b/app/repo.py", top
            assert "services/b/app/repo.py" in tree.absolute("services/b/main.py", "app.repo", ["f"]), top

    def test_an_import_binds_alike_whichever_view_of_the_tree_indexes_it_first(self) -> None:
        """Read by review: the view with no test's module read a test's package as one not read, which may extend its
        `__path__`, so where that view indexed the tree first, an import with a copy under `tests/` bound nothing, and
        a rules-only review and a full one could read one tree two ways."""
        from adk_review.core.rules import Tree

        texts = {
            "svc/app/__init__.py": "def run():\n    pass\n",
            "svc/pkg/__init__.py": "",
            "svc/pkg/main.py": "import app\napp.run()\n",
            "tests/fixtures/app/__init__.py": "def run():\n    pass\n",
        }
        whole_first = Tree(texts.keys(), texts)
        whole_first.imports("svc/pkg/main.py")
        view_first = Tree(texts.keys(), texts).without_tests
        assert view_first.imports("svc/pkg/main.py") == {"app": ("svc/app/__init__.py", None)}
        assert whole_first.without_tests.imports("svc/pkg/main.py") == {"app": ("svc/app/__init__.py", None)}

    def test_a_package_deleted_whole_beside_another_copy_is_read_as_a_regular_one(self) -> None:
        """Read by review: a package the change deleted was read as one that may extend its `__path__`, as one not read,
        so its importer was counted in another service's copy's radius too, where the rules read it as a regular
        package and bound the import to the deleted copy alone."""
        from adk_review.core.blast import blast_radius, parse

        texts = {
            "svc1/web/__init__.py": "",
            "svc1/web/handlers.py": "from app.repo import Repo\n",
            "svc2/app/__init__.py": "",
            "svc2/app/repo.py": "class Repo:\n    pass\n",
        }
        changed = [
            {"path": "svc1/app/__init__.py", "status": "D"},
            {"path": "svc1/app/repo.py", "status": "D"},
            {"path": "svc2/app/repo.py", "status": "M"},
        ]
        radii = {
            radius.path: radius.direct
            for radius in blast_radius({p: parse(t) for p, t in texts.items()}, changed).radii
        }
        assert radii["svc1/app/repo.py"] == ("svc1/web/handlers.py",)
        assert radii["svc2/app/repo.py"] == ()

    def test_a_package_is_asked_once_whether_it_extends_its_path(self) -> None:
        """Measured by review: asked again for every import through it, litellm's `__init__.py`, 9,565 nodes, was read
        for each, and litellm's bindings took 95 s where they had taken 0.5 s."""
        from adk_review.core.blast import index

        asked: list[str] = []
        paths = ["pkg/__init__.py", "pkg/a.py", *(f"pkg/m{n}.py" for n in range(50))]
        tree = index(paths, extends=lambda path: asked.append(path) or False)
        assert all(tree.one(f"pkg/m{n}.py", 0, ("pkg", "a")) == "pkg/a.py" for n in range(50))
        assert asked == ["pkg/__init__.py"]

    PACKAGE_BINDS = (
        ("a name it imports from the submodule", "from .helper import helper\n", ("pkg/__init__.py", "helper")),
        ("a definition of its own", "def helper():\n    return 1\n", ("pkg/__init__.py", "helper")),
        ("the submodule under its own name", "from . import helper\n", ("pkg/helper.py", None)),
        (
            "a name only a type checker reads",
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from .helper import helper\n",
            ("pkg/helper.py", None),
        ),
        (
            "a name a function imports",
            "def load():\n    from .helper import helper\n\n    return helper\n",
            ("pkg/helper.py", None),
        ),
        ("nothing of the name", "", ("pkg/helper.py", None)),
        ("another module under the name", "from other import thing as helper\n", ("pkg/__init__.py", "helper")),
        ("a package that does not parse", "def (\n", ("pkg/__init__.py", "helper")),
    )

    @pytest.mark.parametrize(("case", "init", "expected"), PACKAGE_BINDS, ids=[case[0] for case in PACKAGE_BINDS])
    def test_a_name_a_package_binds_itself_is_the_packages_before_its_submodule(
        self, case: str, init: str, expected: tuple[str, str | None]
    ) -> None:
        """Found by cross-checking against codegraph 0.2.10, which agreed the rule with CPython: `from pkg import name`
        runs `pkg/__init__.py` and takes its attribute, so where the package binds the name itself, as `from .spinner
        import spinner` does, the import is the function, never the submodule; 4 imports over nine codebases, a
        project's among them; and, agreed with codegraph 0.2.11, another module the package imports under the name, or
        a package that does not parse, whose names are unknown, never a guessed submodule. The submodule stands where
        the package imports it by that name, binds the name only for a type checker or inside a function, or binds
        nothing of it."""
        from adk_review.core.rules import Tree

        files = {
            "pkg/__init__.py": init,
            "pkg/helper.py": "def helper():\n    return 2\n",
            "other/__init__.py": "",
            "other/thing.py": "y = 1\n",
            "m.py": "from pkg import helper\n",
        }
        assert Tree(files.keys(), files).imports("m.py")["helper"] == expected, case

    def test_two_imports_of_a_name_that_reach_one_definition_bind_it(self) -> None:
        """Found by cross-checking against codegraph: fsspec's `asyn.py` imports `AbstractFileSystem` at its top from
        `.spec`, and in a function from `fsspec`, whose package passes on the same class, so the name read as bound two
        ways and bound nothing, and 304 of `AsyncFileSystem`'s members were found nowhere. Two imports that reach one
        definition, each followed through a module that only passes the name on, agree. Two that reach two still bind
        nothing, whatever scope holds them: a function's own import of another `catalog` is its own, and the file's
        answer would be wrong there."""
        from adk_review.core.rules import Tree

        files = {
            "pkg/__init__.py": "from .spec import Base\n",
            "pkg/spec.py": "class Base:\n    pass\n",
            "pkg/other.py": "class Base:\n    pass\n",
            "pkg/asyn.py": "from .spec import Base\n\n\ndef make():\n    from pkg import Base\n\n    return Base\n",
            "pkg/lazy.py": "def make():\n    from .spec import Base\n\n    return Base\n",
            "pkg/apart.py": "from .spec import Base\n\n\ndef make():\n    from .other import Base\n\n    return Base\n",
            "pkg/both.py": "try:\n    from .spec import Base\nexcept ImportError:\n    from .other import Base\n",
        }
        tree = Tree(files.keys(), files)
        assert tree.imports("pkg/asyn.py")["Base"] == ("pkg/spec.py", "Base")
        assert tree.imports("pkg/lazy.py")["Base"] == ("pkg/spec.py", "Base")
        assert "Base" not in tree.imports("pkg/apart.py")
        assert "Base" not in tree.imports("pkg/both.py")

    def test_a_module_that_is_no_package_holds_no_submodule(self) -> None:
        """Agreed with codegraph 0.2.11 as a golden case: `from a import b`, where `a.py` sits beside a folder `a/` with
        no `__init__.py`, imports `a.py`, which Python finds before the folder, and a module holds no submodule: the
        import takes `b` from `a.py`, never `a/b.py`."""
        from adk_review.core.rules import Tree

        files = {"a.py": "x = 1\n", "a/b.py": "y = 1\n", "m.py": "from a import b\n"}
        assert Tree(files.keys(), files).imports("m.py")["b"] == ("a.py", "b")

    def test_a_module_beside_a_package_of_its_name_is_no_imports_target_whatever_the_order(self) -> None:
        """Found by codegraph's golden cases: with `pkg/repo.py` beside `pkg/repo/__init__.py`, an import of `pkg.repo`
        named whichever of the two a set gave last, so the answer turned on the hash seed, where Python imports the
        package. The module beside it is no import's target."""
        from adk_review.core import blast

        paths = ["pkg/__init__.py", "pkg/repo.py", "pkg/repo/__init__.py", "pkg/u.py"]
        for order in (paths, paths[::-1]):
            tree = blast._Tree(order)
            assert tree.one("pkg/u.py", 1, ("repo",)) == "pkg/repo/__init__.py", order
            assert tree.one("pkg/u.py", 0, ("pkg", "repo")) == "pkg/repo/__init__.py", order
            assert "pkg/repo.py" not in tree.absolute("pkg/u.py", "pkg", ["repo"]), order

    def test_a_test_reaches_a_submodule_it_imports_from_a_package_under_a_folder_above_it(self) -> None:
        """Found by cross-checking against codegraph: `from standards_audit import ledger` in a test, the package under
        a folder above it, was read as importing nothing: the rule read `standards_audit` alone, one part, where the
        name the import reaches, `standards_audit.ledger`, has two (adk: 4 edges)."""
        from adk_review.core.blast import index

        tree = index(
            [
                "apps/__init__.py",
                "apps/app_10/standards_audit/__init__.py",
                "apps/app_10/standards_audit/ledger.py",
                "apps/app_10/tests/test_audit.py",
            ]
        )
        found = tree.absolute("apps/app_10/tests/test_audit.py", "standards_audit", ["ledger"])
        assert {"apps/app_10/standards_audit/ledger.py", "apps/app_10/standards_audit/__init__.py"} <= found, found

    def test_a_file_parses_whatever_filter_its_caller_puts_first(self) -> None:
        """Reproduced: a caller that turns warnings into errors inside `warnings.catch_warnings()` put its filter before
        the reviewer's, so a file holding an invalid escape such as `"\\d"` read as one the parser refuses. The
        reviewer's filter is put first again at every parse, as codegraph's is."""
        import warnings

        from adk_review.core.blast import parse

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert parse('x = "\\d"\n') is not None

    def test_a_short_name_reaches_a_nested_module_only_from_an_import_root(self) -> None:
        """Measured on a 164-file tree against an exact resolver: `from types import` had landed on a nested
        `rules/types.py`. A folder holding `__init__.py` is a package, never a root Python imports a short name
        from; a test folder without one is pytest's own root, so `from conftest import` is a real import. Then
        measured on LiteLLM's 2,380 files: a folder with no `__init__.py` inside a package still counted as a root,
        and 992 imports landed in one, `import types` on three `types.py` (one read as imported by 276 files where
        4 import it), `import openai` on the package's own `openai.py`. Inside a package a folder is a root only for
        its own files, as pytest makes `pkg/tests/` one for `test_x.py`; a file there is still reached by its whole
        name."""
        from adk_review.core.blast import blast_radius, parsed

        sources = {
            "pkg/__init__.py": "",
            "pkg/types.py": "",
            "pkg/user.py": "from types import SimpleNamespace\nimport openai\n",
            "pkg/files/types.py": "",
            "pkg/llms/openai.py": "",
            "pkg/client.py": "from pkg.files.types import Kind\n",
            "pkg/tests/helpers.py": "",
            "pkg/tests/test_x.py": "import helpers\n",
            "tests/conftest.py": "",
            "tests/test_user.py": "from conftest import helper\n",
        }
        paths = [
            "pkg/types.py",
            "pkg/files/types.py",
            "pkg/llms/openai.py",
            "pkg/tests/helpers.py",
            "tests/conftest.py",
        ]
        changed = [{"path": path, "status": "M"} for path in paths]
        by_path = {r.path: (r.modules, r.tests, r.direct) for r in blast_radius(parsed(sources), changed).radii}
        assert by_path == {
            "pkg/types.py": (0, 0, ()),
            "pkg/files/types.py": (1, 0, ("pkg/client.py",)),
            "pkg/llms/openai.py": (0, 0, ()),
            "pkg/tests/helpers.py": (0, 1, ("pkg/tests/test_x.py",)),
            "tests/conftest.py": (0, 1, ("tests/test_user.py",)),
        }

    def test_a_standard_library_name_lands_only_on_a_file_at_the_top(self) -> None:
        """Measured on a namespace package, a folder with no `__init__.py` at all: its `typing.py` was read as
        imported by 81 files, through a root inferred above it and each importer's own folder, where 7 import it.
        `import typing` is the standard library's; only a file at the top is read in its place."""
        from adk_review.core.blast import blast_radius, parsed

        sources = {
            "pkg/__init__.py": "",
            "pkg/a.py": "import types\nimport json\n",
            "src/domain/types.py": "",
            "ns/typing.py": "",
            "ns/b.py": "from typing import Any\n",
            "ns/c.py": "from ns.typing import Alias\n",
            "json.py": "",
        }
        changed = [{"path": path, "status": "M"} for path in ("src/domain/types.py", "ns/typing.py", "json.py")]
        direct = {r.path: r.direct for r in blast_radius(parsed(sources), changed).radii}
        assert direct == {"src/domain/types.py": (), "ns/typing.py": ("ns/c.py",), "json.py": ("pkg/a.py",)}

    def test_the_head_is_read_in_one_batch_and_the_diff_the_guidelines_quote_stays_the_change(
        self, demo_repo: Path
    ) -> None:
        from adk_review.collect.git import collect_evidence
        from adk_review.judge.agents import for_the_guidelines

        evidence = collect_evidence(str(demo_repo), BASE, HEAD)
        assert not evidence["blast"].unparsed and not evidence["blast"].skipped
        assert "Blast radius" not in evidence["diff"], "a finding quoting the radius would pass as grounded"
        section = for_the_guidelines(evidence["blast"])
        assert section.startswith("## Blast radius\n<<< blast radius "), "fenced, as the change is"
        assert "\n- src/payments/charge.py: 1 module and 1 test depend on it" in section
        assert "\n- src/payments/config.py: a leaf: nothing at the head imports it\n" in section

    def test_the_guidelines_read_the_radius_beside_the_diff_and_a_quote_of_it_is_not_evidence(
        self, demo_repo: Path, cli, fake_provider, capsys
    ) -> None:
        """Measured before the move: the radius sat inside the diff block, and a finding whose only evidence was
        the radius line passed the grounding check. The rule below answers only a guideline whose instruction carries
        the section, so the dropped finding proves both halves."""
        radius = "- src/payments/charge.py: 1 module and 1 test depend on it at the head"
        finding = {
            "file": "src/payments/charge.py",
            "line": None,
            "severity": "major",
            "title": "a widely imported module changed",
            "evidence": radius[2:],
            "suggestion": "read what depends on it",
        }
        fake_provider.answers_when(radius, {"findings": [finding]})
        run_review(cli, demo_repo)
        dropped = capsys.readouterr().out.split("findings dropped for evidence not in the diff")[1]
        assert "a widely imported module changed" in dropped

    def test_a_path_holding_newlines_forges_no_heading_in_the_guideline_prompt(self, forged_path_repo: Path) -> None:
        """The path is the reviewed branch's text, and it reaches the prompt twice: the diff block's heading and the
        radius section. Measured before flattening: each carried an `## Instructions` heading of the branch's own."""
        from adk_review.collect.git import collect_evidence
        from adk_review.judge.agents import for_the_guidelines

        evidence = collect_evidence(str(forged_path_repo), BASE, FORGED)
        prompt = for_the_guidelines(evidence["blast"]) + evidence["diff"]
        assert [line for line in prompt.splitlines() if line.startswith("## ")] == ["## Blast radius"]

    def test_a_crlf_file_with_non_ascii_text_is_read_exactly(self, tmp_path: Path) -> None:
        """git counts a blob's size in bytes. Measured with the batch read as text: the line endings were rewritten
        under the count, and the first file swallowed the next one's header, silently."""

        import ast

        from adk_review.collect import git

        body = "# café €\r\nfrom b import thing\r\n"
        (tmp_path / "a.py").write_bytes(body.encode())
        (tmp_path / "b.py").write_bytes(b"thing = 1\r\n")
        for args in (["init", "-q", "-b", "main"], ["add", "a.py", "b.py"], ["commit", "-qm", "two files"]):
            _git_in(tmp_path, "-c", "core.autocrlf=false", *args)
        resolved = git.preflight(str(tmp_path), "main", "main")
        shas = {path: sha for _mode, _kind, sha, _size, path in git._listed(resolved)}
        assert git._blobs(resolved, [shas["a.py"], shas["b.py"]]) == [body, "thing = 1\r\n"], "bytes decoded as written"
        tree = git.tree_at_head(resolved, git.head_listing(resolved))
        assert isinstance(tree.module("a.py"), ast.Module) and not tree.unread, "read whole, and parsed"

    def test_past_the_trees_byte_budget_nothing_more_is_read_and_it_is_counted(
        self, demo_repo: Path, monkeypatch
    ) -> None:
        """Measured: 142 ms a megabyte to parse and resolve LiteLLM's 2,380 files; a file cap alone let 5 GB in."""
        from adk_review.collect import git

        monkeypatch.setattr(git, "MAX_TREE_BYTES", 200)
        resolved = git.preflight(str(demo_repo), BASE, HEAD)
        tree = git.tree_at_head(resolved, git.head_listing(resolved))
        texts, unread = git._texts(resolved, git._plain(git._listed(resolved)))
        assert tree.unread and unread, "what did not fit is named"
        assert sum(len(text.encode()) for text in texts.values()) <= 200, "what was read stays under the budget"

    def test_a_file_over_the_size_cap_is_not_read_and_the_counts_become_a_floor(
        self, demo_repo: Path, monkeypatch
    ) -> None:
        from adk_review.collect import git

        monkeypatch.setattr(git, "MAX_FILE_BYTES", 30)  # refund.py, the one module importing charge.py, is longer
        blast = git.collect_evidence(str(demo_repo), BASE, HEAD)["blast"]
        charge = next(r for r in blast.radii if r.path == "src/payments/charge.py")
        assert blast.skipped and "src/payments/refund.py" not in charge.direct and charge.modules == 0
        assert blast.floor, "a count over a tree not read whole is a floor"

    def test_a_tree_read_past_its_timeout_is_not_read_and_every_count_is_a_floor(
        self, demo_repo: Path, monkeypatch
    ) -> None:
        """Measured before: `TimeoutExpired` from the listing or the batch rose out of the command as a traceback.
        And with `ls-tree`'s exit code ignored, a failed listing read as an empty tree and every changed file as "a
        leaf", so "did not look" read as "found nothing"."""
        from adk_review.collect import change, git
        from adk_review.deliver.report import _blast

        resolved = git.preflight(str(demo_repo), BASE, HEAD)
        files, run = git.list_changed(resolved), git._run

        def only(verb: str):
            def times_out(argv, *args, **kwargs):
                if argv[3:4] == [verb]:
                    raise git.subprocess.TimeoutExpired(argv, 1e-6)
                return run(argv, *args, **kwargs)

            return times_out

        monkeypatch.setattr(git, "_run", only("ls-tree"))
        unlisted = change.radius_of(git.tree_at_head(resolved, git.head_listing(resolved)), files)
        assert git.tree_at_head(resolved, git.head_listing(resolved)) is None and not unlisted.listed and unlisted.floor
        assert "- not read: git could not list the head's tree. Every count above is a floor" in _blast(unlisted)
        monkeypatch.setattr(git, "_run", only("cat-file"))
        tree = git.tree_at_head(resolved, git.head_listing(resolved))
        assert list(tree.modules()) == [] and tree.unread and change.radius_of(tree, files).floor

    def test_the_report_opens_with_the_blast_radius_widest_first(self, demo_repo: Path, cli, capsys) -> None:
        assert run_review(cli, demo_repo) == 1, "the radius informs the reader; severity still decides"
        out = capsys.readouterr().out
        section = out.split("## Blast radius")[1].split("## Verdict")[0]
        bullets = [line for line in section.splitlines() if line.startswith("- ")]
        assert bullets[0].startswith("- `src/payments/charge.py`: 1 module and 1 test depend on it")
        assert sum("a leaf" in line for line in bullets) == 3

    #: A module the branch `change` rewrites, and one it leaves alone that calls a function of it and reads another.
    USERS = (
        'USERS = {1: "ada"}\n\n\ndef find_user(uid):\n    if uid < 0:\n        raise ValueError(uid)\n'
        "    return USERS[uid]\n\n\ndef count():\n    return len(USERS)\n"
    )
    GREET = (
        "from shop import users\nfrom shop.users import find_user\n\n\ndef greet(uid):\n    try:\n"
        "        name = find_user(uid)\n    except KeyError:\n        return 'guest'\n"
        "    return name.title() + str(users.count())\n"
    )

    def shop(self, tmp_path: Path, users: str) -> Path:
        """A repository whose branch `change` rewrites `shop/users.py` as `users`, `shop/greet.py` left alone."""
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/users.py", self.USERS)
        _committed(repo, "shop/greet.py", self.GREET)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/users.py", users)
        return repo

    def test_the_guidelines_are_shown_each_call_into_a_changed_function_from_a_file_the_change_left_alone(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Asked by the owner: the review acts on the blast radius, for side effects. Measured live on both arms over
        five branches, each a behaviour change a caller left alone relied on: the correctness guideline raised each
        either way, as a guess that callers may break without the calls, naming the caller with them."""
        from adk_review.collect.git import collect_evidence
        from adk_review.judge import agents

        repo = self.shop(tmp_path, self.USERS.replace("return USERS[uid]", "return USERS.get(uid)"))
        evidence = collect_evidence(str(repo), BASE, "change")
        assert evidence["callers"] == (
            "- `shop/greet.py` calls `find_user()` from `shop/users.py`:\n"
            "   4 |\n   5 | def greet(uid):\n   6 |     try:\n   7 |         name = find_user(uid)\n"
            "   8 |     except KeyError:\n   9 |         return 'guest'\n"
            "  10 |     return name.title() + str(users.count())"
        ), "`count`, which the change left alone, is not shown"
        section = agents.for_the_guidelines(evidence["blast"], evidence["callers"])
        assert section.startswith("## Blast radius\n") and "\n## Callers the change left alone\n" in section
        assert "\n<<< callers " in section and "         name = find_user(uid)" in section, "fenced, as the change is"
        monkeypatch.setattr(agents, "CALLERS_CAP_CHARS", 60)
        assert "[… cut at 60 characters]" in agents.for_the_guidelines(evidence["blast"], evidence["callers"])

    def test_a_change_that_only_removes_lines_of_a_function_shows_its_callers(self, tmp_path: Path) -> None:
        """A guard the change deletes adds no line, yet each caller that relied on it may break."""
        from adk_review.collect.git import collect_evidence

        repo = self.shop(tmp_path, self.USERS.replace("    if uid < 0:\n        raise ValueError(uid)\n", ""))
        assert "`shop/greet.py` calls `find_user()`" in collect_evidence(str(repo), BASE, "change")["callers"]

    def test_a_call_in_the_changed_file_the_change_did_not_add_is_shown_too(self, tmp_path: Path) -> None:
        """Measured over ADK: a branch changed a private helper's parameters, each call to it in its own module, outside
        the lines the diff shows, and the section was empty. A call the change added is in the diff already."""
        from adk_review.collect.git import collect_evidence

        users = self.USERS + "\n\ndef name_of(uid):\n    return find_user(uid)\n"
        changed = (
            users.replace("return USERS[uid]", "return USERS.get(uid)")
            + "\n\ndef new(uid):\n    return find_user(uid)\n"
        )
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/users.py", users)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/users.py", changed)
        callers = collect_evidence(str(repo), BASE, "change")["callers"]
        assert callers.startswith("- `shop/users.py` calls `find_user()` from `shop/users.py`:\n"), callers
        assert "  15 |     return find_user(uid)" in callers and "  19 |" not in callers, (
            "the added call is in the diff"
        )

    def test_a_call_the_change_edited_below_its_first_line_is_in_the_diff_and_not_shown(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Read by review of the plan's fourth wave, and reproduced: a call was read by its first line alone, so one
        over several lines whose argument the change edited was shown as a caller the change left alone, and took a
        place among the calls shown from a caller no diff shows, which was counted as one more, not shown."""
        from adk_review.collect import change
        from adk_review.collect.git import collect_evidence

        first = "from shop.users import find_user\n\n\ndef first():\n    return find_user(\n        1,\n    )\n"
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/users.py", self.USERS)
        _committed(repo, "shop/first.py", first)
        _committed(repo, "shop/greet.py", self.GREET)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/users.py", self.USERS.replace("return USERS[uid]", "return USERS.get(uid)"))
        _committed(repo, "shop/first.py", first.replace("        1,\n", "        2,\n"))
        monkeypatch.setattr(change, "CALLS_SHOWN", 1)
        callers = collect_evidence(str(repo), BASE, "change")["callers"]
        assert callers.startswith("- `shop/greet.py` calls `find_user()` from `shop/users.py`:\n"), callers
        assert "shop/first.py" not in callers and "more use" not in callers, "the edited call is in the diff"

    def passed_on(self, tmp_path: Path, package: str) -> Path:
        """A repository whose `shop/__init__.py` is `package` and whose `shop/greet.py` imports `find_user` from the
        package, the branch `change` rewriting `shop/users.py`, where the function is."""
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", package)
        _committed(repo, "shop/users.py", self.USERS)
        _committed(repo, "shop/greet.py", self.GREET.replace("from shop.users import", "from shop import"))
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/users.py", self.USERS.replace("return USERS[uid]", "return USERS.get(uid)"))
        return repo

    def test_a_call_through_a_package_that_passes_the_function_on_is_shown_too(self, tmp_path: Path) -> None:
        """Read by review: a package's `__init__.py` that passes a function on is the common layout, and a call through
        `from shop import find_user` was not shown, where `callers` follows the same name `PASSED_ON` files deep."""
        from adk_review.collect.git import collect_evidence

        repo = self.passed_on(tmp_path, "from shop.users import find_user\n")
        callers = collect_evidence(str(repo), BASE, "change")["callers"]
        assert "- `shop/greet.py` calls `find_user()` from `shop/users.py`:\n" in callers, callers

    def test_a_package_the_heads_read_left_out_passes_nothing_on(self, tmp_path: Path, monkeypatch) -> None:
        """A floor, as the rest of the tree's reading is: the call through it is not shown, and nothing raises."""
        from adk_review.collect import git
        from adk_review.collect.git import collect_evidence

        repo = self.passed_on(tmp_path, "from shop.users import find_user\n" + "# padding\n" * 30)
        monkeypatch.setattr(git, "MAX_FILE_BYTES", 300)
        assert "shop/greet.py" not in collect_evidence(str(repo), BASE, "change")["callers"]

    def test_no_call_is_gathered_where_no_guideline_reads_it(self, tmp_path: Path) -> None:
        """The pre-push hook's profile runs no guideline: what it reads, and its time, stay as they were."""
        from adk_review.collect.git import collect_evidence

        repo = self.shop(tmp_path, self.USERS.replace("return USERS[uid]", "return USERS.get(uid)"))
        assert collect_evidence(str(repo), BASE, "change", guidelines=False).get("callers", "") == ""

    def test_a_guideline_is_sent_each_call_into_what_the_change_touched(self, tmp_path: Path, cli, asked) -> None:
        repo = self.shop(tmp_path, self.USERS.replace("return USERS[uid]", "return USERS.get(uid)"))
        cli.main([str(repo), "--head", "change", "--base", BASE, "--check", "guideline.correctness", "--no-verify"])
        instructions = [instruction for instruction, _turns in asked]
        assert instructions and all("## Callers the change left alone" in text for text in instructions), instructions
        assert all("   7 |         name = find_user(uid)" in text for text in instructions)


class TestWhatTheChangeCalls:
    """Each project function, class or parent method a line the change added calls or overrides, shown as the head
    defines it: the other way from the callers. Read by an outside audit and reproduced by a probe: a branch indexed
    `find_user(uid)["name"]`, where `find_user` returns None for an id it does not hold, and no model was shown
    `find_user`, whose file the change left alone."""

    USERS = (
        'USERS = {1: {"name": "ada"}}\n\n\ndef find_user(uid):\n    """The user, or None when no user has the id."""\n'
        "    return USERS.get(uid)\n"
    )
    PARENT = (
        "class Handler:\n    def handle(self, payload):\n"
        '        """Return a dict: the caller reads its keys."""\n        raise NotImplementedError\n\n'
        "    def parse(self, payload):\n"
        '        """The payload as a list, or None when it is empty."""\n        return list(payload) or None\n'
    )
    GREET = 'from shop.users import find_user\n\n\ndef greet(uid):\n    return find_user(uid)["name"]\n'
    SHOWN = (
        "- `shop/greet.py` calls `find_user()`, defined in `shop/users.py`:\n"
        "   4 | def find_user(uid):\n"
        '   5 |     """The user, or None when no user has the id."""\n'
        "   6 |     return USERS.get(uid)"
    )

    def shop(self, tmp_path: Path, changed: dict[str, str]) -> Path:
        """A repository whose branch `change` writes `changed`, its other files left alone."""
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/users.py", self.USERS)
        _committed(repo, "shop/base.py", self.PARENT)
        _git_in(repo, "checkout", "-q", "-b", "change")
        for path, text in changed.items():
            _committed(repo, path, text)
        return repo

    def test_the_guidelines_are_shown_the_function_an_added_line_calls_from_a_file_the_change_left_alone(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        from adk_review.collect.git import collect_evidence
        from adk_review.judge import agents

        evidence = collect_evidence(str(self.shop(tmp_path, {"shop/greet.py": self.GREET})), BASE, "change")
        assert evidence["callees"] == self.SHOWN
        section = agents.for_the_guidelines(evidence["blast"], evidence["callers"], evidence["callees"])
        assert "\n## What the change calls\n" in section and "\n<<< callees " in section, section
        assert "     return USERS.get(uid)" in section, "fenced, as the change is"
        monkeypatch.setattr(agents, "CALLEES_CAP_CHARS", 60)
        cut = agents.for_the_guidelines(evidence["blast"], evidence["callers"], evidence["callees"])
        assert "[… cut at 60 characters]" in cut

    def test_a_method_called_through_its_class_or_an_object_whose_class_a_line_says_is_shown(
        self, tmp_path: Path
    ) -> None:
        """Read by an outside audit, and reproduced: `User.from_dict(data)` and a call on a parameter typed `User`
        showed no definition, the calls through `self` alone followed. A call through any object whose class a line
        says is followed as `callers_of` follows one; what a call returns is never guessed."""
        from adk_review.collect.git import collect_evidence

        people = (
            "class User:\n    @classmethod\n    def from_dict(cls, data):\n"
            '        """A user, or None for empty data."""\n        return cls() if data else None\n\n'
            '    def name_of(self):\n        """The name, or None."""\n        return None\n'
        )
        greet = (
            "from shop.people import User\n\n\n"
            "def greet(data, other: User):\n    first = User.from_dict(data)\n"
            "    return first.name_of(), other.name_of()\n"
        )
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/people.py", people)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/greet.py", greet)
        callees = collect_evidence(str(repo), BASE, "change")["callees"]
        named = [line for line in callees.splitlines() if line.startswith("- ")]
        assert named == [
            "- `shop/greet.py` calls `User.from_dict()`, defined in `shop/people.py`:",
            "- `shop/greet.py` calls `User.name_of()`, defined in `shop/people.py`:",
        ], callees

    def test_a_comprehension_or_loop_variable_shows_no_method_of_a_locals_class(self, tmp_path: Path) -> None:
        """Read by review, and reproduced: `user = Admin()` then `[user.render() for user in items]` showed
        `Admin.render()` for each item's own `render`, a contract that was not the call's."""
        from adk_review.collect.git import collect_evidence

        models = 'class Admin:\n    def render(self):\n        """Raises for a guest."""\n        return \'a\'\n'
        page = (
            "from shop.models import Admin\n\n\n"
            "def show(items):\n    user = Admin()\n    rows = [user.render() for user in items]\n"
            "    for user in items:\n        rows.append(user.render())\n    return rows\n"
        )
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/models.py", models)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/page.py", page)
        callees = collect_evidence(str(repo), BASE, "change")["callees"]
        assert "Admin.render()" not in callees and "calls `Admin()`" in callees, callees

    def test_an_override_under_an_if_in_its_class_body_is_shown_its_parents_method(self, tmp_path: Path) -> None:
        """Read by review, and reproduced: the methods a class overrides were read from its body's top statements alone,
        so an override under an `if`, as google-genai writes 104 of them under `if not TYPE_CHECKING:`, showed no
        parent's contract."""
        from adk_review.collect.git import collect_evidence

        base = (
            'class Base:\n    def run(self):\n        """Return a dict: the caller reads its keys."""\n'
            "        return {}\n"
        )
        child = (
            "from typing import TYPE_CHECKING\n\nfrom shop.base import Base\n\n\nclass Child(Base):\n"
            "    if not TYPE_CHECKING:\n        def run(self):\n            return []\n"
        )
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/base.py", base)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/child.py", child)
        callees = collect_evidence(str(repo), BASE, "change")["callees"]
        assert "overrides `Base.run()`" in callees, callees

    def test_a_definition_is_shown_unless_the_diff_shows_every_line_it_would_show(self, tmp_path: Path) -> None:
        """Read by an outside audit, and reproduced: a change to the line above a function put its `def` line in the
        diff's context, and that alone hid it, though the `return None` a new call relied on was not shown."""
        from adk_review.collect.git import collect_evidence

        users = "TIMEOUT = 5\n\ndef find_user(uid):\n    if uid in USERS:\n        return USERS[uid]\n    return None\n"
        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "users.py", users + "\nUSERS = {}\n")
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "users.py", users.replace("= 5", "= 10") + "\nUSERS = {}\n")
        _committed(
            repo, "handler.py", "from users import find_user\n\n\ndef handle(uid):\n    return find_user(uid)['n']\n"
        )
        callees = collect_evidence(str(repo), BASE, "change")["callees"]
        assert "   6 |     return None" in callees, callees

    def test_a_function_called_through_its_module_is_shown_once_however_often_it_is_called(
        self, tmp_path: Path
    ) -> None:
        from adk_review.collect.git import collect_evidence

        twice = self.GREET + (
            "\n\ndef shout(uid):\n    from shop import users\n\n    return users.find_user(uid)['name'].upper()\n"
        )
        evidence = collect_evidence(str(self.shop(tmp_path, {"shop/greet.py": twice})), BASE, "change")
        assert evidence["callees"] == self.SHOWN

    def test_the_parent_method_a_change_overrides_and_one_it_calls_through_self_are_shown(self, tmp_path: Path) -> None:
        from adk_review.collect.git import collect_evidence

        orders = (
            "from shop.base import Handler\n\n\nclass Orders(Handler):\n    def handle(self, payload):\n"
            "        return len(self.parse(payload))\n"
        )
        evidence = collect_evidence(str(self.shop(tmp_path, {"shop/orders.py": orders})), BASE, "change")
        assert evidence["callees"] == (
            "- `shop/orders.py` overrides `Handler.handle()`, defined in `shop/base.py`:\n"
            "   2 |     def handle(self, payload):\n"
            '   3 |         """Return a dict: the caller reads its keys."""\n'
            "   4 |         raise NotImplementedError\n"
            "- `shop/orders.py` calls `Handler.parse()`, defined in `shop/base.py`:\n"
            "   6 |     def parse(self, payload):\n"
            '   7 |         """The payload as a list, or None when it is empty."""\n'
            "   8 |         return list(payload) or None"
        )

    def test_a_function_whose_lines_the_change_edited_is_in_the_diff_and_not_shown(self, tmp_path: Path) -> None:
        from adk_review.collect.git import collect_evidence

        edited = self.USERS.replace("return USERS.get(uid)", "return USERS[uid]")
        repo = self.shop(tmp_path, {"shop/users.py": edited, "shop/greet.py": self.GREET})
        assert collect_evidence(str(repo), BASE, "change")["callees"] == ""

    def test_a_definition_in_a_file_that_holds_a_private_key_is_named_and_never_shown(self, tmp_path: Path) -> None:
        from adk_review.collect.git import collect_evidence

        head, foot = "-----BEGIN RSA " + "PRIVATE KEY-----", "-----END RSA " + "PRIVATE KEY-----"
        keyed = self.USERS + f'\n\nKEY = """\n{head}\n{"FAKEKEYBODY" + "A" * 53}\n{foot}\n"""\n'
        repo = tmp_path / "keyed"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/users.py", keyed)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/greet.py", self.GREET)
        callees = collect_evidence(str(repo), BASE, "change")["callees"]
        assert callees == (
            "- `shop/greet.py` calls `find_user()`, defined in `shop/users.py`, "
            "a file that holds a private key: not shown"
        )

    def test_a_long_definition_and_many_definitions_are_cut_and_counted(self, tmp_path: Path, monkeypatch) -> None:
        from adk_review.collect import change
        from adk_review.collect.git import collect_evidence

        both = self.GREET.replace("from shop.users", "from shop.base import Handler\nfrom shop.users") + (
            "\n\nclass Orders(Handler):\n    def handle(self, payload):\n        return self.parse(payload)\n"
        )
        repo = self.shop(tmp_path, {"shop/greet.py": both})
        monkeypatch.setattr(change, "CALLEES_SHOWN", 1)
        monkeypatch.setattr(change, "CALLEE_LINES", 2)
        assert collect_evidence(str(repo), BASE, "change")["callees"] == (
            "- `shop/greet.py` calls `find_user()`, defined in `shop/users.py`:\n"
            "   4 | def find_user(uid):\n"
            '   5 |     """The user, or None when no user has the id."""\n'
            "     | … 1 more line, not shown\n"
            "- 2 more definitions the change calls or overrides, not shown"
        )

    def test_what_the_source_calls_comes_before_what_a_test_calls(self, tmp_path: Path, monkeypatch) -> None:
        """Measured on this repository's own history: the tests' calls took three of the eight places, before calls
        from the source the correctness and security guidelines judge, by path alone."""
        from adk_review.collect import change
        from adk_review.collect.git import collect_evidence

        test = "from shop.base import Handler\n\n\ndef test_parse():\n    assert Handler().parse([1]) == [1]\n"
        repo = self.shop(tmp_path, {"tests/test_a.py": test, "zz/greet.py": self.GREET})
        monkeypatch.setattr(change, "CALLEES_SHOWN", 1)
        assert collect_evidence(str(repo), BASE, "change")["callees"].startswith(
            "- `zz/greet.py` calls `find_user()`, defined in `shop/users.py`:\n"
        )

    def test_a_debug_log_holds_no_credential_from_what_the_change_calls(self, tmp_path: Path, cli) -> None:
        """Read by review, and reproduced: the checks node wrote the section into the session's state, and ADK's debug
        plugin logged that change of state with a helper's key in the clear, though the model was sent it redacted."""
        key = "AKIA" + "IOSFODNN7" + "EXAMPLE"  # joined: the push check reads every commit
        users = self.USERS.replace("    return USERS.get(uid)\n", f'    token = "{key}"\n    return USERS.get(uid)\n')
        repo = tmp_path / "keyed"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/users.py", users)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/greet.py", self.GREET)
        log = tmp_path / "debug.yaml"
        argv = [str(repo), "--head", "change", "--base", BASE, "--check", "guideline.correctness", "--no-verify"]
        cli.main([*argv, "--debug-log", str(log)])
        written = log.read_text(encoding="utf-8")
        assert "find_user" in written and key not in written

    def test_a_class_listing_a_parent_many_times_reads_each_class_once(self, tmp_path: Path, monkeypatch) -> None:
        """Read by review, and reproduced: `class A(A, A, ...)` multiplied the classes read at every level, 177 s of
        gathering at forty, before any model call."""
        from adk_review.collect import change
        from adk_review.collect.git import collect_evidence

        bases = ", ".join(["A"] * 8)
        looped = f"class A({bases}):\n    def run(self):\n        return self.missing()\n"
        calls: list[int] = []
        real = change._resolved
        monkeypatch.setattr(change, "_resolved", lambda *args: calls.append(1) or real(*args))
        collect_evidence(str(self.shop(tmp_path, {"shop/looped.py": looped})), BASE, "change")
        assert len(calls) < 100, len(calls)

    def test_a_definition_whose_signature_the_diff_does_not_show_is_shown(self, tmp_path: Path) -> None:
        """Read by review, and reproduced: one method edited far below its class's first line put the class's span in
        the diff, so a new call building the class was shown neither `class Account` nor its docstring."""
        from adk_review.collect.git import collect_evidence

        methods = "".join(f"    def m{i}(self):\n        return {i}\n\n" for i in range(12))
        account = (
            'class Account:\n    """An account; its balance in cents, an int."""\n\n'
            f"{methods}    def total(self):\n        return self.balance\n"
        )
        repo = tmp_path / "account"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/account.py", account)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/account.py", account.replace("return self.balance", "return self.balance * 1"))
        _committed(
            repo, "shop/open.py", "from shop.account import Account\n\n\ndef open_account():\n    return Account()\n"
        )
        callees = collect_evidence(str(repo), BASE, "change")["callees"]
        assert "calls `Account()`, defined in `shop/account.py`" in callees, callees

    def test_a_definition_the_diff_shows_whole_is_not_shown_again(self, tmp_path: Path) -> None:
        """Read by review, and reproduced: a function added right below `find_user` and calling it showed
        `find_user` whole as the diff's context, and the section took one of its places for it again."""
        from adk_review.collect.git import collect_evidence

        below = self.USERS + "\n\ndef greet(uid):\n    return find_user(uid)['name']\n"
        repo = self.shop(tmp_path, {"shop/users.py": below})
        assert collect_evidence(str(repo), BASE, "change")["callees"] == ""

    def test_a_name_the_function_binds_itself_is_not_read_as_the_modules(self, tmp_path: Path) -> None:
        """Read by review, and reproduced: a parameter named as a module-level function was shown that function's
        contract, which the call never reaches."""
        from adk_review.collect.git import collect_evidence

        shadowed = (
            "from shop.users import find_user\n\n\ndef greet(uid, find_user):\n    return find_user(uid)['name']\n"
        )
        repo = self.shop(tmp_path, {"shop/greet.py": shadowed})
        assert collect_evidence(str(repo), BASE, "change")["callees"] == ""

    def test_only_the_definitions_shown_are_read_for_a_private_key(self, tmp_path: Path, monkeypatch) -> None:
        """Read by review, and measured: every distinct definition was rendered, its file read for a key, before the
        list was cut to its eight: 13 s for a change calling 3,000 functions."""
        from adk_review.collect import change
        from adk_review.collect.git import collect_evidence

        helpers = "".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(10))
        calls = "from shop.helpers import " + ", ".join(f"f{i}" for i in range(10)) + "\n\n\ndef run():\n"
        calls += "".join(f"    f{i}()\n" for i in range(10))
        repo = tmp_path / "many"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/helpers.py", helpers)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/run.py", calls)
        read: list[str] = []
        real = change.holds_private_key
        monkeypatch.setattr(change, "holds_private_key", lambda text: read.append(text) or real(text))
        monkeypatch.setattr(change, "CALLEES_SHOWN", 2)
        callees = collect_evidence(str(repo), BASE, "change")["callees"]
        assert callees.endswith("- 8 more definitions the change calls or overrides, not shown"), callees
        assert sum(text.startswith("def f0():") for text in read) <= 2, "the helpers' file, once a definition shown"

    def test_nothing_is_gathered_where_no_guideline_reads_it(self, tmp_path: Path) -> None:
        from adk_review.collect.git import collect_evidence

        repo = self.shop(tmp_path, {"shop/greet.py": self.GREET})
        assert collect_evidence(str(repo), BASE, "change", guidelines=False).get("callees", "") == ""

    def test_a_guideline_and_a_verifier_are_sent_what_the_change_calls(self, tmp_path: Path, cli, asked) -> None:
        from adk_review.judge import verify

        repo = self.shop(tmp_path, {"shop/greet.py": self.GREET})
        cli.main([str(repo), "--head", "change", "--base", BASE, "--check", "guideline.correctness", "--no-verify"])
        instructions = [instruction for instruction, _turns in asked]
        assert instructions and all("## What the change calls" in text for text in instructions), instructions
        assert all("   6 |     return USERS.get(uid)" in text for text in instructions)
        assert "## What the change calls" in verify.calls("", self.SHOWN)

    REPOSITORY = "class Repository:\n    def save(self, item):\n        return None\n\n\nclass Blog:\n    pass\n"
    GENERIC = (
        ("a type hint", "def f(repo: Repository[Blog]):\n    return repo.save(1)\n", "Repository.save"),
        ("an assignment", "def f():\n    repo = Repository[Blog]()\n    return repo.save(1)\n", "Repository.save"),
        ("a call on what it makes", "def f():\n    return Repository[Blog]().save(1)\n", "Repository.save"),
        ("a call of the class", "def f():\n    return Repository[Blog]()\n", "Repository"),
    )

    @staticmethod
    def _callees(files: dict[str, str], path: str) -> str:
        """What `callees_of` shows where the change added every line of `path`."""
        from adk_review.collect import change
        from adk_review.core.rules import Tree

        added = frozenset(range(1, files[path].count("\n") + 2))
        return change.callees_of(Tree(files.keys(), files), [{"path": path, "added_at": added, "diff": ""}])

    @pytest.mark.parametrize(("case", "text", "label"), GENERIC, ids=[case[0] for case in GENERIC])
    def test_a_generic_class_named_by_a_hint_or_a_call_is_the_class_it_subscripts(
        self, case: str, text: str, label: str
    ) -> None:
        """Read by review, and reproduced: a base `Repository[Blog]` was read as `Repository`, but a hint, a call and
        an assignment naming the same generic class read as no class, so a typed repository's method showed no
        contract. Each reads the class it subscripts, as `typing.get_origin` does."""
        shown = self._callees({"r.py": self.REPOSITORY, "u.py": "from r import Blog, Repository\n\n\n" + text}, "u.py")
        assert f"calls `{label}()`" in shown, (case, shown)

    def test_a_hint_in_a_class_body_under_type_checking_types_the_attribute(self) -> None:
        """Read by review, and reproduced: a class's `bill: Billing` gave `self.bill` its class, but not under
        `if TYPE_CHECKING:`, where a hint is often written, though a name's hint there did. The class body is read as a
        function's is."""
        files = {
            "b.py": "class Billing:\n    def pay(self, amount):\n        return None\n",
            "s.py": "from typing import TYPE_CHECKING\n\nfrom b import Billing\n\n\nclass Shop:\n"
            "    if TYPE_CHECKING:\n        bill: Billing\n\n    def buy(self):\n        return self.bill.pay(1)\n",
        }
        assert "calls `Billing.pay()`" in self._callees(files, "s.py")

    def test_a_class_method_called_through_its_modules_name_shows_its_definition(self) -> None:
        """Read by an outside audit, and reproduced: `users.User.from_dict(d)` named a class by its module, and no
        method was shown, the class's own or the one it inherits."""
        users = (
            "class Base:\n    @classmethod\n    def from_dict(cls, d):\n        return cls()\n\n\n"
            "class User(Base):\n    @classmethod\n    def make(cls):\n        return cls()\n"
        )
        app = "import users\n\n\ndef go(d):\n    return users.User.from_dict(d), users.User.make()\n"
        shown = self._callees({"users.py": users, "app.py": app}, "app.py")
        assert "calls `Base.from_dict()`" in shown and "calls `User.make()`" in shown, shown

    def test_an_outer_functions_parameter_called_in_a_nested_scope_is_no_module_function(self) -> None:
        """Read by an outside audit, and reproduced: a parameter of an enclosing function, called in a nested `def` or
        a lambda, was read as the module's function of that name, whose contract it was shown. A nested scope sees
        each enclosing function's names. 18 such calls in pydantic."""
        app = (
            "from users import find_user\n\n\ndef run(find_user, items):\n    def inner(x):\n"
            "        return find_user(x)\n\n    each = lambda x: find_user(x)\n"
            "    return [inner(i) for i in items], [each(i) for i in items]\n"
        )
        shown = self._callees({"users.py": "def find_user(uid):\n    return None\n", "app.py": app}, "app.py")
        assert "find_user" not in shown, shown

    def test_a_call_on_a_name_each_branch_assigns_its_own_class_shows_each_method(self) -> None:
        """Read by review, and reproduced: `Email()` in one branch and `Sms()` in the other, and the call on the name
        showed one class's method, the first that held it, where the other's `return None` was the contract the new
        line could break. Each class is looked up on its own, as the callers are."""
        files = {
            "n.py": "class Email:\n    def send(self, text):\n        return None\n\n\n"
            "class Sms:\n    def send(self, text):\n        return {}\n",
            "u.py": "from n import Email, Sms\n\n\ndef notify(flag):\n    if flag:\n        s = Email()\n"
            "    else:\n        s = Sms()\n    return s.send('x')\n",
        }
        shown = self._callees(files, "u.py")
        assert "calls `Email.send()`" in shown and "calls `Sms.send()`" in shown, shown


class TestCallsIntoAChangedMethod:
    """Each call the change left alone into a method it changed, as into a module-level function: measured over 150
    recent commits of three repositories, methods were 49% to 65% of the functions a change touched, and none of their
    callers was shown. A call is followed where its object's class is known without running anything: `self` in the
    class or a class deriving from it, the class itself, an object a project class's call made in the same function, or
    a `self` attribute one made; a call on anything else is never guessed by its name."""

    BILLING = (
        "class Billing:\n    def __init__(self):\n        self.total = 0\n\n"
        "    def charge(self, cents):\n        self.total += cents\n        return self.total\n\n"
        "    def charge_twice(self, cents):\n        self.charge(cents)\n        return self.charge(cents)\n\n\n"
        "class Store(Billing):\n    def sell(self):\n        return self.charge(100)\n"
    )
    CHECKOUT = (
        "from shop.billing import Billing\n\n\n"
        "def pay(cents):\n    bill = Billing()\n    return bill.charge(cents)\n\n\n"
        "def quick(cents):\n    return Billing().charge(cents)\n\n\n"
        "class Cart:\n    def __init__(self):\n        self.billing = Billing()\n\n"
        "    def close(self, cents):\n        return self.billing.charge(cents)\n\n\n"
        "def unknown(thing):\n    return thing.charge(1)\n"
    )

    def test_each_call_into_a_changed_method_whose_class_is_known_is_shown(self, tmp_path: Path, monkeypatch) -> None:
        from adk_review.collect import change
        from adk_review.collect.git import collect_evidence

        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/billing.py", self.BILLING)
        _committed(repo, "shop/checkout.py", self.CHECKOUT)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/billing.py", self.BILLING.replace("self.total += cents\n", "self.total += cents * 2\n"))
        monkeypatch.setattr(change, "CALLS_SHOWN", 10)
        callers = collect_evidence(str(repo), BASE, "change")["callers"]
        assert callers.count("calls `Billing.charge()` from `shop/billing.py`") == 6, callers
        for call in (
            "self.charge(cents)",
            "self.charge(100)",
            "bill.charge(cents)",
            "Billing().charge(cents)",
            "self.billing.charge(cents)",
        ):
            assert call in callers, call
        assert "thing.charge(1)" not in callers, "an object of a class no line names is never guessed"

    TYPED = (
        "from typing import Optional\n\nfrom shop.billing import Billing\n\n\n"
        "def given(bill: Billing):\n    return bill.charge(1)\n\n\n"
        "def maybe(bill: 'Billing | None'):\n    return bill.charge(2)\n\n\n"
        "def optional(bill: Optional[Billing]):\n    return bill.charge(3)\n\n\n"
        "def declared(make):\n    bill: Billing = make()\n    return bill.charge(4)\n\n\n"
        "def reset(flag):\n    bill = Billing()\n    if flag:\n        bill = None\n    return bill.charge(5)\n\n\n"
        "class Runner:\n    bill: Billing\n\n    def go(self):\n        return self.bill.charge(6)\n\n\n"
        "class Lazy:\n    def __init__(self):\n        self.bill = Billing()\n\n    def stop(self):\n"
        "        self.bill = None\n\n    def go(self):\n        return self.bill.charge(7)\n\n\n"
        "def untyped(bill):\n    return bill.charge(8)\n"
    )

    def test_a_call_on_an_object_whose_class_a_type_hint_or_any_assignment_says_is_shown(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Read by an outside audit, and reproduced: of seven calls into a changed method, each on an object a line
        says the class of, one was shown: a parameter or a name typed by a hint, a class's own annotation, and a name or
        a `self` attribute a later line set to None were never read. Counted over six repositories: hints and every
        assignment resolve 782 calls on an object to a project's method beside the 2,187 resolved before, 12 of 12
        sampled right. A name no line types is still never guessed."""
        from adk_review.collect import change
        from adk_review.collect.git import collect_evidence

        repo = tmp_path / "shop"
        repo.mkdir()
        _git_in(repo, "init", "-q", "-b", BASE)
        _committed(repo, "shop/__init__.py", "")
        _committed(repo, "shop/billing.py", self.BILLING)
        _committed(repo, "shop/typed.py", self.TYPED)
        _git_in(repo, "checkout", "-q", "-b", "change")
        _committed(repo, "shop/billing.py", self.BILLING.replace("self.total += cents\n", "self.total += cents * 2\n"))
        monkeypatch.setattr(change, "CALLS_SHOWN", 20)
        callers = collect_evidence(str(repo), BASE, "change")["callers"]
        for number in range(1, 8):
            assert f"bill.charge({number})" in callers, (number, callers)
        assert "bill.charge(8)" not in callers, "a parameter no hint types is never guessed"

    def _callers(self, tmp_path: Path, monkeypatch, files: dict[str, str], changed: dict[str, str]) -> str:
        from adk_review.collect import change
        from adk_review.collect.git import collect_evidence

        repo = tmp_path / "shop"
        repo.mkdir(parents=True)
        _git_in(repo, "init", "-q", "-b", BASE)
        for path, text in {"shop/__init__.py": "", **files}.items():
            _committed(repo, path, text)
        _git_in(repo, "checkout", "-q", "-b", "change")
        for path, text in changed.items():
            _committed(repo, path, text)
        monkeypatch.setattr(change, "CALLS_SHOWN", 20)
        evidence = collect_evidence(str(repo), BASE, "change")
        assert evidence["status"] == "success", evidence
        return evidence["callers"]

    def test_a_changed_method_under_an_if_in_its_class_body_gets_its_callers(self, tmp_path: Path, monkeypatch) -> None:
        """Read by review, and reproduced: the methods a change touched were read from a class body's top statements
        alone, so a change to one under an `if` showed no caller."""
        billing = (
            "import sys\n\n\nclass Billing:\n    if sys.version_info >= (3, 0):\n"
            "        def charge(self, cents):\n            return cents\n"
        )
        use = "from shop.billing import Billing\n\n\ndef pay():\n    return Billing().charge(1)\n"
        callers = self._callers(
            tmp_path,
            monkeypatch,
            {"shop/billing.py": billing, "shop/use.py": use},
            {"shop/billing.py": billing.replace("return cents", "return cents * 2")},
        )
        assert "Billing().charge(1)" in callers, callers

    def test_a_changed_function_a_package_passes_on_gets_the_calls_through_the_package(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Found by cross-checking against codegraph 0.2.10: `from shop.tools import spin`, where the package's
        `__init__.py` runs `from .spin import spin`, was read as the submodule `spin.py`, where Python takes the
        function, so a change to the function showed none of the calls made through the package."""
        spin = "def spin(n):\n    return n\n"
        files = {
            "shop/tools/__init__.py": "from .spin import spin\n",
            "shop/tools/spin.py": spin,
            "shop/use.py": "from shop.tools import spin\n\n\ndef go():\n    return spin(1)\n",
        }
        callers = self._callers(
            tmp_path, monkeypatch, files, {"shop/tools/spin.py": spin.replace("return n", "return n * 2")}
        )
        assert "return spin(1)" in callers, callers

    def test_a_call_on_a_name_the_module_defines_after_importing_it_is_no_caller_of_the_import(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Read by an outside audit, and reproduced: `from shop.other import helper`, then a `def helper` of the
        module's own, which the change left alone, and each call on `helper` read as one into the import's function,
        where Python runs the module's own."""
        other = "def helper(x):\n    return x\n"
        app = "from shop.other import helper\n\n\ndef helper(x):\n    return 2\n\n\ndef go():\n    return helper(1)\n"
        files = {"shop/other.py": other, "shop/app.py": app}
        callers = self._callers(
            tmp_path, monkeypatch, files, {"shop/other.py": other.replace("return x", "return x * 2")}
        )
        assert "return helper(1)" not in callers, callers

    def test_a_class_method_called_through_its_modules_name_gets_its_callers_once(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Read by an outside audit, and reproduced: `users.User.from_dict(d)` named a method of `User` by its module,
        and the class of no such object was read, so a change to a base's `from_dict` showed none of those calls; a
        method the class defines itself was found by its spelled name alone. 107 such calls over twelve codebases."""
        users = (
            "class Base:\n    @classmethod\n    def from_dict(cls, d):\n        return cls()\n\n\n"
            "class User(Base):\n    @classmethod\n    def make(cls):\n        return cls()\n"
        )
        app = "from shop import users\n\n\ndef go(d):\n    return users.User.from_dict(d), users.User.make()\n"
        files = {"shop/users.py": users, "shop/app.py": app}
        inherited = self._callers(
            tmp_path / "a", monkeypatch, files, {"shop/users.py": users.replace("return cls()", "return cls(d)", 1)}
        )
        own = self._callers(
            tmp_path / "b",
            monkeypatch,
            files,
            {"shop/users.py": users.replace("return cls()\n", "return cls(1)\n").replace("cls(1)", "cls()", 1)},
        )
        assert inherited.count("users.User.from_dict(d)") == 1, inherited
        assert own.count("users.User.make()") == 1, own

    def test_a_call_on_a_name_the_calling_function_binds_itself_is_no_caller(self, tmp_path: Path, monkeypatch) -> None:
        """Read by review, and measured over eleven codebases: a call on a parameter or a local named like an imported
        function, `base_line(item.line)` in a function whose parameter `base_line` is a callable, or a pytest fixture's
        value, was a caller of the imported function, where Python calls the local: 78 such calls, 16 in this
        repository. The callees already read a function's own names so."""
        diff = "def base_line(n):\n    return n\n"
        ruff = (
            "from shop.diff import base_line\n\n\ndef marked(item, base_line):\n    return base_line(item)\n\n\n"
            "def plain(item):\n    return base_line(item)\n"
        )
        files = {"shop/diff.py": diff, "shop/ruff.py": ruff}
        callers = self._callers(
            tmp_path, monkeypatch, files, {"shop/diff.py": diff.replace("return n", "return n + 1")}
        )
        assert "return base_line(item)" in callers and callers.count("base_line(item)") == 1, callers

    def test_a_call_on_a_class_by_its_name_in_its_own_module_is_shown_once(self, tmp_path: Path, monkeypatch) -> None:
        """Read by review: `Billing.charge()` in the class's own module was read by the name map and by the method
        lookup alike, and shown twice, taking a place another caller would have: 2,135 calls over twelve codebases."""
        billing = (
            "class Billing:\n    @staticmethod\n    def charge(cents):\n        return cents\n\n\n"
            "def pay():\n    return Billing.charge(1)\n"
        )
        callers = self._callers(
            tmp_path,
            monkeypatch,
            {"shop/billing.py": billing},
            {"shop/billing.py": billing.replace("return cents", "return cents * 2")},
        )
        assert callers.count("Billing.charge(1)") == 1, callers

    def test_a_call_through_a_name_its_module_imports_after_the_def_is_no_caller_of_the_def(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Read by review: the callers followed a name until a touched function, where the callees follow it to the
        module's last binding of it. With `def f` and then `from shop.fast import f`, a call through the module runs
        the import's `f`, so a change to the `def` has no caller there."""
        lib = "def f(a):\n    return a\n\n\nfrom shop.fast import f\n"
        files = {
            "shop/fast.py": "def f(a):\n    return a\n",
            "shop/lib.py": lib,
            "shop/use.py": "from shop.lib import f\n\n\ndef pay():\n    return f(1)\n",
        }
        callers = self._callers(tmp_path, monkeypatch, files, {"shop/lib.py": lib.replace("return a", "return a * 2")})
        assert "return f(1)" not in callers, callers

    def test_a_changed_function_under_a_block_at_a_modules_top_gets_its_callers(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """A function defined under an `if` at a module's top is read where its definitions are: a change to it shows
        the calls the change left alone into it."""
        lib = "import sys\n\nif sys.version_info >= (3, 0):\n    def total(n):\n        return n\n"
        use = "from shop.lib import total\n\n\ndef pay():\n    return total(1)\n"
        callers = self._callers(
            tmp_path,
            monkeypatch,
            {"shop/lib.py": lib, "shop/use.py": use},
            {"shop/lib.py": lib.replace("return n", "return n * 2")},
        )
        assert "return total(1)" in callers, callers

    def test_a_class_under_a_block_at_a_modules_top_is_known_in_its_own_module(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Read by review, and reproduced: a class defined under an `if` at a module's top was followed from another
        module, but a call in its own module on an object it made was not, its module's own names read from the
        module's direct statements alone (11 such call sites in anyio, aiohttp, textual and pygments)."""
        lib = (
            "import sys\n\nif sys.version_info >= (3, 0):\n    class Billing:\n        def charge(self, cents):\n"
            "            return cents\n\n\ndef pay():\n    bill = Billing()\n    return bill.charge(1)\n"
        )
        callers = self._callers(
            tmp_path,
            monkeypatch,
            {"shop/lib.py": lib},
            {"shop/lib.py": lib.replace("return cents", "return cents * 2")},
        )
        assert "bill.charge(1)" in callers, callers

    def test_a_type_hint_of_any_length_ends_no_review_and_is_read_where_no_map_was_built(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Read by review, and reproduced: a union of 1,200 members in a file the change left alone, which Python
        parses, raised a RecursionError as its members were read, and the review ended unfinished, exit 3. codegraph
        reads a union of no more nodes than its `PARTS`; the reviewer's own reading, where no map was built, reads it
        whole."""
        from adk_review.collect import codemap

        many = " | ".join(["Billing"] * 1200)
        typed = f"from shop.billing import Billing\n\n\ndef pay(bill: {many}):\n    return bill.charge(1)\n\n\n"
        typed += f"def owe(bill: '{many}'):\n    return bill.charge(2)\n"
        files = {"shop/billing.py": self.BILLING, "shop/use.py": typed}
        changed = {"shop/billing.py": self.BILLING.replace("self.total += cents\n", "self.total += cents * 2\n")}
        self._callers(tmp_path / "mapped", monkeypatch, files, changed)

        def broken(*_args: object) -> str:
            raise RuntimeError("codegraph failed")

        monkeypatch.setattr(codemap, "uses_text", broken)
        callers = self._callers(tmp_path / "unmapped", monkeypatch, files, changed)
        assert "bill.charge(1)" in callers and "bill.charge(2)" in callers, callers

    def test_a_call_on_a_name_each_branch_assigns_its_own_class_reaches_both(self, tmp_path: Path, monkeypatch) -> None:
        """Read by review, and reproduced: `sender = Email()` in one branch and `Sms()` in the other, the first class
        that defined `send` decided, and a change to the other class's `send` showed no caller."""
        senders = (
            "class Email:\n    def send(self, to):\n        return to\n\n\n"
            "class Sms:\n    def send(self, to):\n        return to\n"
        )
        use = (
            "from shop.senders import Email, Sms\n\n\n"
            "def notify(to, by_mail):\n    if by_mail:\n        sender = Email()\n    else:\n        sender = Sms()\n"
            "    return sender.send(to)\n"
        )
        for changed in ("Email", "Sms"):
            edited = senders.replace(
                f"class {changed}:\n    def send(self, to):\n        return to\n",
                f"class {changed}:\n    def send(self, to):\n        return [to]\n",
            )
            callers = self._callers(
                tmp_path / changed,
                monkeypatch,
                {"shop/senders.py": senders, "shop/use.py": use},
                {"shop/senders.py": edited},
            )
            assert "sender.send(to)" in callers, (changed, callers)

    def test_a_loop_or_comprehension_variable_is_never_given_a_locals_class(self, tmp_path: Path, monkeypatch) -> None:
        """Read by review, and reproduced: `bill = Billing()` then `[bill.charge(1) for bill in others]` read the
        comprehension's `bill`, another object, as a Billing; so did a `for` loop's variable and a lambda's parameter
        of the same name."""
        use = (
            "from shop.billing import Billing\n\n\n"
            "def run(others):\n    bill = Billing()\n    done = [bill.charge(1) for bill in others]\n"
            "    for bill in others:\n        bill.charge(2)\n"
            "    return done, list(map(lambda bill: bill.charge(3), others))\n\n\n"
            "def stars():\n    bill = Billing()\n"
            "    return (lambda *bill: bill.charge(4)), (lambda **bill: bill.charge(5))\n"
        )
        changed = self.BILLING.replace("self.total += cents\n", "self.total += cents * 2\n")
        callers = self._callers(
            tmp_path, monkeypatch, {"shop/billing.py": self.BILLING, "shop/use.py": use}, {"shop/billing.py": changed}
        )
        assert not any(f"bill.charge({n})" in callers for n in (1, 2, 3, 4, 5)), callers

    def test_a_loop_rebinds_its_variable_inside_it_alone(self, tmp_path: Path, monkeypatch) -> None:
        """Read by review, and reproduced: a loop anywhere in a function read its variable as unknown everywhere, so
        `client = MockClient()` then `await client.connect()`, beside a later `for i, client in enumerate(...)`, lost
        its caller (ruview), and so did a parameter typed `Billing` beside a later loop over the same name."""
        use = (
            "from shop.billing import Billing\n\n\n"
            "def before(others):\n    for bill in others:\n        pass\n"
            "    bill = Billing()\n    return bill.charge(11)\n"
            "\n\ndef typed(bill: Billing, others):\n    bill.charge(12)\n"
            "    for bill in others:\n        bill.charge(14)\n"
            "\n\ndef pairs(others):\n    bill = Billing()\n    bill.charge(13)\n"
            "    for i, bill in enumerate(others):\n        bill.charge(15)\n"
        )
        changed = self.BILLING.replace("self.total += cents\n", "self.total += cents * 2\n")
        callers = self._callers(
            tmp_path, monkeypatch, {"shop/billing.py": self.BILLING, "shop/use.py": use}, {"shop/billing.py": changed}
        )
        assert all(f"bill.charge({n})" in callers for n in (11, 12, 13)), callers
        assert callers.count("- `shop/use.py` calls") == 3, "the calls inside a loop, 14 and 15, are not listed"

    def test_a_call_each_branch_may_send_to_a_touched_method_is_listed_under_each(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """Read by review, and reproduced: a change to both `Email.send` and `Sms.send` listed `sender.send(to)`, where
        `sender` is an Email or an Sms, under one of them alone."""
        senders = (
            "class Email:\n    def send(self, to):\n        return to\n\n\n"
            "class Sms:\n    def send(self, to):\n        return to\n"
        )
        use = (
            "from shop.senders import Email, Sms\n\n\n"
            "def notify(to, by_mail):\n    if by_mail:\n        sender = Email()\n    else:\n        sender = Sms()\n"
            "    return sender.send(to)\n"
        )
        callers = self._callers(
            tmp_path,
            monkeypatch,
            {"shop/senders.py": senders, "shop/use.py": use},
            {"shop/senders.py": senders.replace("return to\n", "return [to]\n")},
        )
        # `sender` is an Email or an Sms, so the call may run either (codegraph 0.5.0's candidates).
        assert "may call `Email.send()`" in callers and "may call `Sms.send()`" in callers, callers
        assert callers.count("sender.send(to)") == 2, callers


class TestWhereAMemberIsDefined:
    """Where a class's member is defined, as `_method` answers for the callers and callees shown: as Python finds it on
    an object, each case run as real modules and agreed with codegraph's session as golden cases both tools hold. A
    diamond answers the first base's, as Python's order picks it; a base outside the repository answers nothing. The
    search goes level by level, which differs from Python's order where a later base defines what an earlier base
    inherits: measured, 3 of 1,170 lookups over ten codebases, none in project code."""

    BASE = "class A:\n    def run(self):\n        return 1\n\n\n"
    CASES = (
        ("a class variable hides a base's method", BASE + "class B(A):\n    run = None\n", "B", None),
        (
            "a staticmethod hides a base's method",
            "def helper():\n    return 2\n\n\n" + BASE + "class B(A):\n    run = staticmethod(helper)\n",
            "B",
            None,
        ),
        (
            "an attribute a method sets leaves a base's method its contract",
            BASE + "class B(A):\n    def __init__(self):\n        self.run = len\n",
            "B",
            "A.run",
        ),
        (
            "a method six levels up",
            BASE + "".join(f"class B{i}({'A' if i == 1 else f'B{i - 1}'}):\n    pass\n\n\n" for i in range(1, 7)),
            "B6",
            "A.run",
        ),
        (
            "a method under an if in the class body",
            "import sys\n\n\nclass A:\n    if sys.version_info >= (3, 0):\n"
            "        def run(self):\n            return 1\n",
            "A",
            "A.run",
        ),
        (
            "a class defined twice, the second without the method",
            BASE + "class A:\n    def go(self):\n        return 2\n",
            "A",
            None,
        ),
        ("an own method beside a base's", BASE + "class B(A):\n    def run(self):\n        return 2\n", "B", "B.run"),
        (
            "a method of a generic base",
            "from typing import Generic, TypeVar\n\nT = TypeVar('T')\n\n\n"
            + BASE.replace("class A:", "class A(Generic[T]):")
            + "class B(A[int]):\n    pass\n",
            "B",
            "A.run",
        ),
        (
            "a method only a type checker reads",
            "from typing import TYPE_CHECKING\n\n\n"
            + BASE
            + "class B(A):\n    if TYPE_CHECKING:\n        def run(self) -> int: ...\n",
            "B",
            "A.run",
        ),
        (
            "a method only a type checker reads, typing imported by another name",
            "import typing as t\n\n\n"
            + BASE
            + "class B(A):\n    if t.TYPE_CHECKING:\n        def run(self) -> int: ...\n",
            "B",
            "A.run",
        ),
        (
            "a method the class wraps by its own name",
            BASE + "class B(A):\n    def run(cls):\n        return 2\n\n    run = classmethod(run)\n",
            "B",
            "B.run",
        ),
        ("a bare annotation hides nothing", BASE + "class B(A):\n    run: int\n", "B", "A.run"),
        (
            "a method the class deletes",
            BASE + "class B(A):\n    def run(self):\n        return 2\n\n    del run\n",
            "B",
            "A.run",
        ),
        (
            "a class variable under an if hides nothing",
            BASE + "import sys\n\n\nclass B(A):\n    if sys.version_info >= (3, 0):\n        run = None\n",
            "B",
            "A.run",
        ),
        (
            "an import in the class body hides a base's method",
            BASE + "class B(A):\n    from os import sep as run\n",
            "B",
            None,
        ),
        (
            "a loop's variable in the class body hides a base's method",
            BASE + "class B(A):\n    for run in (1, 2):\n        pass\n",
            "B",
            None,
        ),
        (
            "a setter of a base's property",
            "class A:\n    @property\n    def run(self):\n        return 1\n\n\n"
            "class B(A):\n    @A.run.setter\n    def run(self, value):\n        pass\n",
            "B",
            "A.run",
        ),
    )

    @pytest.mark.parametrize(("case", "text", "cls", "expected"), CASES, ids=[case[0] for case in CASES])
    def test_a_member_is_found_where_python_finds_it(
        self, case: str, text: str, cls: str, expected: str | None
    ) -> None:
        """Read by cross-checking against codegraph's `lookup` and CPython: a class variable or a staticmethod hid
        nothing, so a call on the class read as a call into its base's method; a method six levels up, or under an `if`
        in the class body, was not found; and of a class defined twice, the first answered, where Python binds the
        second. An attribute a method sets on `self` leaves a base's method its contract, as measured: each such
        attribute in seven libraries wrapped the method."""
        method = self._method(text, cls, "run")
        assert (f"{method[2]}.{method[1].name}" if method else None) == expected, case

    def test_the_method_python_runs_is_the_one_not_only_a_type_checker_reads(self) -> None:
        """`if not TYPE_CHECKING:` holds what runs, its `else` what a type checker reads: the first is the method."""
        text = (
            "import typing\n\n\nclass B:\n    if not typing.TYPE_CHECKING:\n        def run(self):\n"
            "            return 2\n    else:\n        def run(self) -> int: ...\n"
        )
        assert self._found(text, "B", "run") == 6

    def test_a_method_an_except_handler_defines_is_a_fallback_never_the_method(self) -> None:
        """Read by review, and reproduced against CPython: a class body's except handler was read as running after its
        `try`, so its fallback stood for the method, where Python runs the `try`'s. A handler is read nowhere, as at a
        module's top."""
        text = (
            "class B:\n    try:\n        def run(self):\n            return 2\n    except ImportError:\n"
            "        def run(self):\n            return 3\n"
        )
        assert self._found(text, "B", "run") == 3

    def test_a_definition_under_a_block_at_a_modules_top_is_found(self) -> None:
        """Found by cross-checking definitions against codegraph: a function or class defined under an `if`, a `with`
        or a `try` at a module's top was found nowhere, only the module's direct statements read: over four libraries,
        300 such, pydantic's `LazyClassAttribute` under `if TYPE_CHECKING: ... else:` among them. A module's top is read
        as Python runs it, a type checker's block aside, as a class body is; an except handler's fallback stays unread,
        where the import it stands in for runs."""
        import ast

        from adk_review.collect import change
        from adk_review.core.rules import Tree

        text = (
            "import sys\nfrom typing import TYPE_CHECKING\n\nif not TYPE_CHECKING:\n    class lazy:\n        pass\n"
            "else:\n    def lazy(name): ...\n\nif sys.version_info >= (3, 0):\n    def modern():\n        return 1\n\n"
            "try:\n    from fast import speedy\nexcept ImportError:\n    def speedy():\n        return 0\n"
        )
        tree = Tree(["m.py"], {"m.py": text})
        bound = change._bound(tree)
        lazy, modern, speedy = (change._top_level(tree, ("m.py", name), bound) for name in ("lazy", "modern", "speedy"))
        assert lazy is not None and isinstance(lazy[1], ast.ClassDef), lazy
        assert modern is not None and modern[1].name == "modern"
        assert speedy is None, "an except handler's fallback is not the module's definition"

    FAST = "def f(a):\n    return a\n"
    BINDINGS = (
        (
            "an import after the def binds the name",
            "def f(x, y):\n    return x\n\n\nfrom pkg.fast import f\n",
            "pkg/fast.py",
        ),
        (
            "a def after the import binds the name",
            "from pkg.fast import f\n\n\ndef f(x, y):\n    return x\n",
            "pkg/m.py",
        ),
        (
            "an optional import under a try after the def",
            "def f(x, y):\n    return x\n\n\ntry:\n    from pkg.fast import f\nexcept ImportError:\n    pass\n",
            "pkg/m.py",
        ),
        (
            "of a def and an import as alternatives, the def first",
            "import sys\n\nif sys.version_info >= (3, 11):\n    def f(x, y):\n        return x\nelse:\n"
            "    from pkg.fast import f\n",
            "pkg/m.py",
        ),
        (
            "of an import and a def as alternatives, the def last",
            "import sys\n\nif sys.version_info >= (3, 11):\n    from pkg.fast import f\nelse:\n"
            "    def f(x, y):\n        return x\n",
            "pkg/m.py",
        ),
        (
            "a type checker's stub beside the import that runs",
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    def f(x, y): ...\nelse:\n"
            "    from pkg.fast import f\n",
            "pkg/fast.py",
        ),
        (
            "an except handler's def for an import that runs",
            "try:\n    from pkg.fast import f\nexcept ImportError:\n    def f(x, y):\n        return x\n",
            "pkg/fast.py",
        ),
        (
            "a def a call on its own name rebinds",
            "import functools\n\n\ndef f(x, y):\n    return x\n\n\nf = functools.cache(f)\n",
            "pkg/m.py",
        ),
        ("a def another value rebinds", "def f(x, y):\n    return x\n\n\nf = None\n", None),
        ("an import another value rebinds", "from pkg.fast import f\n\nf = lambda a: a\n", None),
    )

    @pytest.mark.parametrize(("case", "text", "expected"), BINDINGS, ids=[case[0] for case in BINDINGS])
    def test_a_modules_name_is_its_last_binding_read_from_the_module_or_another(
        self, case: str, text: str, expected: str | None
    ) -> None:
        """Read by review, and reproduced: a name a module both imports and defines was followed through the import
        from the module itself and to the definition from another module, where Python binds whichever runs last. An
        import under an `if` and a def under its `else` read two ways, one way each. Every reader now takes the last
        binding, a call on the name's own value keeping it, as `_members` reads a class."""
        from adk_review.collect import change
        from adk_review.core.rules import Tree

        files = {"pkg/__init__.py": "", "pkg/fast.py": self.FAST, "pkg/m.py": text, "user.py": "from pkg.m import f\n"}
        tree = Tree(files.keys(), files)
        bound = change._bound(tree)
        for reader in ("pkg/m.py", "user.py"):
            found = change._resolved(tree, reader, "f", bound)
            assert (found[0] if found else None) == expected, (case, reader)

    @staticmethod
    def _method(text: str, cls: str, name: str) -> tuple | None:
        """What `_method` answers for `cls`'s `name` in a module `m.py` holding `text`, the class found as a call names
        it."""
        import ast

        from adk_review.collect import change
        from adk_review.core.rules import Tree

        tree = Tree(["m.py"], {"m.py": text})
        bound = change._bound(tree)
        found = change._top_level(tree, ("m.py", cls), bound)
        assert found is not None and isinstance(found[1], ast.ClassDef)
        return change._method(tree, [found], name, bound)

    def _found(self, text: str, cls: str, name: str) -> int | None:
        """The line of the definition `_method` answers for `cls`'s `name`."""
        method = self._method(text, cls, name)
        return method[1].lineno if method else None

    def test_a_propertys_setter_or_deleter_never_stands_for_its_getter(self) -> None:
        """Read by review, and reproduced: the last `def` of a property's name is its setter, `@x.setter`, so an
        override of aiohttp's `content_length` was shown the setter, and 227 properties of installed packages answered
        so. The getter is the property."""
        text = (
            "class A:\n    @property\n    def x(self):\n        return 1\n\n    @x.setter\n"
            "    def x(self, value):\n        pass\n\n    @x.deleter\n    def x(self):\n        pass\n"
        )
        assert self._found(text, "A", "x") == 3

    def test_an_attribute_set_on_self_hides_no_name_its_own_class_binds(self) -> None:
        """Read by review, and reproduced: `self.f = cache(self.f)` in `__init__`, and a property set through its
        setter, hid the class's own `def`, so its callers were lost (fsspec, _pytest, google-auth); Python keeps a
        property over an object's attribute, and a wrapped method still runs the `def`."""
        text = (
            "import functools\n\n\nclass A:\n    def __init__(self):\n        self.f = functools.cache(self.f)\n"
            "        self.p = 1\n\n    def f(self):\n        return 1\n\n    @property\n    def p(self):\n"
            "        return 2\n\n    @p.setter\n    def p(self, value):\n        pass\n"
        )
        assert (self._found(text, "A", "f"), self._found(text, "A", "p")) == (9, 13)


class TestTheHealthOfAWholeProject:
    """Under `--all` the files are the project, and the report measures it by code alone: what was read, the source
    and the tests apart, the source's function lines by McCabe complexity, and what each rule found. Numbers, never a
    grade, and never read by the verdict."""

    SOURCE = (
        "def plain():\n"
        "    return 1\n"
        "\n"
        "\n"
        "def branches(a, b, items):\n"
        "    if a and b or not a:\n"
        "        x = 1\n"
        "    elif b:\n"
        "        x = 2\n"
        "    for item in items:\n"
        "        while item:\n"
        "            item -= 1\n"
        "    try:\n"
        "        pass\n"
        "    except ValueError:\n"
        "        pass\n"
        "    except KeyError:\n"
        "        pass\n"
        "    y = [i for i in items if i if i > 1]\n"
        "    z = 1 if a else 2\n"
        "    match a:\n"
        "        case 1:\n"
        "            pass\n"
        "        case _:\n"
        "            pass\n"
        "    return x, y, z\n"
        "\n"
        "\n"
        "def outer(a):\n"
        "    if a:\n"
        "        pass\n"
        "    def inner(b):\n"
        "        if b:\n"
        "            return 1\n"
        "        return 2\n"
        "    return inner\n"
    )

    def test_complexity_counts_each_path_as_ruff_does_and_a_nested_function_on_its_own(self, tmp_path: Path) -> None:
        """McCabe's count as ruff's C901 makes it, so the report and `simplify` name one number: one, and one for each
        `if`, `elif`, loop, `except`, a `try`'s `else` and each `case` but a catch-all; an `and`, an `or`, a conditional
        expression and a comprehension add none. Measured before, counting those gave a different number for up to
        45% of a project's functions. A nested function's paths and lines are its own, so no line is counted twice,
        where ruff adds it to the function around it too: the one difference, held here to ruff itself."""
        import ast

        from adk_review.core.health import band, units

        found = {unit.name: unit for unit in units("m.py", ast.parse(self.SOURCE))}
        assert found["plain"].complexity == 1
        assert found["branches"].complexity == 8, "if, elif, two loops, two excepts and one case; the catch-all none"
        assert (found["outer"].complexity, found["inner"].complexity) == (2, 2)
        assert (found["outer"].lines, found["inner"].lines) == (4, 4), "the inner function's lines are its own"
        assert (band(10), band(11), band(20), band(21), band(51)) == ("1-10", "11-20", "11-20", "21-50", "over 50")
        from adk_review.collect.ruff import beside

        source = tmp_path / "m.py"
        source.write_text(self.SOURCE, encoding="utf-8")
        argv = [beside() or "ruff", "check", "--isolated", "--select", "C901", "--exit-zero", "--output-format", "json"]
        argv += ["--config", "lint.mccabe.max-complexity = 0", str(source)]
        ruff = {
            re.search(r"`(\w+)`", hit["message"]).group(1): int(re.search(r"\((\d+) >", hit["message"]).group(1))
            for hit in json.loads(subprocess.run(argv, capture_output=True, encoding="utf-8", check=True).stdout)
        }
        assert {name: unit.complexity for name, unit in found.items() if name != "outer"} == {
            name: count for name, count in ruff.items() if name != "outer"
        }
        assert ruff["outer"] == found["outer"].complexity + found["inner"].complexity, "ruff adds the nested one"

    def test_the_measures_keep_source_tests_and_what_was_not_read_apart(self) -> None:
        from adk_review.core.health import measured

        files = [
            {"path": "src/a.py", "text": self.SOURCE},
            {"path": "src/a.pyi", "text": "def plain() -> int: ...\n"},  # a stub runs nothing: left out
            {"path": "src/broken.py", "text": "def (:\n"},
            {"path": "tests/test_a.py", "text": "def test_x():\n    assert True\n"},
            {"path": "logo.png", "text": None},
            {"path": "README.md", "text": "# a\n"},
        ]
        health = measured(files, None)
        assert (health.files, health.read) == (6, 5), "a binary file is not read whole"
        assert health.source == (2, self.SOURCE.count("\n") + 1) and health.tests == (1, 2)
        assert health.not_parsed == ("src/broken.py",) and health.worst[0].name == "branches"
        assert dict(health.bands)["11-20"] == 0 and dict(health.bands)["1-10"] == sum(u.lines for u in health.worst)
        from adk_review.core.verdict import Outcome
        from adk_review.deliver.report import _health

        nothing = measured([{"path": "README.md", "text": "# a\n"}], None)  # measured before: ZeroDivisionError
        assert "no function measured" in "\n".join(_health(nothing, Outcome(), None))
        unread = measured([*files, {"path": "src/big.py", "text": None}], None)
        assert unread.python == (3, 1), "a Python file not read is at the head, never parsed"
        from adk_review.core.health import Health

        many = Health(12, 12, (12, 12), (0, 0), (12, 0), health.bands, tuple(f"f{n}.py" for n in range(12)), ())
        said = "\n".join(_health(many, Outcome(), None, ("src",)))
        assert "`f9.py` and 2 more" in said and "every file at the head under `src`" in said
        # Read by review: under `--all --path-exclude`, Health said it measured every file, the excluded ones too.
        said = "\n".join(_health(many, Outcome(), None, ("src",), ("src/legacy",)))
        assert "every file at the head under `src`, except `src/legacy`" in said, said

    def test_maintainability_is_graded_by_sigs_rating_only_where_most_of_the_source_parsed(self) -> None:
        """SIG's published rating of a complexity risk profile: the most each grade allows of the source's function
        lines in the moderate, high and very high bands. Measured on twelve real projects it told them apart, A to D;
        a grade needs ten parsed source files, and nine in ten of those at the head."""
        from adk_review.core.health import Health, grade

        def profile(low, moderate, high, very_high, python=(10, 10)) -> Health:
            bands = (("1-10", low), ("11-20", moderate), ("21-50", high), ("over 50", very_high))
            return Health(0, 0, (0, 0), (0, 0), python, bands, (), ())

        assert grade(profile(75, 25, 0, 0))[0] == "A" and grade(profile(65, 30, 5, 0))[0] == "B"
        assert grade(profile(64, 31, 5, 0))[0] == "C" and grade(profile(50, 40, 10, 0))[0] == "C"
        assert grade(profile(30, 50, 15, 5))[0] == "D" and grade(profile(50, 30, 14, 6))[0] == "E"
        assert grade(profile(75, 25, 0, 0))[1] == "25.0% moderate, 0.0% high, 0.0% very high"
        assert grade(profile(75, 25, 0, 0, python=(9, 9))) == (None, "9 Python source file(s) parsed. A grade needs 10")
        assert grade(profile(75, 25, 0, 0, python=(100, 89))) == (
            None,
            "89 of 100 Python source files parsed. A grade needs 90%",
        )

    def test_a_whole_project_review_reports_its_health_and_a_change_does_not(
        self, cli, demo_repo: Path, tmp_path: Path, capsys
    ) -> None:
        """Measured on this repository's own whole scan, raw counts misled — long lines, the tests' planted keys, a
        project's own rules — so each rule's findings are counted in source and in tests apart, by severity, and the
        section names no grade. With `--previous`, beside each share and count, what the earlier review said."""
        first, second = tmp_path / "first.json", tmp_path / "second.json"
        whole = [str(demo_repo), "--all", "--head", "feature/payments", "--profile", "rules-only"]
        assert cli.main([*whole, "--json", str(first)]) in (1, 3)
        out = capsys.readouterr().out
        assert "## Health" in out and "- complexity   the source's function lines by McCabe complexity: 1-10" in out
        assert out.index("## Health") < out.index("## Checks") and "| `rule.secrets` |" in out
        health = json.loads(first.read_text(encoding="utf-8"))["health"]
        assert set(health) == {"files", "source", "tests", "complexity", "found"}
        assert set(health["complexity"]["bands"]) == {"1-10", "11-20", "21-50", "over 50"}
        assert health["complexity"]["grade"] is None and "A grade needs 10" in health["complexity"]["why"]
        assert "- maintainability  not graded: 5 Python source file(s) parsed. A grade needs 10" in out
        assert health["found"]["rule.secrets"]["source"]["blocker"] >= 1
        assert cli.main([*whole, "--previous", str(first), "--json", str(second)]) in (1, 3)
        assert "(was " in capsys.readouterr().out
        changed = tmp_path / "change.json"
        assert run_review(cli, demo_repo, "--profile", "rules-only", "--json", str(changed)) == 1
        assert "## Health" not in capsys.readouterr().out
        assert json.loads(changed.read_text(encoding="utf-8"))["health"] is None
