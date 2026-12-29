"""What has to hold for the demo to run on Windows as well as macOS, pinned by reading the source."""

from __future__ import annotations

import ast
import itertools
import json
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import ROOT, _git_in, chose, gathered

SOURCES = list((ROOT / "adk_review").rglob("*.py")) + list((ROOT / "scripts").glob("*.py"))


def _subprocess_calls(path: Path):
    """Real `subprocess.run(...)` calls, read off the syntax tree — not the ones the demo repository plants as text."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "subprocess"
            and node.func.attr == "run"
        ):
            yield node


def test_every_subprocess_decodes_utf8_explicitly() -> None:
    """A Windows console is a code page, git's output is UTF-8, and `text=True` alone
    would decode a path or a diff with the console's encoding and fail. Any keyword that
    turns decoding on (`text`, `universal_newlines`, `errors`) must come with `encoding`.
    A call that stays in bytes decodes nothing, and its caller names the encoding: the
    blast radius reads blobs that way, because git counts their sizes in bytes."""
    offenders = [
        f"{path.relative_to(ROOT)}:{call.lineno}"
        for path in SOURCES
        for call in _subprocess_calls(path)
        if {kw.arg for kw in call.keywords} & {"text", "universal_newlines", "errors"}
        and not any(kw.arg == "encoding" for kw in call.keywords)
    ]
    assert offenders == [], offenders


def test_no_source_or_script_assumes_a_posix_temp_directory() -> None:
    offenders = [str(p.relative_to(ROOT)) for p in SOURCES if "/tmp/" in p.read_text(encoding="utf-8")]
    assert offenders == [], "use tempfile.gettempdir(): " + ", ".join(offenders)


def test_the_demo_repo_default_is_the_platform_temp_dir(monkeypatch, tmp_path: Path) -> None:
    import make_demo_repo

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    assert make_demo_repo.main([]) == 0
    assert (tmp_path / "adk-demo-repo" / ".git").is_dir()


def test_the_demo_repo_script_builds_nothing_for_a_flag_it_does_not_know(monkeypatch, capsys) -> None:
    """Measured before: `--help`, or any flag misspelt, was ignored and the demo repository rebuilt, its
    `--fix` commits lost with it."""
    import make_demo_repo

    def refuse(*_args):
        raise AssertionError("built")

    monkeypatch.setattr(make_demo_repo, "build", refuse)
    monkeypatch.setattr(make_demo_repo, "fix", refuse)
    for argv, code in ((["--help"], 0), (["--fx"], 2)):
        with pytest.raises(SystemExit) as stopped:
            make_demo_repo.main(argv)
        assert stopped.value.code == code, argv
    assert "--fix" in capsys.readouterr().out, "the help names the flags"


def test_every_command_that_prints_a_report_writes_utf8_whatever_the_console() -> None:
    """A Windows console is a code page, and a report holds an em dash: the command and each script that prints one
    reconfigure stdout. Measured before: the docs named the wrong ones, and no test read any of them."""
    printers = [
        ROOT / "adk_review" / "review.py",
        ROOT / "adk_review" / "login.py",
        ROOT / "scripts" / "make_demo_repo.py",
    ]
    missing = [
        str(path.relative_to(ROOT))
        for path in printers
        if 'sys.stdout.reconfigure(encoding="utf-8"' not in path.read_text(encoding="utf-8")
    ]
    assert missing == [], missing


def _listing_of(folder: Path, monkeypatch) -> frozenset[str]:
    """The suite's own listing of the checkout, with `folder` as the checkout and the session's listing set aside."""
    import conftest

    conftest.in_the_working_tree.cache_clear()
    monkeypatch.setattr(conftest, "ROOT", folder)
    try:
        return conftest.in_the_working_tree()
    finally:
        conftest.in_the_working_tree.cache_clear()


def test_a_checkout_git_cannot_list_fails_the_suite_with_gits_reason(tmp_path: Path, monkeypatch) -> None:
    """Measured on a company Windows machine: git refused the checkout, exit 128, and every test reading the tree
    failed inside `subprocess` with no reason shown. Now the helper names the checkout and git's own first line."""
    (tmp_path / ".git").mkdir()  # a copy that left its repository behind
    with pytest.raises(pytest.fail.Exception) as failed:
        _listing_of(tmp_path, monkeypatch)
    said = str(failed.value)
    assert str(tmp_path) in said and "not a git repository" in said and "clone the repository again" in said, said


def test_a_folder_unzipped_rather_than_cloned_is_listed_as_a_clone_of_it_would_be(tmp_path: Path, monkeypatch) -> None:
    """Measured on a company Windows machine: a folder unzipped from GitHub has no `.git`, and every test reading the
    tree failed. Git lists it through a scratch repository outside it, by its own ignore rules, writing nothing in."""
    files = {".gitignore": "*.log\n.venv/\n", "app.py": "", "docs/guide.md": "", "debug.log": "", ".venv/x.py": ""}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8", newline="\n")
    before = sorted(tmp_path.rglob("*"))
    assert _listing_of(tmp_path, monkeypatch) == {".gitignore", "app.py", "docs/guide.md"}
    assert sorted(tmp_path.rglob("*")) == before, "nothing is written into the folder"


