"""The files under `.github` carry what their readers need: each path instruction applies to files the repository
has, each custom agent and skill carries its front matter, the cloud agent's setup workflow is the one Copilot picks
up, every workflow action is pinned by commit, one commit per action in the workflows and the README's sample, and
Dependabot waits the lock's cooldown. The paths these files name are held to the tree in `test_docs.py`, with the
other guides."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path, PurePosixPath

import pytest
import yaml
from conftest import ROOT, in_the_working_tree

from adk_review.judge.rules.pinned_actions import SHA, USES
from adk_review.review import ENGINES

GITHUB = ROOT / ".github"
INSTRUCTIONS = sorted((GITHUB / "instructions").glob("*.instructions.md"))
AGENTS = sorted((GITHUB / "agents").glob("*.agent.md"))
SKILLS = sorted((GITHUB / "skills").glob("*/SKILL.md"))
WORKFLOWS = sorted((GITHUB / "workflows").glob("*.yml"))
#: Every pipeline a reader runs or copies: the workflows, and the README's sample for a pull request.
PIPELINES = [*WORKFLOWS, ROOT / "README.md"]
UV = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["uv"]


def _front_matter(path: Path) -> dict:
    """What stands between the `---` fences at the top of `path`, as YAML reads it, which is how its readers do."""
    match = re.match(r"---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.DOTALL)
    assert match, f"{path.name}: no front matter"
    try:
        front = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise AssertionError(f"{path.name}: front matter that is no YAML: {exc}") from None
    assert isinstance(front, dict), f"{path.name}: front matter that holds no key"
    return front


def test_front_matter_is_read_as_yaml_reads_it(tmp_path: Path) -> None:
    """Read by an outside audit, and reproduced: the front matter was split at each line's first colon, so a folded
    description, `description: >`, read as `>` and passed the length limit at any length, and one that is no YAML,
    `Use when: ...` unquoted, passed where its reader refuses the file."""
    folded = tmp_path / "SKILL.md"
    folded.write_text("---\nname: x\ndescription: >\n  " + "word " * 300 + "\n---\nbody\n", encoding="utf-8")
    assert len(_front_matter(folded)["description"]) > 1024
    broken = tmp_path / "broken.md"
    broken.write_text("---\nname: x\ndescription: Use when: a reviewer asks\n---\nbody\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="no YAML"):
        _front_matter(broken)


def test_each_helper_folder_holds_a_file_or_the_checks_below_would_pass_over_nothing() -> None:
    assert INSTRUCTIONS and AGENTS and SKILLS, "an instructions, agents or skills folder under .github is empty"


@pytest.mark.parametrize("path", INSTRUCTIONS, ids=lambda p: p.name)
def test_each_path_instruction_applies_to_files_the_repository_has(path: Path) -> None:
    present = [PurePosixPath(p) for p in in_the_working_tree()]
    named = _front_matter(path)["applyTo"]  # one string, a comma between two globs, or a list of them
    for glob in [g.strip() for g in (named if isinstance(named, list) else named.split(","))]:
        assert any(p.full_match(glob) for p in present), f"{path.name}: applyTo {glob!r} matches no file"


@pytest.mark.parametrize("path", AGENTS, ids=lambda p: p.name)
def test_each_custom_agent_is_named_after_its_file_and_has_a_description(path: Path) -> None:
    front = _front_matter(path)
    stem = path.name.removesuffix(".agent.md")
    assert front.get("name", stem) == stem, f"{path.name}: a custom agent's name is its file's"
    assert front.get("description"), f"{path.name}: a custom agent needs a description"


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_each_skill_is_named_after_its_folder_and_has_a_description(path: Path) -> None:
    front = _front_matter(path)
    assert front.get("name") == path.parent.name, f"{path.parent.name}: the skill's name must be its folder's"
    assert re.fullmatch(r"[a-z0-9-]{1,64}", front["name"]), f"{front['name']}: lowercase, digits and hyphens only"
    assert 0 < len(front.get("description", "")) <= 1024, f"{front['name']}: a description of at most 1024 characters"


def test_the_setup_workflow_is_the_one_copilot_picks_up() -> None:
    setup = (GITHUB / "workflows" / "copilot-setup-steps.yml").read_text(encoding="utf-8")
    assert "\n  copilot-setup-steps:\n" in setup, "the job must be named copilot-setup-steps"
    minutes = re.search(r"timeout-minutes: (\d+)", setup)
    assert minutes and int(minutes.group(1)) <= 59, "Copilot reads a timeout of at most 59 minutes"


def test_every_pipeline_runs_one_uv_and_one_the_lock_asks_for() -> None:
    """Measured by review: `required-version` reads as a floor, so setup-uv took the newest uv on every run, a release
    of any age, and Azure's pip took whatever was newest too. Each pipeline, and the README's for a pull request, names
    one exact uv, the same everywhere, and one the project's own `required-version` admits."""
    named = {
        path.name: re.findall(
            r"setup-uv@\S+[^\n]*(?:\n\s+with:\n\s+version: \"([\d.]+)\")?", path.read_text(encoding="utf-8")
        )
        for path in PIPELINES
        if "setup-uv@" in path.read_text(encoding="utf-8")
    }
    named["azure-pipelines.yml"] = re.findall(
        r"pip install uv==([\d.]+)", (ROOT / "azure-pipelines.yml").read_text(encoding="utf-8")
    )
    assert all(found and all(found) for found in named.values()) and "README.md" in named, named
    (uv,) = {version for found in named.values() for version in found}
    floor = UV["required-version"].removeprefix(">=")
    assert tuple(map(int, uv.split("."))) >= tuple(map(int, floor.split("."))), (uv, floor)


