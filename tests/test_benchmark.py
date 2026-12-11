"""Tests for the script that measures each model."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from stenos.audio import Segment, write_speaker_wav
from stenos.benchmark import Measurement, load_segments, measure, table
from stenos.transcribe import MockBackend

#: A stretch of signal, loud enough to be speech.
SECOND = b"\x00\x04" * 2 * 48_000


def speech(user_id: int, start: float, seconds: int) -> Segment:
    return Segment(user_id=user_id, start=start, pcm=bytearray(SECOND * seconds))


def ticks(*values: float) -> Iterator[float]:
    yield from values


def test_each_model_gets_the_same_segments_and_its_own_time() -> None:
    segments = [speech(11, 0.0, 2), speech(12, 5.0, 3)]
    loaded: list[str] = []

    def loader(model: str) -> MockBackend:
        loaded.append(model)
        return MockBackend()

    clock = ticks(0.0, 1.0, 10.0, 15.0)
    results = measure(segments, ["tiny", "small"], loader=loader, clock=lambda: next(clock))

    assert loaded == ["tiny", "small"]
    assert [(item.model, item.seconds) for item in results] == [("tiny", 1.0), ("small", 5.0)]
    speech_seconds = sum(segment.duration for segment in segments)
    assert results[0].speech == speech_seconds
    assert results[0].segments == 2
    assert results[0].speed == speech_seconds


def test_the_table_has_a_row_for_each_model() -> None:
    rows = table([Measurement("mlx", "small", 120.0, 2400.0, 300)]).splitlines()

    assert rows[0].startswith("| Backend | Model |")
    assert rows[2] == "| mlx | `small` | 40.0 min | 300 | 2.0 min | 20.0x |"


def test_kept_audio_reads_back_as_segments(tmp_path: Path) -> None:
    path = tmp_path / "stenos-general-20260809T150000Z-Alpha-11.wav"
    write_speaker_wav(path, [speech(11, 0.0, 2), speech(11, 10.0, 2)])

    segments = load_segments([path], gap=0.4, min_segment=0.3)

    assert [segment.user_id for segment in segments] == [11, 11]
    assert [round(segment.start) for segment in segments] == [0, 10]


def test_each_model_is_warm_before_the_clock_starts() -> None:
    calls: list[str] = []

    class Counting(MockBackend):
        def transcribe(self, audio: object, language: str | None = None) -> str:
            calls.append("call")
            return "text"

    clock = ticks(0.0, 1.0)
    segments = [speech(11, 0.0, 1)]
    measure(segments, ["tiny"], loader=lambda _model: Counting(), clock=lambda: next(clock))

    # One call before the clock and one timed call for the one segment.
    assert len(calls) == 2
