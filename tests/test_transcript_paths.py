"""Tests for timestamp rendering and portable output paths."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from stenos.transcript import (
    format_timestamp,
    sanitize_filename,
    speaker_from_filename,
    transcript_paths,
    transcript_stem,
)

RECORDED_AT = datetime(2026, 8, 1, 16, 14, 43, tzinfo=UTC)

WINDOWS_ILLEGAL = '<>:"/\\|?*'


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "[00:00:00]"),
        (9, "[00:00:09]"),
        (60, "[00:01:00]"),
        (252, "[00:04:12]"),
        (259, "[00:04:19]"),
        (3600, "[01:00:00]"),
        (3661, "[01:01:01]"),
    ],
)
def test_offsets_render_as_clock_times(seconds: float, expected: str) -> None:
    assert format_timestamp(seconds) == expected


def test_fractional_seconds_are_truncated() -> None:
    assert format_timestamp(252.9) == "[00:04:12]"


def test_negative_offsets_clamp_to_zero() -> None:
    assert format_timestamp(-5.0) == "[00:00:00]"


def test_hours_are_not_wrapped_at_a_day() -> None:
    assert format_timestamp(90_000) == "[25:00:00]"


def test_illegal_windows_characters_are_replaced() -> None:
    cleaned = sanitize_filename("voice: general <main>")

    assert cleaned == "voice-general-main"
    assert not any(character in cleaned for character in WINDOWS_ILLEGAL)


@pytest.mark.parametrize("character", list(WINDOWS_ILLEGAL))
def test_every_illegal_character_is_removed(character: str) -> None:
    cleaned = sanitize_filename(f"team{character}chat")

    assert character not in cleaned


def test_path_separators_cannot_escape_the_output_directory() -> None:
    cleaned = sanitize_filename("../../etc/passwd")

    assert "/" not in cleaned
    assert "\\" not in cleaned
    assert not cleaned.startswith(".")


def test_control_characters_are_removed() -> None:
    assert "\x07" not in sanitize_filename("bell\x07channel")


def test_whitespace_becomes_a_single_separator() -> None:
    assert sanitize_filename("general   voice  chat") == "general-voice-chat"


def test_trailing_dots_and_spaces_are_stripped() -> None:
    # Windows silently drops these, which would make two channels collide.
    assert sanitize_filename("standup...  ") == "standup"


@pytest.mark.parametrize("reserved", ["CON", "nul", "COM1", "LPT9", "aux"])
def test_reserved_device_names_are_escaped(reserved: str) -> None:
    cleaned = sanitize_filename(reserved)

    assert cleaned.split(".")[0].upper() not in {"CON", "NUL", "COM1", "LPT9", "AUX"}


def test_reserved_name_with_an_extension_is_escaped() -> None:
    assert sanitize_filename("NUL.txt").split(".")[0].upper() != "NUL"


def test_non_ascii_channel_names_are_preserved() -> None:
    # Every supported platform accepts UTF-8 file names.
    assert sanitize_filename("bisedë-ekipi") == "bisedë-ekipi"
    assert sanitize_filename("会議") == "会議"


def test_empty_or_fully_stripped_names_fall_back() -> None:
    assert sanitize_filename("") == "channel"
    assert sanitize_filename("...") == "channel"
    assert sanitize_filename("///") == "channel"


def test_long_names_are_truncated() -> None:
    cleaned = sanitize_filename("x" * 500)

    assert len(cleaned) <= 80


def test_long_non_ascii_names_are_cut_to_a_byte_limit() -> None:
    # A file system limits a name to 255 bytes, not characters. Eighty
    # characters of three bytes each passed the character limit and then
    # failed when the transcript was written.
    cleaned = sanitize_filename("\u4f1a" * 80)

    assert len(cleaned.encode("utf-8")) <= 120
    assert cleaned == "\u4f1a" * 40


def test_the_byte_limit_never_splits_a_character() -> None:
    cleaned = sanitize_filename("a" + "\U0001f600" * 40)

    assert len(cleaned.encode("utf-8")) <= 120
    assert cleaned.encode("utf-8").decode("utf-8") == cleaned


def test_long_ascii_names_do_not_change() -> None:
    assert sanitize_filename("a" * 80) == "a" * 80
    assert sanitize_filename("a" * 200) == "a" * 80


def test_truncation_does_not_leave_a_trailing_separator() -> None:
    cleaned = sanitize_filename(("word " * 40).strip())

    assert not cleaned.endswith("-")


def test_stem_uses_the_iso_basic_timestamp() -> None:
    stem = transcript_stem("general", RECORDED_AT)

    assert stem == "stenos-general-20260801T161443Z"
    assert ":" not in stem


def test_paths_share_a_stem_and_differ_by_suffix(tmp_path: Path) -> None:
    transcript, sidecar = transcript_paths(tmp_path, "general", RECORDED_AT)

    assert transcript.name == "stenos-general-20260801T161443Z.txt"
    assert sidecar.name == "stenos-general-20260801T161443Z.json"
    assert transcript.parent == tmp_path


def test_paths_are_built_with_pathlib(tmp_path: Path) -> None:
    transcript, sidecar = transcript_paths(tmp_path, "voice: general <main>", RECORDED_AT)

    assert isinstance(transcript, Path)
    assert isinstance(sidecar, Path)
    assert transcript.parent == tmp_path


def test_a_hostile_channel_name_produces_a_writable_path(tmp_path: Path) -> None:
    transcript, _sidecar = transcript_paths(tmp_path, 'voice: general <main> | "x"?*', RECORDED_AT)

    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("line", encoding="utf-8")

    assert transcript.read_text(encoding="utf-8") == "line"


def test_a_second_recording_does_not_overwrite_the_first(tmp_path: Path) -> None:
    # A stem carries the channel and the second it started. One bot in two
    # servers that both have a channel called general, both started in the same
    # second, share it, and writing a transcript truncates.
    first = transcript_paths(tmp_path, "general", RECORDED_AT)
    first[0].write_text("the first recording", encoding="utf-8")
    first[1].write_text("{}", encoding="utf-8")

    second = transcript_paths(tmp_path, "general", RECORDED_AT)

    assert second[0] != first[0]
    assert second[1] != first[1]
    # The pair stays together, so a sidecar always names its own transcript.
    assert second[0].stem == second[1].stem
    assert first[0].read_text(encoding="utf-8") == "the first recording"


def test_a_free_name_takes_no_counter(tmp_path: Path) -> None:
    transcript, sidecar = transcript_paths(tmp_path, "general", RECORDED_AT)

    assert transcript.name.endswith("Z.txt")
    assert sidecar.name.endswith("Z.json")


def test_a_half_written_pair_is_still_stepped_over(tmp_path: Path) -> None:
    # Only the sidecar exists, because writing the transcript failed. Reusing
    # the stem would leave a sidecar describing a different recording.
    taken = transcript_paths(tmp_path, "general", RECORDED_AT)
    taken[1].write_text("{}", encoding="utf-8")

    transcript, _sidecar = transcript_paths(tmp_path, "general", RECORDED_AT)

    assert transcript != taken[0]


def test_an_audio_file_says_who_it_belongs_to() -> None:
    assert speaker_from_filename("stenos-general-20260809T150000Z-Alpha-11") == (11, "Alpha")


def test_the_identifier_survives_a_stem_full_of_dashes() -> None:
    # A stem carries the channel name, which can be anything.
    found = speaker_from_filename("stenos-my-team-call-20260809T150000Z-Bravo-22")

    assert found == (22, "Bravo")


def test_a_dash_in_a_display_name_costs_the_name_and_not_the_identifier() -> None:
    # The format is not unambiguous and the docstring says so. What matters is
    # that the identifier, which the sidecar and the merge order key on, is
    # unaffected.
    found = speaker_from_filename("stenos-general-20260809T150000Z-Alpha-Bravo-33")

    assert found is not None
    assert found[0] == 33


def test_a_file_this_project_did_not_write_has_no_speaker() -> None:
    assert speaker_from_filename("some-recording") is None
    assert speaker_from_filename("interview") is None