def test_every_workflow_action_is_pinned_by_commit_and_to_one_commit_across_workflows_and_the_readme() -> None:
    """Dependabot moves the workflows' pins and never those of the README's sample workflow, which would then show
    older commits with nothing to say so: its pull request fails here until the sample moves with them. Each `uses:`
    is read as the `pinned-actions` rule reads it."""
    pinned: dict[str, set[str]] = {}
    for path in PIPELINES:
        for line in path.read_text(encoding="utf-8").splitlines():
            if use := USES.match(line):
                action, ref = use.groups()
                assert SHA.fullmatch(ref), f"{path.name}: {action}@{ref} is not pinned by commit"
                pinned.setdefault(action, set()).add(ref)
    assert [action for action, refs in pinned.items() if len(refs) > 1] == [], "an action pinned to two commits"


def test_every_workflow_checkout_keeps_no_credential_on_disk() -> None:
    """Read by an outside report on Google's elephant-goldfish-model, whose workflows hold to it: `ci.yml` checked out
    with `persist-credentials: false`, the setup Copilot's agent works in did not, so the job's token stayed in
    `.git/config` for every later step to read. GitHub gives Copilot's agent its own token, so the setup needs none."""
    for path in sorted((GITHUB / "workflows").glob("*.yml")):
        for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values():
            for step in job.get("steps", []):
                if str(step.get("uses", "")).startswith("actions/checkout@"):
                    kept = (step.get("with") or {}).get("persist-credentials")
                    assert kept is False, f"{path.name}: a checkout keeps the job's token on disk"


