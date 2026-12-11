"""Tests that docs/contract.md and the code agree.

From 1.0.0, the contract is a promise to each person and each program that
uses Stenos. A change to the code that breaks the promise must fail here, so
that a person decides about it on purpose.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stenos import config as settings
from stenos.bot import build_bot, build_parser
from stenos.config import Config, load_config
from stenos.transcribe import TranscribedSegment
from stenos.transcript import build_sidecar, transcript_paths

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = ROOT / "docs" / "contract.md"

if not CONTRACT.is_file():
    pytest.skip("not a repository checkout, so there is no contract", allow_module_level=True)


def section(title: str) -> str:
    text = CONTRACT.read_text(encoding="utf-8")
    start = text.index(f"## {title}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else len(text)]


def first_column(text: str) -> list[str]:
    """The code in the first cell of each table row."""
    return re.findall(r"^\| `([^`]+)` \|", text, re.MULTILINE)


def table_after(text: str, marker: str) -> str:
    start = text.index(marker)
    end = text.find("\n\n", text.index("| ---", start))
    return text[start : end if end != -1 else len(text)]


def test_the_command_line_options_are_the_contract() -> None:
    options = {
        option
        for action in build_parser()._actions
        for option in action.option_strings
        if option.startswith("--") and option != "--help"
    }
    listed = {item for item in first_column(section("Command line")) if item.startswith("--")}

    assert options == listed


async def test_the_slash_commands_are_the_contract(tmp_path: Path) -> None:
    # Async, because py-cord needs a running event loop to make a bot.
    bot = build_bot(Config(discord_token="x", output_dir=tmp_path))
    group = next(item for item in bot.pending_application_commands if item.name == "record")
    commands = {f"/record {sub.name}" for sub in group.subcommands}

    assert commands == set(first_column(section("Slash commands")))


def test_the_settings_are_the_contract() -> None:
    source = (ROOT / "src" / "stenos" / "config.py").read_text(encoding="utf-8")
    read = set(re.findall(r'_lookup\(env, "([A-Z_]+)"\)', source))
    read |= set(re.findall(r'_read_\w+\(\s*env,\s*"([A-Z_]+)"', source))
    read.add("OPUS_LIBRARY_PATH")  # sink.py reads it

    assert read == set(first_column(section("Settings")))


@pytest.mark.parametrize(
    ("name", "default"),
    [
        ("SEGMENT_GAP", settings.DEFAULT_SEGMENT_GAP),
        ("MIN_SEGMENT", settings.DEFAULT_MIN_SEGMENT),
        ("MAX_SEGMENT", settings.DEFAULT_MAX_SEGMENT),
        ("MAX_BUFFER_MB", settings.DEFAULT_MAX_BUFFER_MB),
        ("MAX_DISK_MB", settings.DEFAULT_MAX_DISK_MB),
        ("DISCONNECT_GRACE", settings.DEFAULT_DISCONNECT_GRACE),
        ("MAX_OUTAGE", settings.DEFAULT_MAX_OUTAGE),
        ("EMPTY_TIMEOUT", settings.DEFAULT_EMPTY_TIMEOUT),
    ],
)
def test_each_number_default_is_the_contract(name: str, default: float) -> None:
    stated = re.search(rf"^\| `{name}` \| `([0-9.]+)` \|", section("Settings"), re.MULTILINE)

    assert stated is not None
    assert float(stated.group(1)) == default


def test_the_other_defaults_are_the_contract() -> None:
    config = load_config({"DISCORD_TOKEN": "x"}, use_dotenv=False)
    text = section("Settings")

    assert f"| `WHISPER_MODEL` | `{config.whisper_model}` |" in text
    assert f"| `OUTPUT_DIR` | `{config.output_dir}` |" in text
    assert config.whisper_backend == "auto" and "| `WHISPER_BACKEND` | `auto` |" in text
    assert config.language is None and "| `LANGUAGE` | `auto` |" in text
    assert config.keep_audio is False and "| `KEEP_AUDIO` | `false` |" in text
    assert config.output_formats == () and "| `OUTPUT_FORMATS` | empty |" in text


def test_the_file_names_are_the_contract(tmp_path: Path) -> None:
    at = datetime(2026, 8, 9, 15, 0, 0, tzinfo=UTC)
    transcript, sidecar = transcript_paths(tmp_path, "voice: general", at)

    assert transcript.name == "stenos-voice-general-20260809T150000Z.txt"
    assert sidecar.name == "stenos-voice-general-20260809T150000Z.json"
    transcript.touch()
    assert transcript_paths(tmp_path, "voice: general", at)[0].name.endswith("Z-2.txt")
    assert "`<time>` is the start of the recording in UTC, as `YYYYMMDDTHHMMSSZ`." in (
        section("Files")
    )


def test_the_sidecar_keys_are_the_contract() -> None:
    sidecar = build_sidecar(
        [
            TranscribedSegment(
                user_id=11,
                start=0.0,
                duration=1.0,
                text="hello",
                suppressed="silence",
                no_speech=0.1,
                logprob=-0.2,
            )
        ],
        {11: "Alpha"},
        channel="general",
        recorded_at=datetime(2026, 8, 9, tzinfo=UTC),
        duration=1.0,
        backend="mock",
        model="small",
    )
    text = section("The sidecar")
    top = first_column(table_after(text, "| Key | Type | Contents |"))
    segment = first_column(table_after(text, "Each segment has these keys:"))

    assert sidecar["version"] == 1
    assert list(sidecar) == top
    assert list(sidecar["segments"][0]) == segment