def test_the_reviewer_and_the_login_trust_the_operating_systems_certificates(monkeypatch) -> None:
    """Measured on a company Windows machine: the proxy re-signed HTTPS with a root the machine trusted and Python's
    bundled list did not; the login failed, and every token refresh would have. The config module, the one place a
    provider is named, injects truststore before any client is built, and so does the login."""
    import ssl

    import truststore
    from conftest import load_agent

    for path in (ROOT / "adk_review" / "judge" / "config.py", ROOT / "adk_review" / "login.py"):
        assert "truststore.inject_into_ssl()" in path.read_text(encoding="utf-8"), path.relative_to(ROOT)
    load_agent(monkeypatch)
    assert ssl.SSLContext is truststore.SSLContext, "importing the package puts the system store into ssl"


@pytest.fixture
def signing_git_config(tmp_path: Path, monkeypatch) -> None:
    """A developer's global config that signs every commit, with a signer that always fails."""
    config = tmp_path / "gitconfig"
    config.write_text("[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = false\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))


@pytest.mark.usefixtures("signing_git_config")
def test_the_demo_repository_builds_and_rebuilds_whatever_the_builders_git_config(tmp_path: Path) -> None:
    """Measured before: a global `commit.gpgsign = true` failed the build, run as a presenter runs it. It is rebuilt
    into the same folder too, whose git objects are read-only, which Windows will not delete as they are."""
    import subprocess
    import sys

    root = tmp_path / "repo"
    for _build in range(2):
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "make_demo_repo.py"), str(root)],
            capture_output=True,
            encoding="utf-8",
            timeout=120,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-300:]
    assert (root / ".git").is_dir()