def test_the_release_check_reads_the_tags_checkout_fetched_under_its_own_credential() -> None:
    """Measured on main at 2.1.0: the repository went private, and the step's own fetch of the tags, with no
    credential since checkout keeps none, failed at its user name. Read by review in the pinned checkout's source:
    `fetch-tags` adds every tag's refspec to checkout's own fetch at any depth, under the credential it removes after,
    so the step fetches nothing itself and is handed no token."""
    steps = yaml.safe_load((GITHUB / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]["test"]["steps"]
    (checkout,) = [step for step in steps if str(step.get("uses", "")).startswith("actions/checkout@")]
    assert (checkout.get("with") or {}).get("fetch-tags") is True, checkout
    (step,) = [step for step in steps if "release_check.py" in str(step.get("run", ""))]
    assert "fetch" not in step["run"] and "env" not in step, step


def test_the_parts_ci_runs_side_by_side_hold_every_test_file_once() -> None:
    """Measured in one job, the suite took 27 minutes on Windows, and a release waited on it. The last part takes each
    file the others do not name, so a new file runs with no change to the workflow. A file its list alone names would
    never run, and one its list lacks would run twice."""
    test = yaml.safe_load((GITHUB / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]["test"]
    *named, rest = [part.split() for part in test["strategy"]["matrix"]["tests"]]
    files = [file for part in named for file in part]
    assert files and all((ROOT / file).is_file() for file in files), files
    assert sorted(rest) == sorted(f"--ignore={file}" for file in files)
    assert "uv run pytest -q ${{ matrix.tests }}" in [step.get("run") for step in test["steps"]]


def test_ci_installs_on_windows_with_the_lines_the_readme_gives_and_reviews_with_the_command_they_install() -> None:
    """No pipeline ran an install, and the lines a person on Windows pastes had never run there. The suite runs the
    checkout's own copy, so an install that fails, or leaves a tool out, passes it. A line holds no comment: cmd hands
    a `#` and the words after it to the command, where PowerShell drops them."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    pasted = "".join(re.findall(r"```powershell\n(.*?)```", readme, re.DOTALL)).splitlines()
    installs = [line for line in pasted if line.startswith("uv ")]
    job = yaml.safe_load((GITHUB / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]["install"]
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert job["runs-on"] == "windows-latest" and job["strategy"]["matrix"]["shell"] == ["powershell", "cmd"]
    assert installs and installs == runs[: len(installs)], runs
    assert runs[-1].startswith("adk-review "), "no review with the command just installed"
    assert not [line for line in pasted if " #" in line], pasted


def test_dependabot_proposes_a_release_only_after_the_locks_cooldown_and_no_package_skips_it() -> None:
    """A package three days old or less is the window LiteLLM 1.82.7 and 1.82.8 shipped a credential stealer in.
    Dependabot waits the span `[tool.uv]` gives the lock, for each ecosystem, with no package excluded from it."""
    config = yaml.safe_load((GITHUB / "dependabot.yml").read_text(encoding="utf-8"))
    span = re.fullmatch(r"P(\d+)D", UV["exclude-newer"])
    assert span, "pyproject.toml names no cooldown in days"
    days = {"default-days": int(span.group(1))}
    assert {update["package-ecosystem"]: update["cooldown"] for update in config["updates"]} == {
        "uv": days,
        "github-actions": days,
    }


def test_every_install_runs_the_engines_and_the_tools_the_suite_ran_with() -> None:
    """An install that reads no lock takes the newest release a range admits. Measured: `uv tool install` took a
    google-genai that sends a Gemini call past its deadline again, where the suite and each live check ran the lock's.
    Dependabot gives each engine a pull request of its own, so no other update waits on its measurement."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    locked = {package["name"]: package.get("version") for package in packages}
    pins = {f"{name}=={locked[name]}" for name in (*ENGINES, "ruff", "pyrefly")}
    assert pins <= set(project["dependencies"]), pins - set(project["dependencies"])
    updates = yaml.safe_load((GITHUB / "dependabot.yml").read_text(encoding="utf-8"))["updates"]
    (python,) = [update for update in updates if update["package-ecosystem"] == "uv"]
    assert set(python["groups"]["python"]["exclude-patterns"]) == set(ENGINES)


def test_each_install_command_the_guides_give_waits_the_locks_cooldown() -> None:
    """`uv tool install` reads no lock, so each command a reader copies names the span itself: one left behind, as the
    owner lengthens the wait, takes a release the lock refuses."""
    for name in ("README.md", "GUIDE.md", "CLAUDE.md", "tui/README.md", "Makefile"):
        spans = re.findall(r"--exclude-newer ([^\s`]+)", (ROOT / name).read_text(encoding="utf-8"))
        assert set(spans) == {UV["exclude-newer"]}, (name, spans)
