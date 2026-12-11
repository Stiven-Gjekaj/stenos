"""Write the winget manifests and the Homebrew formula for one release.

The release workflow runs this after it writes SHA256SUMS, and attaches the
files to the draft release. A person then submits them:

- the three winget files to microsoft/winget-pkgs, in
  manifests/s/Stiven-Gjekaj/Stenos/<version>/
- stenos.rb to the tap repository Stiven-Gjekaj/homebrew-tap, in Formula/

    python scripts/package_manifests.py --tag v0.3.0 --sums assets/SHA256SUMS --out assets

docs/releasing.md gives the steps.
"""

from __future__ import annotations

import argparse
from pathlib import Path

REPOSITORY = "https://github.com/Stiven-Gjekaj/stenos"
IDENTIFIER = "Stiven-Gjekaj.Stenos"
SUMMARY = "A Discord bot that records each voice in a call and transcribes the call on your machine"
MANIFEST_VERSION = "1.28.0"

#: The long description of the winget package.
DESCRIPTION = (
    "Stenos joins a Discord voice channel and records each person on a separate stream. "
    "When the call ends, it transcribes each stream on the same machine with Whisper, and "
    "writes one transcript with a time and a speaker on each line. No audio leaves the machine."
)

#: Homebrew wants fewer than 80 characters and no article at the start.
HOMEBREW_DESC = "Discord bot that records each voice in a call and transcribes it locally"


def read_sums(text: str) -> dict[str, str]:
    """The SHA-256 of each file, from the lines that sha256sum writes."""
    sums: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            digest, name = parts
            sums[name.lstrip("*")] = digest.lower()
    return sums


def asset_url(tag: str, name: str) -> str:
    return f"{REPOSITORY}/releases/download/{tag}/{name}"


def winget(tag: str, sums: dict[str, str]) -> dict[str, str]:
    """The three files of a winget manifest, by file name."""
    version = tag.removeprefix("v")
    archive = "stenos-windows-x86_64.zip"
    header = f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.{{}}.{MANIFEST_VERSION}.schema.json\n"
    common = f"PackageIdentifier: {IDENTIFIER}\nPackageVersion: {version}\n"
    return {
        f"{IDENTIFIER}.yaml": header.format("version")
        + common
        + f"DefaultLocale: en-US\nManifestType: version\nManifestVersion: {MANIFEST_VERSION}\n",
        f"{IDENTIFIER}.installer.yaml": header.format("installer")
        + common
        + "InstallerType: zip\n"
        + "NestedInstallerType: portable\n"
        + "NestedInstallerFiles:\n"
        + "  - RelativeFilePath: stenos-windows-x86_64\\stenos.exe\n"
        + "    PortableCommandAlias: stenos\n"
        + "Installers:\n"
        + "  - Architecture: x64\n"
        + f"    InstallerUrl: {asset_url(tag, archive)}\n"
        + f'    InstallerSha256: "{sums[archive].upper()}"\n'
        + f"ManifestType: installer\nManifestVersion: {MANIFEST_VERSION}\n",
        f"{IDENTIFIER}.locale.en-US.yaml": header.format("defaultLocale")
        + common
        + "PackageLocale: en-US\n"
        + "Publisher: Stiven Gjekaj\n"
        + "PublisherUrl: https://github.com/Stiven-Gjekaj\n"
        + "PackageName: Stenos\n"
        + f"PackageUrl: {REPOSITORY}\n"
        + "License: GPL-3.0-or-later\n"
        + f"LicenseUrl: {REPOSITORY}/blob/main/LICENSE\n"
        + f"ShortDescription: {SUMMARY}\n"
        + f"Description: {DESCRIPTION}\n"
        + "Moniker: stenos\n"
        + "Tags:\n  - discord\n  - transcription\n  - whisper\n"
        + f"ReleaseNotesUrl: {REPOSITORY}/releases/tag/{tag}\n"
        + f"ManifestType: defaultLocale\nManifestVersion: {MANIFEST_VERSION}\n",
    }


def homebrew(tag: str, sums: dict[str, str]) -> str:
    """The Homebrew formula, for macOS on Apple Silicon and Linux."""

    def source(target: str) -> str:
        name = f"stenos-{target}.zip"
        return f'      url "{asset_url(tag, name)}"\n      sha256 "{sums[name]}"\n'

    return (
        "# scripts/package_manifests.py in the Stenos repository writes this file\n"
        "# from the SHA256SUMS of the release. Change the script, and not this file.\n"
        "class Stenos < Formula\n"
        f'  desc "{HOMEBREW_DESC}"\n'
        f'  homepage "{REPOSITORY}"\n'
        f'  version "{tag.removeprefix("v")}"\n'
        '  license "GPL-3.0-or-later"\n'
        "\n"
        "  on_macos do\n"
        "    on_arm do\n"
        f"{source('macos-arm64')}"
        "    end\n"
        "  end\n"
        "\n"
        "  on_linux do\n"
        "    on_intel do\n"
        f"{source('linux-x86_64')}"
        "    end\n"
        "    on_arm do\n"
        f"{source('linux-arm64')}"
        "    end\n"
        "  end\n"
        "\n"
        "  def install\n"
        '    bin.install "stenos"\n'
        "  end\n"
        "\n"
        "  test do\n"
        '    assert_match version.to_s, shell_output("#{bin}/stenos --version")\n'
        "  end\n"
        "end\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", required=True, help="the release tag, such as v0.3.0")
    parser.add_argument("--sums", required=True, type=Path, help="the SHA256SUMS file")
    parser.add_argument("--out", required=True, type=Path, help="the directory to write to")
    args = parser.parse_args()

    sums = read_sums(args.sums.read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    for name, body in winget(args.tag, sums).items():
        (args.out / name).write_text(body, encoding="utf-8", newline="\n")
    (args.out / "stenos.rb").write_text(homebrew(args.tag, sums), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