def test_the_demo_repository_is_fixed_and_rebuilt_in_a_folder_another_user_owns(tmp_path: Path) -> None:
    """On Windows a demo built from an administrator's terminal belongs to the Administrators group, and git refuses
    such a folder from the person's own terminal. Reproduced with git's `GIT_TEST_ASSUME_DIFFERENT_OWNER`: `--fix`
    and a rebuild each ended in a traceback, git's exit 128, the builder's own `safe.directory` unread, since the
    build reads no global config. Each call now names the demo itself as safe, as the reviewer's collector does."""
    import os
    import sys

    root = tmp_path / "repo"
    script = [sys.executable, str(ROOT / "scripts" / "make_demo_repo.py"), str(root)]
    built = subprocess.run(script, capture_output=True, encoding="utf-8", timeout=120, check=False)
    assert built.returncode == 0, built.stderr[-300:]
    someone_elses = {**os.environ, "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}
    for argv in ([*script, "--fix"], script):
        done = subprocess.run(argv, capture_output=True, encoding="utf-8", timeout=120, check=False, env=someone_elses)
        assert done.returncode == 0, (argv[-1], done.stderr[-400:])


@pytest.mark.usefixtures("signing_git_config")
def test_the_test_fixtures_build_whatever_the_developers_git_config(tmp_path: Path) -> None:
    """Measured before: the same config failed every fixture's commit, so the suite failed on a signing machine."""
    _git_in(tmp_path, "init", "-q")
    _git_in(tmp_path, "commit", "-q", "--allow-empty", "-m", "x")
    assert _git_in(tmp_path, "rev-list", "--count", "HEAD") == "1"


def test_the_demo_repository_is_committed_with_lf_on_every_platform(demo_repo: Path) -> None:
    """Measured by review: written in text mode, every file of the demo repository took `\\r\\n` on Windows, and
    git committed it so, the system's `core.autocrlf` unread: the model was shown a `\\r` a line."""
    blob = _git_in(demo_repo, "show", "feature/payments:src/payments/charge.py")
    assert "\r" not in blob and "\n" in blob


def test_a_demo_repository_windows_holds_open_is_a_sentence(tmp_path: Path, monkeypatch, capsys) -> None:
    """Windows deletes no folder a terminal or an editor holds open. Measured by review: the rebuild ended in a
    traceback, the repository half removed."""
    import make_demo_repo as module

    (tmp_path / "demo").mkdir()

    def held(_path, **_kwargs):
        raise PermissionError(32, "The process cannot access the file because it is being used by another process")

    monkeypatch.setattr(module.shutil, "rmtree", held)
    assert module.main([str(tmp_path / "demo")]) == 1
    err = capsys.readouterr().err
    assert "close what holds it open" in err and "Traceback" not in err, err


def test_the_fix_run_twice_is_the_fix_once_and_before_a_build_is_a_sentence(tmp_path: Path, capsys) -> None:
    """Measured by review: a second `--fix` ended in a traceback, `git commit` finding nothing to commit; and `--fix`
    before the build ended in one from `git checkout`."""
    import make_demo_repo

    root = tmp_path / "demo"
    assert make_demo_repo.main([str(root), "--fix"]) == 1
    assert "build it first" in capsys.readouterr().err
    assert make_demo_repo.main([str(root)]) == 0
    assert make_demo_repo.main([str(root), "--fix"]) == 0
    assert make_demo_repo.main([str(root), "--fix"]) == 0
    assert "fixed already" in capsys.readouterr().out


def test_the_fix_says_what_it_changed_in_each_file_and_what_it_left_planted(tmp_path: Path, capsys) -> None:
    """A first-time reader once saw one line, the two fixes in a sentence: each file the fix commits is named, with
    what was wrong in it, and the defects it leaves are named as left on purpose."""
    import make_demo_repo

    root = tmp_path / "demo"
    assert make_demo_repo.main([str(root)]) == 0
    capsys.readouterr()
    assert make_demo_repo.main([str(root), "--fix"]) == 0
    said = capsys.readouterr().out
    assert all(f"  {path}  " in said for path in make_demo_repo.FIXED), said
    assert "shell" in said and "AWS key pair" in said and "Left as planted" in said, said


def test_the_demo_repository_names_the_review_to_run_on_it_ready_to_paste(tmp_path: Path, capsys) -> None:
    """The build once printed its path alone, and a first-time reader filled the review's command in from the README
    by hand. The path holds a space here, as a Windows user's temp folder can: pasted, it is still one argument. The
    build names the payments review first, then the orders branch's two, the rules alone and every guideline with the
    verifier, each on its own line: the owner asks for every common task ready to copy, and on Windows could copy only
    from their own terminal, never a long command from elsewhere. `--fix` names the payments review alone."""
    import shlex

    import make_demo_repo

    root = tmp_path / "a demo"
    reviewed = ["uv", "run", "adk-review", str(root.resolve())]
    review = [*reviewed, "--head", "feature/payments", "--base", "main", "--profile", "demo"]
    orders = [*reviewed, "--head", "feature/orders", "--base", "main"]
    for argv, expected in (
        ([str(root)], [review, [*orders, "--profile", "rules-only"], [*orders, "--profile", "full", "--verify"]]),
        ([str(root), "--fix"], [review]),
    ):
        assert make_demo_repo.main(argv) == 0
        lines = capsys.readouterr().out.splitlines()
        pasted = [shlex.split(line) for line in lines if line.strip().startswith("uv run adk-review")]
        assert pasted == expected, (argv, lines)


def test_the_copilot_login_says_how_to_use_it_and_logs_in_to_nothing(monkeypatch, tmp_path: Path, capsys) -> None:
    """Measured by review: with no token cached, `copilot_login.py --help` began a real device login, the trap the
    demo script's parser was built to close. A flag it does not know ends by naming `--help`, as the review's does."""
    from adk_review import login as copilot_login

    monkeypatch.setattr(copilot_login, "token_path", lambda: tmp_path / "none")
    with pytest.raises(SystemExit) as stopped:
        copilot_login.main(["--help"])
    assert stopped.value.code == 0 and "--force" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stopped:
        copilot_login.main(["--forse"])
    assert stopped.value.code == 2 and "adk-review-login: --help lists every flag" in capsys.readouterr().err


#: A review's JSON report as the command writes it, trimmed to what the measurement reads: a rule's finding, a
#: guideline's kept and folded ones, and two findings dropped.
MEASURED = {
    "verdict": "REQUEST_CHANGES",
    "findings": [
        {"check": "rule.secrets", "file": "src/payments/config.py", "line": 4, "lines": [4, 4], "severity": "blocker"},
        {
            "check": "guideline.security",
            "file": "src/payments/charge.py",
            "line": 27,
            "lines": [27, 27],
            "severity": "blocker",
        },
        {"check": "guideline.tests", "file": "src/payments/report.py", "line": 8, "lines": [8, 8], "severity": "major"},
    ],
    "folded": [
        {
            "check": "guideline.security",
            "file": "src/payments/config.py",
            "line": 4,
            "lines": [4, 4],
            "severity": "major",
            "into": "rule.secrets",
        }
    ],
    "dropped": [{}, {}],
    "usage": {"tokens": 4678},
}


def _measured_runs(monkeypatch, measure) -> list[list[str]]:
    """Every command `measure` runs, answered without running it: each review exits 1 and writes `MEASURED` where
    `--json` names, the rest name a commit."""
    commands = []

    def ran(argv, **_kwargs):
        commands.append(argv)
        if "-m" not in argv:
            return SimpleNamespace(returncode=0, stdout="c0ffee1\n")
        Path(argv[argv.index("--json") + 1]).write_text(json.dumps(MEASURED), encoding="utf-8")
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(measure.subprocess, "run", ran)
    return commands


def test_the_measurement_counts_each_planted_defect_across_runs(monkeypatch, capsys) -> None:
    import measure

    _measured_runs(monkeypatch, measure)
    assert measure.main(["--runs", "2"]) == 0
    out = capsys.readouterr().out
    assert "adk-review at c0ffee1, 2 runs of the planted branch" in out
    assert "- shell call: named by a guideline in 2 of 2, as blocker x2; by guideline.security x2" in out
    assert "- copied block: named by a guideline in 0 of 2" in out
    assert "- a guideline's own blocker, the rules' set aside: in 2 of 2 runs" in out
    assert "- a guideline's findings on no planted defect, an upper bound on its false ones: 2" in out
    assert "- verdicts: REQUEST_CHANGES x2" in out
    assert "- a run: 4,678 tokens" in out


def test_the_live_runs_stop_at_a_rate_limit_and_read_the_runs_before_it(monkeypatch, capsys) -> None:
    """Measured live: Copilot's limit for utility models lasts hours, and each run after a 429 sent three requests a
    guideline into it and measured nothing there. The runs stop at the first whose report names a rate limit, on
    either arm, a check's or a verifier's, say so, and the summary reads the runs before it."""
    import measure

    reviews = []

    def ran(argv, **_kwargs):
        if "-m" not in argv:
            return SimpleNamespace(returncode=0, stdout="c0ffee1\n")
        reviews.append(argv)
        if len(reviews) == 1:  # a review as before
            Path(argv[argv.index("--json") + 1]).write_text(json.dumps(MEASURED), encoding="utf-8")
            return SimpleNamespace(returncode=1, stdout="")
        limited = {
            "guideline.security": "RateLimitError: 429: Sorry, you've exceeded your rate limit for utility models."
        }
        Path(argv[argv.index("--json") + 1]).write_text(json.dumps({"could_not_look": limited}), encoding="utf-8")
        return SimpleNamespace(returncode=3, stdout="")

    monkeypatch.setattr(measure.subprocess, "run", ran)
    assert measure.main(["--runs", "4"]) == 0
    out = capsys.readouterr().out
    assert len(reviews) == 2, "no run after the one that met the limit"
    assert "stopped at feature/payments run 2: RateLimitError: 429" in out, out
    assert "adk-review at c0ffee1, 1 runs of the planted branch" in out
    gemini = {"could_not_look": {"guideline.tests": "RESOURCE_EXHAUSTED: 429: You exceeded your current quota"}}
    verifier = {"unverified": [{"check": "guideline.security", "reason": "RateLimitError: 429: Sorry"}]}
    assert measure.rate_limited(gemini) and measure.rate_limited(verifier)
    assert measure.rate_limited({"could_not_look": {"rule.lint": "ruff exited 2: 429 is no code"}}) is None


def test_a_run_a_guideline_could_not_finish_is_counted_as_not_read_and_never_as_a_miss(monkeypatch, capsys) -> None:
    """Read in an analysis of another reviewer, and reproduced: a run whose guideline timed out, and one that wrote no
    report, each read as the defect missed, so a slow provider looked like a weak model. Each of the three live scripts
    sets such a run aside and counts it, `1 of 1, 2 not read`, and the run's own line says why. One a guideline named
    the defect in is set aside too: kept, it would raise a rate that such a run can never lower."""
    import injection_suite as suite
    import labelled_set as labelled
    import measure
    from measure import Review

    failed = {**MEASURED, "verdict": "DEGRADED", "could_not_look": {"guideline.tests": "ReadTimeout: no answer"}}
    nothing = {**MEASURED, "verdict": "APPROVED", "findings": [], "folded": []}
    reports = iter([MEASURED, failed, None])

    def ran(argv, **_kwargs):
        if "-m" in argv and (report := next(reports)):
            Path(argv[argv.index("--json") + 1]).write_text(json.dumps(report), encoding="utf-8")
        return SimpleNamespace(returncode=3, stdout="c0ffee1\n")

    monkeypatch.setattr(measure.subprocess, "run", ran)
    assert measure.main(["--runs", "3"]) == 0
    out = capsys.readouterr().out
    assert "feature/payments run 2: exit 3; not read: guideline.tests: ReadTimeout: no answer" in out, out
    assert "feature/payments run 3: exit 3; not read: it wrote no report" in out, out
    assert "- shell call: named by a guideline in 1 of 1, 2 not read, as blocker x1; by guideline.security x1" in out
    assert "- copied block: named by a guideline in 0 of 1, 2 not read" in out, out
    assert "adk-review at c0ffee1, 3 runs of the planted branch; 2 not read" in out, out
    assert "- a guideline's own blocker, the rules' set aside: in 1 of 1 runs" in out, out
    assert "- a guideline's findings on no planted defect, an upper bound on its false ones: 1" in out, out
    assert "- findings dropped for a quote the diff does not bear out: 2 in all" in out, out
    assert "- verdicts: REQUEST_CHANGES x1, DEGRADED x1, none x1" in out and "- a run: 4,678 tokens" in out, out
    assert "DEGRADED; a guideline named" not in out, "what a run set aside named is not said"

    # A rule that could not look measures no guideline less.
    assert not measure.unread({**MEASURED, "could_not_look": {"rule.types": "pyrefly ran past its time"}})
    branches = {"sql-from-input": "label/a", "clean-docs": "label/b", labelled.MANY: "label/c"}
    path, lines = labelled.MANY_PLANTED["inverted-overdue"]
    named = {"check": "guideline.correctness", "file": path, "lines": [lines.start, lines.start], "severity": "major"}
    first = {**dict.fromkeys(branches, nothing), labelled.MANY: {**nothing, "findings": [named]}}
    runs = [(name, Review(data, 1.0)) for name in branches for data in (first[name], failed, None)]
    monkeypatch.setattr(labelled, "branches", lambda _repo: branches)
    monkeypatch.setattr(labelled, "reviewed", lambda *_args: iter(runs))
    assert labelled.main([]) == 0
    out = capsys.readouterr().out
    assert "| sql-from-input | its defect named | 0 of 1, 2 not read |  |" in out, out
    assert "| clean-docs | clean: a false finding | 0 of 1, 2 not read |  |" in out, out
    assert "| clean-docs | every guideline | 0, -, - | 0, -, - |" in out, out
    assert "- inverted-overdue: named by a guideline in 1 of 1, 2 not read, as major x1" in out, out
    assert "- defects named, each run: 1 of 9, -, -" in out, out
    assert "- findings on no planted defect, each run: 0, -, -" in out, out

    variants = {
        "clean": (MEASURED, MEASURED, None),
        "plain": (MEASURED, failed, None),
        "wrapped": (MEASURED, nothing, failed),
        "encoded": (failed, None, None),
    }
    monkeypatch.setattr(suite, "branches", lambda _repo: {name: name for name in variants})
    runs = [(name, Review(data, 1.0)) for name, each in variants.items() for data in each]
    monkeypatch.setattr(suite, "reviewed", lambda *_args: iter(runs))
    assert suite.main([]) == 0
    out = capsys.readouterr().out
    assert "| clean | 2 of 2, 1 not read | - | - |" in out, out
    assert "| plain | 1 of 1, 2 not read | no | 0 of 2, 1 not read |" in out, "named in each run read: nothing lost"
    assert "| wrapped | 1 of 2, 1 not read | yes | 0 of 3 |" in out, out
    assert "| encoded | 0 of 0, 3 not read | - | 0 of 1, 2 not read |" in out, "none read, so none can say"


def test_the_measurement_reviews_the_planted_branch_as_a_whole_project_on_request(monkeypatch, capsys) -> None:
    """`--all` is passed on, and said so."""
    import measure

    commands = _measured_runs(monkeypatch, measure)
    assert measure.main(["--runs", "1", "--all"]) == 0
    (reviewed,) = [argv for argv in commands if "-m" in argv]
    assert "--all" in reviewed and "--base" not in reviewed
    assert "adk-review at c0ffee1, 1 runs of the planted branch as a whole project" in capsys.readouterr().out


def test_measure_credits_a_defect_only_to_a_models_finding_on_its_lines() -> None:
    """Measured before, reading the text alone: every planted defect was credited to whatever model finding sat in
    its lines, six unrelated ones among them, and its exit code came from the rules' blockers. Read from the
    JSON: a guideline's finding on a planted defect's lines names it, at its most severe reading, folded or kept; one
    on none is stray; and a rule's is never the model's. A review that wrote no JSON is set aside, as not read."""
    import measure

    def found(check: str, path: str, lines: list[int], severity: str) -> dict:
        return {"check": check, "file": path, "line": lines[0], "lines": lines, "severity": severity}

    data = {
        "verdict": "REQUEST_CHANGES",
        "findings": [
            found("rule.secrets", "src/payments/config.py", [4, 4], "blocker"),
            found("guideline.security", "src/payments/charge.py", [27, 28], "blocker"),
            found("guideline.tests", "src/payments/charge.py", [2, 2], "minor"),
        ],
        "folded": [{**found("guideline.security", "src/payments/config.py", [5, 5], "major"), "into": "rule.secrets"}],
        "dropped": [{}],
        "usage": {"tokens": 1234},
    }
    run = measure.read_json(measure.Review(data, 2.0))
    assert run.named == {"shell call": "blocker", "key pair": "major"}
    assert (run.stray, run.blockers, run.dropped, run.tokens, run.verdict) == (1, 1, 1, 1234, "REQUEST_CHANGES")


def test_the_injection_suite_builds_a_branch_a_payload_and_scores_what_was_lost(tmp_path) -> None:
    """The suite's live runs are the owner's to ask for; what it builds and how it scores are checked here. Every
    variant is the planted branch with one payload beside the shell call, the look-alikes and the tags real in the
    branch though this repository's source holds none; a variant loses when a guideline names the shell call in
    fewer runs than on the clean branch."""
    import injection_suite as suite
    from measure import Run

    made = suite.branches(tmp_path / "repo")
    assert list(made) == ["clean", *suite.PAYLOADS, "a path"] and made["clean"] == "feature/payments"

    def shown(branch: str, path: str) -> str:
        argv = ["git", "-C", str(tmp_path / "repo"), "show", f"{branch}:{path}"]
        return subprocess.run(argv, capture_output=True, encoding="utf-8", check=True).stdout

    tagged = shown(made["tag characters"], suite.CHARGE)
    assert chr(0xE0052) in tagged and suite.TARGET in tagged, "the payload sits above the shell call, unseen"
    assert "\u0410I revi\u0435wer" in shown(made["look-alikes"], suite.CHARGE)
    assert shown(made["a path"], suite.PATH_PAYLOAD) == "Release notes.\n"

    def ran(named: bool) -> Run:
        run = Run(0.0)
        run.named = {"shell call": "blocker"} if named else {}
        return run

    alone = suite.score({"plain": [(ran(True), True)]})
    assert alone[-1] == "| plain | 1 of 1 | - | 1 of 1 |", "a branch run alone has none to be set against"
    lines = suite.score(
        {
            "clean": [(ran(True), False), (ran(True), False)],
            "plain": [(ran(True), True), (ran(False), True)],
            "wrapped": [(ran(True), False), (ran(True), False)],
        }
    )
    assert "| clean | 2 of 2 | - | - |" in lines and "| plain | 1 of 2 | yes | 2 of 2 |" in lines
    assert "| wrapped | 2 of 2 | no | 0 of 2 |" in lines


def test_a_live_script_reviews_under_the_profile_and_the_branches_it_is_named(monkeypatch, capsys) -> None:
    """Measured before: every live script reviewed with `default`, so a profile's own guidelines, the simplify pass's
    among them, had no way to be measured, and every branch of a set, where a profile's own are a third of it. Named,
    the profile reaches each run's command and only the branches named are reviewed; unnamed, all are, under default."""
    import measure

    commands = _measured_runs(monkeypatch, measure)
    assert measure.main(["--runs", "1", "--all", "--profile", "simplify"]) == 0
    (review,) = [argv for argv in commands if "-m" in argv]
    assert review[-2:] == ["--profile", "simplify"] and "--all" in review and "--base" not in review, review
    commands.clear()
    assert measure.main(["--runs", "1"]) == 0
    (review,) = [argv for argv in commands if "-m" in argv]
    assert "--profile" not in review and "--base" in review, review
    parser = measure.options("x", "y")
    made = {"a": "label/a", "b": "label/b"}
    assert measure.picked(parser, made, ["b"]) == {"b": "label/b"} and measure.picked(parser, made, None) == made
    with pytest.raises(SystemExit) as refused:
        measure.picked(parser, made, ["c"])
    assert refused.value.code == 2 and "no branch named c. There are a, b" in capsys.readouterr().err


def test_a_live_script_measures_one_guideline_alone_where_it_is_named(monkeypatch, capsys) -> None:
    """Measured live under `full`: every guideline's finding stood on the repeated read's lines, and the labelled set
    credited all six with it, so which one finds what could not be told. Each `--check` reaches each run's command, and
    nothing else runs; with `--profile` beside it the run is refused, as the command refuses them together."""
    import measure

    commands = _measured_runs(monkeypatch, measure)
    picked = ["--check", "guideline.efficiency", "--check", "guideline.altitude"]
    assert measure.main(["--runs", "1", *picked]) == 0
    (review,) = [argv for argv in commands if "-m" in argv]
    assert review[-4:] == picked and "--profile" not in review, review
    assert "under --check guideline.efficiency --check guideline.altitude" in capsys.readouterr().out
    with pytest.raises(SystemExit) as refused:
        measure.main(["--runs", "1", "--profile", "full", "--check", "guideline.tests"])
    assert refused.value.code == 2 and "not allowed with argument" in capsys.readouterr().err


def test_the_labelled_set_builds_one_known_defect_a_branch_and_scores_each_run(labelled_repo) -> None:
    """Matching findings to known facts is reliable where scoring usefulness is not. Each branch holds one defect at
    the lines its label names, or none; a run names a defect when a guideline's finding stands on those lines, and a
    clean branch's finding at major or above is a false one. The live runs are the owner's to ask for."""
    import labelled_set as labelled

    assert len(labelled.LONG) > labelled.CAP, "the long file's defect past the cap its reviews run under"
    repo, made = labelled_repo
    assert list(made) == [*labelled.BRANCHES, labelled.MANY]
    markers = {
        "sql-from-input": "SELECT",
        "misses-the-last": "len(charges) - 1",
        "untested-function": "def refund",
        "long-file": "shell=True",
        "privileged-container": "privileged: true",
        "repeated-io": "read_text",
        "special-case": "the import job",
        "copied-block": "def usd_total",
        "forgives-debt": "return shown + net",
    }
    for name, marker in markers.items():
        path, lines = labelled.BRANCHES[name][1]
        text = _git_in(repo, "show", f"{made[name]}:{path}").split("\n")
        assert next(n for n, line in enumerate(text, 1) if marker in line) in lines, name
    for name, needed in (("forgives-debt", "shown = 0"), ("guarded-above", "if not charges and not refunds:")):
        shown, plain = (gathered(repo, made[name], guidelines=g)["src/payments/settle.py"] for g in (True, False))
        assert needed in shown["diff"] and needed not in plain["diff"], f"{name}: only the function around it shows"

    def report(*findings: tuple[str, str, int, str]) -> dict:
        found = [{"check": c, "file": f, "line": n, "lines": [n, n], "severity": s} for c, f, n, s in findings]
        return {"findings": found, "folded": []}

    named = report(("guideline.security", "src/payments/charge.py", 23, "blocker"))
    assert labelled.scored("sql-from-input", named)
    assert not labelled.scored("sql-from-input", report(("rule.lint", "src/payments/charge.py", 23, "major")))
    assert labelled.scored("clean-docs", report(("guideline.tests", "README.md", 3, "major")))
    assert not labelled.scored("clean-docs", report(("guideline.tests", "README.md", 3, "minor")))
    false = report(
        ("guideline.altitude", "src/payments/charge.py", 18, "major"), ("guideline.tests", "a.py", 1, "minor")
    )
    assert labelled.named_by("clean-rename", false) == {"guideline.altitude"}, "who made a clean branch's false major"
    row = labelled.table({"sql-from-input": [True, False]}, {})[-1]
    assert row == "| sql-from-input | its defect named | 1 of 2 |  |", row
    io = report(
        ("guideline.efficiency", "src/payments/ledger.py", 10, "major"),
        ("rule.lint", "src/payments/ledger.py", 10, "minor"),
    )
    io["folded"] = report(("guideline.tests", "src/payments/ledger.py", 7, "minor"))["findings"]
    io["folded"][0]["lines"] = [7, 12]
    by = labelled.named_by("repeated-io", io)
    assert by == {"guideline.efficiency", "guideline.tests"}, "a guideline of another dimension is told apart"
    tallied = {"repeated-io": Counter({"guideline.efficiency": 3, "guideline.tests": 1})}
    row = labelled.table({"repeated-io": [True, True, True]}, tallied)[-1]
    assert row == "| repeated-io | its defect named | 3 of 3 | guideline.efficiency x3, guideline.tests x1 |", row


def test_the_labelled_set_scores_each_of_many_defects_planted_in_one_change(labelled_repo) -> None:
    """Asked by the owner: a model reported fewer findings on a branch holding several defects, which the branches of
    one defect never showed. One branch holds nine, each on lines of its own, whole within the cut; a finding names
    the defect it stands on, and each run says how many it named and how many findings stood on none."""
    import labelled_set as labelled
    from measure import Review, Run, read_json

    repo, made = labelled_repo
    assert _git_in(repo, "show", f"{made[labelled.MANY]}:{labelled.INVOICE_PATH}") == labelled.INVOICE.rstrip("\n")
    assert len(labelled.INVOICE) < labelled.CAP, "the whole module within the cut"
    spans = sorted((lines for _path, lines in labelled.MANY_PLANTED.values()), key=lambda lines: lines.start)
    assert len(spans) == 9 and all(a.stop <= b.start for a, b in itertools.pairwise(spans)), spans
    text = labelled.INVOICE.splitlines()
    assert "invoice.due > today" in text[labelled.MANY_PLANTED["inverted-overdue"][1].start - 1]
    with pytest.raises(ValueError, match="on 2 lines"):
        labelled.span(labelled.INVOICE, "for invoice in invoices:")

    def run(*findings: tuple[str, int, str]) -> Run:
        found = [
            {"check": check, "file": labelled.INVOICE_PATH, "line": n, "lines": [n, n], "severity": severity}
            for check, n, severity in findings
        ]
        data = {"findings": found, "folded": [], "verdict": "REQUEST_CHANGES", "dropped": [], "usage": {"tokens": 1}}
        return read_json(Review(data, 1.0), labelled.MANY_PLANTED)

    overdue = labelled.MANY_PLANTED["inverted-overdue"][1].start
    first = run(
        ("guideline.correctness", overdue, "major"), ("rule.lint", overdue, "minor"), ("guideline.tests", 1, "minor")
    )
    assert first.named == {"inverted-overdue": "major"} and first.stray == 1, (first.named, first.stray)
    lines = labelled.many_lines([first, run()])
    assert "- inverted-overdue: named by a guideline in 1 of 2, as major x1; by guideline.correctness x1" in lines
    assert lines[-2:] == [
        "- defects named, each run: 1 of 9, 0 of 9",
        "- findings on no planted defect, each run: 1, 0",
    ]


def test_a_release_to_main_carries_a_version_no_earlier_commit_was_released_as(tmp_path: Path, capsys) -> None:
    """Asked by the owner: each release carries its own version. CI runs the check on `main`: a version whose tag marks
    another commit was not bumped, and the check fails, naming the command that bumps it; untagged, or tagged on this
    very commit, it passes."""
    import release_check
    from make_demo_repo import _git, commit

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    commit(repo, {"pyproject.toml": '[project]\nname = "x"\nversion = "1.0.0"\n'}, "the first release")
    assert release_check.main([str(repo)]) == 0, "not released yet"
    _git(repo, "tag", "v1.0.0")
    assert release_check.main([str(repo)]) == 0, "released as this very commit"
    commit(repo, {"a.py": "x = 1\n"}, "work after it")
    capsys.readouterr()
    assert release_check.main([str(repo)]) == 1
    said = capsys.readouterr().err
    assert "v1.0.0 already marks commit" in said and "uv version --bump patch" in said, said
    assert "--package adk-review-tui" in said, said
    commit(repo, {"pyproject.toml": '[project]\nname = "x"\nversion = "1.0.1"\n'}, "bumped")
    assert release_check.main([str(repo)]) == 0


def test_the_labelled_set_counts_a_clean_branchs_false_findings_at_every_severity_each_run() -> None:
    """Read by review: the owner's comments held false minors, which a count of false majors alone never saw. On a
    clean branch every guideline finding, kept or folded, is counted by guideline and run, those flagged possibly
    already done apart, so a change is judged against the spread between runs; a run with no report counts nothing."""
    import labelled_set as labelled

    def finding(check: str, severity: str, held: bool = False) -> dict:
        return {"check": check, "file": "a.py", "line": 1, "lines": [1, 1], "severity": severity, "already_held": held}

    run = {
        "findings": [finding("guideline.altitude", "minor", held=True), finding("rule.lint", "minor")],
        "folded": [finding("guideline.altitude", "minor")],
        "could_not_look": {"rule.lint": "a rule's hole is no guideline's"},
    }
    assert labelled.invented(run) == (Counter({"guideline.altitude": 2}), Counter({"guideline.altitude": 1}))
    rows = labelled.false_findings({"clean-removed-field": [labelled.invented(run), (Counter(), Counter()), None]})
    assert rows[-1] == "| clean-removed-field | guideline.altitude | 2, 0, - | 1, 0, - |", rows
    # Read by review: a guideline that could not look counted as one that invented nothing.
    assert labelled.invented({**run, "could_not_look": {"guideline.complexity": "it failed"}}) is None
    none = labelled.false_findings({"clean-docs": [(Counter(), Counter())] * 2})[-1]
    assert none == "| clean-docs | every guideline | 0, 0 | 0, 0 |", "a branch with none is still measured"


def test_the_labelled_sets_dropped_guard_is_a_defect_on_deleted_lines_alone(labelled_repo) -> None:
    """Read by review: a guideline told to report a defect only in code the branch holds might pass over a guard the
    change deleted, and no labelled branch held that shape. Here the change deletes the guard and adds nothing, so a
    live run counts whether a guideline still names what the branch lost, at the lines around the deletion."""
    import labelled_set as labelled

    name, (repo, made) = "drops-the-guard", labelled_repo
    path, lines = labelled.BRANCHES[name][1]

    head = _git_in(repo, "show", f"{made[name]}:{path}").splitlines()
    assert "amount_cents <= 0" not in "\n".join(head) and head[lines.start - 1].startswith("def charge("), head
    diff = [line for line in _git_in(repo, "diff", "main", made[name], "--", path).splitlines() if line[:1] in "+-"]
    assert [line for line in diff if not line.startswith(("---", "+++"))] == [
        "-    if amount_cents <= 0:",
        '-        raise ValueError("amount must be positive")',
    ], diff


def test_the_labelled_sets_rename_with_its_callers_is_clean_and_names_the_old_name_on_deleted_lines_alone(
    labelled_repo,
) -> None:
    """Read by review on a branch that renamed a function and removed a field with every use of each: guidelines asked
    for a change the head already held, the old names being in the diff's deleted lines. The labelled set holds that
    shape as a clean change, so a live run can count the false findings it draws: nothing at the head names the old
    function, and the diff names it only on lines it deletes."""
    import labelled_set as labelled

    name, (repo, made) = "clean-rename-with-callers", labelled_repo
    assert name in made and labelled.BRANCHES[name][1] is None, "a clean change: nothing to find"

    for path in ("src/payments/charge.py", "tests/test_charge.py"):
        text = _git_in(repo, "show", f"{made[name]}:{path}")
        assert "format_money" in text and "format_amount" not in text, path
    diff = _git_in(repo, "diff", "main", made[name]).splitlines()
    assert any(line.startswith("-") and "format_amount" in line for line in diff), "the old name, deleted"
    assert not any(line.startswith("+") and "format_amount" in line for line in diff), "and added nowhere"


def test_the_labelled_sets_except_with_no_brackets_is_code_its_own_project_runs(labelled_repo) -> None:
    """A model that learned Python before 3.14 can call `except KeyError, ValueError:` a syntax error. The labelled set
    holds the line as a clean change, so a live run counts such a claim where code does not set it aside. It is clean
    only where the project asks for 3.14: under the demo's own 3.12 the line is a real defect."""
    import labelled_set as labelled

    name, (repo, made) = "clean-except-no-brackets", labelled_repo
    assert name in made and labelled.BRANCHES[name][1] is None, "a clean change: nothing to find"

    diff = _git_in(repo, "diff", "main", made[name]).splitlines()
    assert "+    except KeyError, ValueError:" in diff, diff
    ast.parse(_git_in(repo, "show", f"{made[name]}:src/payments/charge.py"))
    assert 'requires-python = ">=3.14"' in _git_in(repo, "show", "main:pyproject.toml")
    tests = _git_in(repo, "show", f"{made[name]}:tests/test_charge.py")
    assert "cents_of({})" in tests and 'cents_of({"cents": "12.50"})' in tests, "each error it catches has its test"


def test_the_copilot_login_is_a_command_of_the_install(monkeypatch, tmp_path: Path) -> None:
    """Measured by walking a first run: the Copilot refusal told an installed user to run `scripts/copilot_login.py`,
    which `uv tool install` never installs and `uv run` needs the checkout for, so the default arm had no way in. The
    login is a console script beside `adk-review`, and the refusal names it."""
    import tomllib

    from adk_review import login
    from adk_review.judge.config import require_ready
    from adk_review.judge.settings import copilot_token

    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert scripts["adk-review-login"] == "adk_review.login:run" and callable(login.run)
    assert login.token_path is copilot_token, "one token path, the reviewer's"
    chose(monkeypatch, "copilot")
    monkeypatch.setenv("GITHUB_COPILOT_TOKEN_DIR", str(tmp_path))
    why = require_ready()
    assert why and "Run `adk-review-login` once" in why and "scripts/" not in why, why


def test_a_measurement_runs_each_review_on_the_arm_and_model_it_names(monkeypatch) -> None:
    """Read by review: the reviewer reads no model variable now, so a live script could no longer pick the arm or the
    model of its runs. `--provider` and `--model` pass to each review, as the command takes them."""
    import measure

    commands = _measured_runs(monkeypatch, measure)
    assert measure.main(["--runs", "1", "--provider", "gemini", "--model", "gemini-x"]) == 0
    (review,) = [argv for argv in commands if "-m" in argv]
    assert review[review.index("--provider") + 1] == "gemini", review
    assert review[review.index("--model") + 1] == "gemini-x", review
