"""Tests for the winget manifests and the Homebrew formula."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "package_manifests.py"

if not SCRIPT.is_file():
    pytest.skip("not a repository checkout, so there is no script", allow_module_level=True)

import yaml  # noqa: E402  after the skip, which must not need a dev dependency

TARGETS = ["linux-x86_64", "linux-arm64", "macos-arm64", "windows-x86_64"]


def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("package_manifests", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sums_text() -> str:
    # The digest of each archive is different, so a mixed up row fails.
    return "".join(f"{str(index) * 64}  stenos-{name}.zip\n" for index, name in enumerate(TARGETS))


def test_the_checksums_are_read_as_sha256sum_writes_them() -> None:
    sums = script().read_sums(sums_text() + "abc  *install.sh\nnot a line\n")

    assert sums["stenos-windows-x86_64.zip"] == "3" * 64
    assert sums["install.sh"] == "abc"


def test_the_winget_installer_points_at_the_windows_archive() -> None:
    files = script().winget("v0.3.0", script().read_sums(sums_text()))
    installer = yaml.safe_load(files["Stiven-Gjekaj.Stenos.installer.yaml"])

    assert installer["PackageVersion"] == "0.3.0"
    assert installer["InstallerType"] == "zip"
    assert installer["NestedInstallerFiles"][0]["PortableCommandAlias"] == "stenos"
    entry = installer["Installers"][0]
    assert entry["InstallerUrl"].endswith("/download/v0.3.0/stenos-windows-x86_64.zip")
    assert entry["InstallerSha256"] == "3" * 64
    for body in files.values():
        assert yaml.safe_load(body)["ManifestVersion"] == "1.28.0"


def test_the_formula_has_the_archive_of_each_platform() -> None:
    formula = script().homebrew("v0.3.0", script().read_sums(sums_text()))

    assert 'version "0.3.0"' in formula
    assert 'sha256 "' + "2" * 64 + '"' in formula
    assert "stenos-macos-arm64.zip" in formula
    assert "stenos-linux-x86_64.zip" in formula
    assert "stenos-windows" not in formula


def test_the_script_writes_four_files(tmp_path: Path) -> None:
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(sums_text(), encoding="utf-8")

    command = [sys.executable, str(SCRIPT), "--tag", "v0.3.0"]
    subprocess.run([*command, "--sums", str(sums), "--out", str(tmp_path)], check=True)

    assert sorted(path.name for path in tmp_path.iterdir() if path.name != "SHA256SUMS") == [
        "Stiven-Gjekaj.Stenos.installer.yaml",
        "Stiven-Gjekaj.Stenos.locale.en-US.yaml",
        "Stiven-Gjekaj.Stenos.yaml",
        "stenos.rb",
    ]


def test_the_formula_description_passes_the_homebrew_audit() -> None:
    # brew style refused the first formula: 88 characters, and an article.
    description = script().HOMEBREW_DESC

    assert len(description) < 80
    assert description.split()[0].lower() not in {"a", "an", "the"}
    assert f'desc "{description}"' in script().homebrew("v1.0.0", script().read_sums(sums_text()))
