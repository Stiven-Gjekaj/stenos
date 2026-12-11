"""Tests that the documentation agrees with the code.

The README does not state counts any more, such as the number of tests or the
length of each file. Each commit made those counts wrong. These tests check the
statements that stay true until a person changes the code they describe.
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src" / "stenos"
CHANGELOG = ROOT / "CHANGELOG.md"
ARCHITECTURE = ROOT / "docs" / "architecture.md"

# The wheel carries the package and a copy of the tests, but no README and no
# sources to measure. platforms.yml runs the suite from exactly that, so there
# is nothing here for it to check.
if not (ROOT / "README.md").is_file() or not SOURCE.is_dir():
    pytest.skip(
        "not a repository checkout, so there is no README to check",
        allow_module_level=True,
    )


def readme() -> str:
    return (ROOT / "README.md").read_text(encoding="utf-8")


def lines_in(path: Path) -> int:
    """Lines in one file, counted the way the README's table counts them."""
    return len(path.read_text(encoding="utf-8").splitlines())


def test_the_changelog_reads_newest_first() -> None:
    # It did not. Each of 0.2.0 and 0.2.1 was inserted above the section that
    # was newest when it was written, which is the section below the one it
    # should have gone above, so the two arrived in the order they were cut
    # rather than the reverse of it. A reader takes the top entry as current.
    headings = re.findall(
        r"^## (\d+)\.(\d+)\.(\d+)", CHANGELOG.read_text(encoding="utf-8"), re.MULTILINE
    )
    versions = [tuple(int(part) for part in heading) for heading in headings]

    assert versions == sorted(versions, reverse=True), versions


def module_exports() -> dict[str, set[str]]:
    """What each module of the package declares in ``__all__``."""
    exports: dict[str, set[str]] = {}
    for path in sorted(SOURCE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                getattr(target, "id", "") == "__all__" for target in node.targets
            ):
                names = {element.value for element in node.value.elts}  # type: ignore[attr-defined]
                exports[path.stem] = names
    return exports


def test_every_name_one_module_takes_from_another_is_exported() -> None:
    # backend_status and OPUS_PATH_VARIABLE were both imported by bot.py and
    # absent from the __all__ of the module they came from. Nothing breaks
    # while the import is spelled out, so the lists drifted from what they
    # describe and stopped being an account of the surface between modules.
    exports = module_exports()
    missing: list[str] = []

    for path in sorted(SOURCE.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom) or node.level != 1 or node.module is None:
                continue
            declared = exports.get(node.module)
            if declared is None:
                continue
            missing += [
                f"{path.name} takes {alias.name} from {node.module}, which does not export it"
                for alias in node.names
                if alias.name not in declared
            ]

    assert not missing, "\n".join(missing)


#: How many the project actually declares.
_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def declared_dependencies() -> int:
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return len(declared["project"]["dependencies"])


def test_the_contributing_guide_counts_the_dependencies() -> None:
    # Written out in words there, and stale for the same reason and since the
    # same commit. It is the sentence asking contributors not to add more.
    guide = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    stated = re.search(r"Stenos has (\w+) direct runtime dependencies", guide)

    assert stated is not None, "the guide no longer states a count"
    assert stated.group(1) == _WORDS[declared_dependencies()]


def package_symbols() -> set[str]:
    """Every module, class, function, and module level name the package defines."""
    found: set[str] = set()
    for path in sorted(SOURCE.glob("*.py")):
        found.add(path.name)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                found.add(node.name)
            elif isinstance(node, ast.Assign):
                found |= {target.id for target in node.targets if isinstance(target, ast.Name)}
            elif isinstance(node, ast.Dict):
                for key in node.keys:
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        found.add(key.value)
            elif (
                isinstance(node, ast.Subscript)
                and isinstance(node.slice, ast.Constant)
                and isinstance(node.slice.value, str)
            ):
                found.add(node.slice.value)
    return found


def documented_settings() -> set[str]:
    """Environment variables, which the architecture page names alongside code."""
    source = (SOURCE / "config.py").read_text(encoding="utf-8")
    return set(re.findall(r'"([A-Z][A-Z_]+)"', source))


def test_the_architecture_page_names_things_that_exist() -> None:
    # It described the sink by a function called pcm_to_mono, and went on
    # doing so after that function was replaced and then removed. A page about
    # internals is read by somebody about to go and find them.
    known = package_symbols() | documented_settings()
    named = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*(?:\.py)?)`", ARCHITECTURE.read_text("utf-8")))
    missing = sorted(named - known)

    assert not missing, f"named on the architecture page and absent from the package: {missing}"


#: A line of the documented --check sample: a field name, then its value.
_REPORT_FIELD = re.compile(r"^([a-z][a-z ]*[a-z])  +\S")


def reported_fields(report: str) -> list[str]:
    return [
        match.group(1)
        for line in report.splitlines()
        if (match := _REPORT_FIELD.match(line)) is not None
    ]


def test_the_documented_check_output_lists_the_fields_it_really_prints() -> None:
    # The sample on the troubleshooting page sat at the 0.1.2 output for two
    # releases, missing the eight lines added since, which are the ones that
    # page asks a reader to look at. Nothing noticed because nothing compared
    # it with the command.
    from stenos.bot import describe_environment
    from stenos.config import Config

    real = describe_environment(Config(discord_token="x", output_dir=ROOT / "transcripts"))
    page = (ROOT / "docs" / "troubleshooting.md").read_text(encoding="utf-8")
    sample = re.search(r"^stenos \d[^\n]*\n(.*?)^```", page, re.MULTILINE | re.DOTALL)

    assert sample is not None, "the troubleshooting page has no --check sample"
    assert reported_fields(sample.group(1)) == reported_fields(real)
