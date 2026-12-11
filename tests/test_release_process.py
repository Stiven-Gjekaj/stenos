"""Tests for the release workflow and the version it reads.

A person pushes a tag such as v0.3.0, and the release workflow builds from it.
The trigger is a GitHub event, so these tests cannot run it. They check the
joins instead: the tag pattern, the version in pyproject.toml, and the
changelog section that becomes the release notes.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"

# These tests check the repository, not the installed package. platforms.yml
# runs the suite from a directory that has only the tests and pyproject.toml,
# with no .github and no dev dependencies. The skip comes before the import of
# yaml, because that environment does not have yaml.
if not WORKFLOWS.is_dir():
    pytest.skip(
        "not a repository checkout, so there are no workflows to check",
        allow_module_level=True,
    )

import yaml  # noqa: E402  after the skip, which must not need a dev dependency

#: A version as pyproject.toml writes it: 1.2.3, or 1.2.3rc1 for a pre-release.
PACKAGE_VERSION = re.compile(r"^\d+\.\d+\.\d+((a|b|rc)\d+)?$")


def workflow(name: str) -> dict:
    """One workflow as parsed YAML.

    YAML 1.1 reads a bare ``on:`` key as True, and PyYAML does the same, so
    the caller reads the triggers through both keys.
    """
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def triggers(name: str) -> dict:
    document = workflow(name)
    return document.get("on", document.get(True))


def packaged_version() -> str:
    packaging = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(packaging["project"]["version"])


def release_step(name: str) -> dict:
    for job in workflow("release.yml")["jobs"].values():
        for step in job["steps"]:
            if step.get("name", "").startswith(name):
                return step
    raise AssertionError(f"release.yml has no step that starts with {name!r}")


@pytest.mark.parametrize("name", sorted(path.name for path in WORKFLOWS.glob("*.yml")))
def test_every_workflow_parses(name: str) -> None:
    # GitHub ignores a workflow with a syntax error. That looks the same as a
    # trigger that did not fire.
    assert isinstance(workflow(name), dict)


def test_a_pushed_version_tag_starts_a_release() -> None:
    assert triggers("release.yml")["push"]["tags"] == ["v*"]


def test_a_build_without_a_tag_is_still_possible() -> None:
    # This is the only way to test the release workflow without a release.
    assert "tag" in triggers("release.yml")["workflow_dispatch"]["inputs"]


def test_the_old_release_marker_is_gone() -> None:
    assert not (ROOT / ".github" / "release-version").exists()
    assert not (WORKFLOWS / "tag.yml").exists()


def test_the_packaged_version_is_a_semantic_version() -> None:
    assert PACKAGE_VERSION.match(packaged_version()), packaged_version()


@pytest.mark.parametrize(
    ("tag", "package"),
    [
        ("v0.3.0", "0.3.0"),
        ("v1.0.0-rc.1", "1.0.0rc1"),
        ("v1.0.0-beta.2", "1.0.0b2"),
        ("v1.0.0-alpha.3", "1.0.0a3"),
    ],
)
def test_the_workflow_turns_a_tag_into_the_package_version(tag: str, package: str) -> None:
    # The workflow does this with sed. The test does the same replacements, so a
    # change to one side without the other fails here.
    script = release_step("Verify the tag")["run"]
    assert "s/-alpha\\./a/; s/-beta\\./b/; s/-rc\\./rc/" in script

    converted = tag.removeprefix("v")
    for marker, short in (("-alpha.", "a"), ("-beta.", "b"), ("-rc.", "rc")):
        converted = converted.replace(marker, short)
    assert converted == package
    assert PACKAGE_VERSION.match(converted)


def test_a_release_reads_its_notes_from_the_changelog() -> None:
    assert "CHANGELOG.md" in release_step("Read the release notes")["run"]


def test_the_release_is_a_draft() -> None:
    # A person publishes the release after a read of the notes.
    assert "--draft" in release_step("Create the draft release")["run"]


def test_this_version_has_notes_to_release() -> None:
    # The workflow makes the same check. This finds the problem before a tag.
    base = re.match(r"\d+\.\d+\.\d+", packaged_version())
    assert base is not None
    heading = re.compile(rf"^## {re.escape(base.group(0))}([ \t(]|$)", re.MULTILINE)

    assert heading.search((ROOT / "CHANGELOG.md").read_text(encoding="utf-8")), (
        f"CHANGELOG.md has no '## {base.group(0)}' section"
    )


def test_the_release_badge_resolves_from_github() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "img.shields.io/badge/release-" not in readme
    badge = next(line for line in readme.splitlines() if "label=release" in line)
    assert "include_prereleases" not in badge


def test_the_container_image_is_built_and_checked_in_ci() -> None:
    steps = workflow("ci.yml")["jobs"]["container"]["steps"]
    script = "\n".join(step.get("run", "") for step in steps)

    assert "docker build" in script
    assert "opus loaded      True" in script
    assert "backend usable   True" in script


def test_the_image_writes_where_the_volume_is() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert 'VOLUME ["/data"]' in dockerfile
    assert "OUTPUT_DIR=/data/transcripts" in dockerfile
    assert "libopus0" in dockerfile


def test_signing_runs_only_when_its_secrets_exist() -> None:
    # A fork or a repository with no certificate must still release.
    mac = release_step("Sign and notarize on macOS")
    windows = release_step("Sign on Windows")

    assert "env.HAS_APPLE_KEY == 'true'" in mac["if"]
    assert "env.HAS_WINDOWS_KEY == 'true'" in windows["if"]
    assert "--options runtime" in mac["run"]
    assert "notarytool submit" in mac["run"]
    assert (ROOT / "packaging" / "macos" / "entitlements.plist").is_file()


def test_signing_comes_before_the_executable_is_packaged() -> None:
    steps = workflow("release.yml")["jobs"]["executables"]["steps"]
    names = [step.get("name", "") for step in steps]

    assert names.index("Sign and notarize on macOS") < names.index("Package")
    assert names.index("Sign on Windows") < names.index("Package")


def test_pypi_waits_for_a_person_to_publish_the_release() -> None:
    # An upload to PyPI cannot be undone. A draft is not a decision.
    on = triggers("pypi.yml")
    assert on["release"] == {"types": ["published"]}
    assert set(on) == {"release", "workflow_dispatch"}
    assert on["workflow_dispatch"]["inputs"]["tag"]["required"] is True
    job = workflow("pypi.yml")["jobs"]["publish"]

    assert job["if"] == "vars.PUBLISH_PYPI == 'true'"
    assert job["permissions"]["id-token"] == "write"


def test_the_draft_has_the_package_manifests() -> None:
    steps = workflow("release.yml")["jobs"]["publish"]["steps"]
    names = [step.get("name", "") for step in steps]

    assert names.index("Write the checksums") < names.index("Write the package manifests")
    assert names.index("Write the package manifests") < names.index("Create the draft release")


def test_the_executable_keeps_the_window() -> None:
    spec = (ROOT / "packaging" / "stenos.spec").read_text(encoding="utf-8")
    excludes = spec[spec.index("excludes=[") : spec.index("]", spec.index("excludes=["))]

    assert '"tkinter"' not in excludes
    assert "stenos.window" in spec
    assert "interface        available" in release_step("Check the executable runs")["run"]


def test_the_executables_use_a_python_that_has_tkinter() -> None:
    # The arm64 Linux runner has a system Python 3.12 with no tkinter, and uv
    # chose it, so the first build of the 1.0 release could not open the window.
    env = workflow("release.yml")["jobs"]["executables"]["env"]

    assert env["UV_PYTHON_PREFERENCE"] == "only-managed"


@pytest.mark.parametrize("name", sorted(path.name for path in WORKFLOWS.glob("*.yml")))
def test_each_action_is_pinned_to_a_commit(name: str) -> None:
    # Issue #14. A tag can move. The release builds the executables that people
    # check against SHA256SUMS, and a moved tag could change that build.
    # Dependabot updates a SHA pin and its version comment together.
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    uses = re.findall(r"uses:\s*(\S+)(.*)", text)
    local = {"./"}

    for target, rest in uses:
        if any(target.startswith(prefix) for prefix in local):
            continue
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", target), f"{name}: {target}"
        assert re.match(r"\s*# v\d+\.\d+\.\d+$", rest), f"{name}: {target} has no version comment"
