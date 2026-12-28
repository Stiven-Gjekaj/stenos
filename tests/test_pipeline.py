"""Tests for the offline recording pipeline, from sink to written files."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from helpers import ScriptedClock
from stenos import bot as bot_module
from stenos import pipeline as pipeline_module
from stenos.audio import Segment, write_speaker_wav
from stenos.config import Config
from stenos.pipeline import RecordingResult, discard_audio, run_pipeline
from stenos.sink import BYTES_PER_SECOND, TimestampedSink
from stenos.transcribe import MockBackend

RECORDED_AT = datetime(2026, 8, 1, 16, 14, 43, tzinfo=UTC)

#: One Discord voice frame is 20 ms of audio. The amplitude matters as well as
#: the length: transcription suppresses text over audio with nothing in it, so
#: a fixture standing in for speech has to be loud enough to be speech.
FRAME = b"\x00\x04" * (BYTES_PER_SECOND // 100)


def build_sink(
    packets: Sequence[tuple[float, int]], *, segment_gap: float = 0.4
) -> TimestampedSink:
    sink = TimestampedSink(
        segment_gap=segment_gap,
        clock=ScriptedClock([timestamp for timestamp, _ in packets]),
    )
    for _, user in packets:
        sink.write(FRAME, user)
    return sink


def speech(start: float, user: int, frames: int = 40) -> list[tuple[float, int]]:
    """A continuous burst of frames from one user, 20 ms apart."""
    return [(start + index * 0.02, user) for index in range(frames)]


def config_for(tmp_path: Path, **overrides: object) -> Config:
    defaults: dict[str, object] = {
        "discord_token": "token",
        "output_dir": tmp_path,
        "min_segment": 0.3,
        "whisper_model": "small",
    }
    defaults.update(overrides)
    return Config(**defaults)  # type: ignore[arg-type]


def run(
    tmp_path: Path,
    packets: Sequence[tuple[float, int]],
    names: dict[int, str],
    *,
    backend: MockBackend | None = None,
    **overrides: object,
) -> RecordingResult:
    return run_pipeline(
        build_sink(packets),
        names,
        channel_name="general",
        config=config_for(tmp_path, **overrides),
        backend=backend or MockBackend(),
        recorded_at=RECORDED_AT,
    )


def test_two_speakers_produce_an_ordered_transcript(tmp_path: Path) -> None:
    packets = speech(0.0, 11) + speech(5.0, 22) + speech(10.0, 11)
    backend = MockBackend(texts=["so about the asset pipeline", "which part broke", "the exporter"])

    result = run(tmp_path, packets, {11: "Alpha", 22: "Bravo"}, backend=backend)

    assert result.transcript_path.read_text(encoding="utf-8") == (
        "[00:00:00] Alpha: so about the asset pipeline\n"
        "[00:00:05] Bravo: which part broke\n"
        "[00:00:10] Alpha: the exporter\n"
    )


def test_late_joiner_lands_at_its_offset(tmp_path: Path) -> None:
    # The drift failure this project exists to avoid: a speaker who joins two
    # minutes in must appear two minutes in.
    packets = speech(0.0, 11) + speech(120.0, 22)
    backend = MockBackend(texts=["opening remarks", "joined late"])

    result = run(tmp_path, packets, {11: "Alpha", 22: "Bravo"}, backend=backend)

    assert result.transcript_path.read_text(encoding="utf-8") == (
        "[00:00:00] Alpha: opening remarks\n[00:02:00] Bravo: joined late\n"
    )


def test_both_output_files_are_written(tmp_path: Path) -> None:
    result = run(tmp_path, speech(0.0, 11), {11: "Alpha"})

    assert result.transcript_path.exists()
    assert result.sidecar_path.exists()
    assert result.transcript_path.suffix == ".txt"
    assert result.sidecar_path.suffix == ".json"


def test_sidecar_holds_raw_timings_and_identifiers(tmp_path: Path) -> None:
    packets = speech(0.0, 11) + speech(5.0, 22)

    result = run(tmp_path, packets, {11: "Alpha", 22: "Bravo"})
    payload = json.loads(result.sidecar_path.read_text(encoding="utf-8"))

    assert payload["channel"] == "general"
    assert payload["backend"] == "mock"
    assert payload["model"] == "small"
    assert payload["speakers"] == {"11": "Alpha", "22": "Bravo"}
    assert [segment["user_id"] for segment in payload["segments"]] == [11, 22]
    assert payload["segments"][1]["start"] == pytest.approx(5.0)


def test_short_segments_never_reach_the_backend(tmp_path: Path) -> None:
    # A two frame burst is 40 ms, far below the 0.3 s threshold.
    packets = speech(0.0, 11, frames=2) + speech(5.0, 22, frames=40)
    backend = MockBackend()

    result = run(tmp_path, packets, {11: "Alpha", 22: "Bravo"}, backend=backend)

    assert len(backend.calls) == 1
    assert result.segment_count == 1


def test_language_is_forwarded_from_configuration(tmp_path: Path) -> None:
    backend = MockBackend()

    run(tmp_path, speech(0.0, 11), {11: "Alpha"}, backend=backend, language="sq")

    assert backend.calls[0][1] == "sq"


def test_progress_is_reported_for_every_segment(tmp_path: Path) -> None:
    seen: list[tuple[int, int]] = []
    packets = speech(0.0, 11) + speech(5.0, 22)

    run_pipeline(
        build_sink(packets),
        {11: "Alpha", 22: "Bravo"},
        channel_name="general",
        config=config_for(tmp_path),
        backend=MockBackend(),
        recorded_at=RECORDED_AT,
        progress=lambda done, total: seen.append((done, total)),
    )

    assert seen == [(1, 2), (2, 2)]


def test_audio_is_discarded_after_transcription(tmp_path: Path) -> None:
    sink = build_sink(speech(0.0, 11))

    run_pipeline(
        sink,
        {11: "Alpha"},
        channel_name="general",
        config=config_for(tmp_path, keep_audio=False),
        backend=MockBackend(),
        recorded_at=RECORDED_AT,
    )

    assert all(len(segment.pcm) == 0 for segment in sink.segments())


def test_audio_is_written_out_when_requested(tmp_path: Path) -> None:
    # Retaining the buffers achieved nothing: the session is dropped the moment
    # the command that owns it returns, so what was kept could not be reached.
    # Keeping it means writing it, one file per participant.
    sink = build_sink(speech(0.0, 11))

    result = run_pipeline(
        sink,
        {11: "Alpha"},
        channel_name="general",
        config=config_for(tmp_path, keep_audio=True),
        backend=MockBackend(),
        recorded_at=RECORDED_AT,
    )

    assert len(result.audio_paths) == 1
    written = result.audio_paths[0]
    assert written.is_file()
    # Named for the speaker so a directory of these reads, and for the
    # identifier so two people called the same thing stay in separate files.
    assert written.name.endswith("-Alpha-11.wav")
    assert written.stat().st_size > 0
    # The buffers are released either way, now that keeping means writing.
    assert not any(len(segment.pcm) > 0 for segment in sink.segments())


def test_long_non_ascii_names_still_write_every_file(tmp_path: Path) -> None:
    # The channel and the speaker together used to pass the 255 byte limit of
    # a file name, so the transcript, or the audio beside it, was lost.
    sink = build_sink(speech(0.0, 123456789012345678))

    result = run_pipeline(
        sink,
        {123456789012345678: "\u4f1a" * 32},
        channel_name="\u4f1a" * 80,
        config=config_for(tmp_path, keep_audio=True),
        backend=MockBackend(),
        recorded_at=RECORDED_AT,
    )

    assert result.transcript_path.is_file()
    assert result.sidecar_path.is_file()
    assert len(result.audio_paths) == 1
    assert result.audio_paths[0].is_file()
    for path in (result.transcript_path, result.sidecar_path, result.audio_paths[0]):
        assert len(path.name.encode("utf-8")) <= 255


def test_no_audio_is_written_by_default(tmp_path: Path) -> None:
    sink = build_sink(speech(0.0, 11))

    result = run_pipeline(
        sink,
        {11: "Alpha"},
        channel_name="general",
        config=config_for(tmp_path),
        backend=MockBackend(),
        recorded_at=RECORDED_AT,
    )

    assert result.audio_paths == []
    assert not list(tmp_path.glob("*.wav"))


def test_a_transcript_survives_audio_that_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The transcript is the deliverable and it is written first. A disk that
    # will not take the audio must not take the text with it.
    def refuse(*args: object, **kwargs: object) -> Path:
        raise OSError("no space left on device")

    monkeypatch.setattr(pipeline_module, "write_speaker_wav", refuse)
    sink = build_sink(speech(0.0, 11))

    result = run_pipeline(
        sink,
        {11: "Alpha"},
        channel_name="general",
        config=config_for(tmp_path, keep_audio=True),
        backend=MockBackend(texts=["still here"]),
        recorded_at=RECORDED_AT,
    )

    assert result.audio_paths == []
    assert result.transcript_path.read_text(encoding="utf-8").strip().endswith("still here")


def test_discarding_audio_keeps_the_written_transcript(tmp_path: Path) -> None:
    sink = build_sink(speech(0.0, 11))
    result = run_pipeline(
        sink,
        {11: "Alpha"},
        channel_name="general",
        config=config_for(tmp_path),
        backend=MockBackend(texts=["retained text"]),
        recorded_at=RECORDED_AT,
    )

    discard_audio(sink)

    assert "retained text" in result.transcript_path.read_text(encoding="utf-8")


def test_a_recording_with_no_packets_writes_an_empty_transcript(tmp_path: Path) -> None:
    result = run_pipeline(
        TimestampedSink(),
        {},
        channel_name="general",
        config=config_for(tmp_path),
        backend=MockBackend(),
        recorded_at=RECORDED_AT,
    )

    assert result.packet_count == 0
    assert result.segment_count == 0
    assert result.transcript_path.read_text(encoding="utf-8") == ""


def test_result_reports_counts_and_duration(tmp_path: Path) -> None:
    packets = speech(0.0, 11) + speech(5.0, 22)

    result = run(tmp_path, packets, {11: "Alpha", 22: "Bravo"})

    assert result.segment_count == 2
    assert result.speakers == 2
    assert result.packet_count == 80
    # 5.78 is when the last packet arrived. The 20 ms it carries runs to 5.80,
    # and a recording lasts until its audio ends rather than until delivery of
    # the audio stops.
    assert result.duration == pytest.approx(5.80, abs=0.01)


def test_hostile_channel_names_still_produce_a_written_file(tmp_path: Path) -> None:
    result = run_pipeline(
        build_sink(speech(0.0, 11)),
        {11: "Alpha"},
        channel_name='voice: general <main> | "x"?*',
        config=config_for(tmp_path),
        backend=MockBackend(),
        recorded_at=RECORDED_AT,
    )

    assert result.transcript_path.exists()
    assert ":" not in result.transcript_path.name


def test_output_directory_is_created_when_missing(tmp_path: Path) -> None:
    target = tmp_path / "does" / "not" / "exist"

    result = run(tmp_path=target, packets=speech(0.0, 11), names={11: "Alpha"})

    assert result.transcript_path.exists()


def test_unknown_speaker_is_labelled(tmp_path: Path) -> None:
    result = run(tmp_path, speech(0.0, 77), {}, backend=MockBackend(texts=["anonymous"]))

    assert "Unknown (77)" in result.transcript_path.read_text(encoding="utf-8")


def test_invented_text_leaves_the_transcript_but_stays_in_the_sidecar(tmp_path: Path) -> None:
    # What the model returns for the second segment is a decode loop rather than
    # anything that was said. The transcript should not carry it, and the
    # sidecar should say why it does not, so the decision can be checked.
    packets = speech(0.0, 11) + speech(5.0, 11)
    loop = " ".join(["Second"] * 250)
    backend = MockBackend(texts=["so about the asset pipeline", loop])

    result = run(tmp_path, packets, {11: "Alpha"}, backend=backend)

    assert result.transcript_path.read_text(encoding="utf-8") == (
        "[00:00:00] Alpha: so about the asset pipeline\n"
    )

    segments = json.loads(result.sidecar_path.read_text(encoding="utf-8"))["segments"]
    assert "suppressed" not in segments[0]
    assert segments[1]["text"] == loop
    assert segments[1]["suppressed"] == "repetition"


def test_an_audio_file_name_stays_inside_a_windows_path(tmp_path: Path) -> None:
    # Windows measures the whole path against 260 characters. The stem alone
    # runs to 104, so a speaker allowed the same length as a channel, plus an
    # identifier, plus somewhere to live, can pass it.
    sink = build_sink(speech(0.0, 11))

    result = run_pipeline(
        sink,
        {11: "V" * 300},
        channel_name="c" * 300,
        config=config_for(tmp_path, keep_audio=True),
        backend=MockBackend(),
        recorded_at=RECORDED_AT,
    )

    assert len(result.audio_paths) == 1
    assert len(result.audio_paths[0].name) <= 165, result.audio_paths[0].name
    assert result.audio_paths[0].is_file()


def test_audio_takes_the_name_the_transcript_took(tmp_path: Path) -> None:
    # A transcript whose name was already taken carries a counter. Audio built
    # from the channel and the timestamp again would miss it, land on the
    # previous recording's files, and pair with the wrong transcript.
    written: list[tuple[Path, list[Path]]] = []
    for _ in range(2):
        sink = build_sink(speech(0.0, 11))
        result = run_pipeline(
            sink,
            {11: "Alpha"},
            channel_name="general",
            config=config_for(tmp_path, keep_audio=True),
            backend=MockBackend(),
            recorded_at=RECORDED_AT,
        )
        written.append((result.transcript_path, result.audio_paths))

    (first_text, first_audio), (second_text, second_audio) = written

    assert first_text != second_text
    assert first_audio != second_audio
    assert len(list(tmp_path.glob("*.wav"))) == 2
    for transcript, audio in written:
        assert audio[0].name.startswith(transcript.stem)


# Everything above drives the sink by arrival alone, which is the path taken
# when a packet carries no media timestamp. A real call carries one on every
# packet, and each participant's counts from somewhere unrelated to everybody
# else's. That is the mechanism the headline claim rests on, and nothing ran
# the whole pipeline on it.

#: Ticks in one 20 ms frame, counted at the rate Discord decodes to.
FRAME_TICKS = 960


class Packet:
    def __init__(self, ticks: int) -> None:
        self.timestamp = ticks


class Data:
    def __init__(self, ticks: int) -> None:
        self.pcm = FRAME
        self.packet = Packet(ticks)


class Member:
    def __init__(self, user_id: int) -> None:
        self.id = user_id


def build_media_sink(packets: Sequence[tuple[float, int, int]]) -> TimestampedSink:
    """A sink driven by (arrival, media timestamp, user), as a call drives it."""
    sink = TimestampedSink(
        segment_gap=0.4,
        clock=ScriptedClock([arrival for arrival, _, _ in packets]),
    )
    for _, ticks, user in packets:
        sink.write(Data(ticks), Member(user))
    return sink


def media_speech(
    start: float, base: int, user: int, frames: int = 40
) -> list[tuple[float, int, int]]:
    """A burst from one user, on that user's own media clock."""
    return [(start + index * 0.02, base + index * FRAME_TICKS, user) for index in range(frames)]


def run_media(
    tmp_path: Path,
    packets: Sequence[tuple[float, int, int]],
    names: dict[int, str],
    *,
    backend: MockBackend | None = None,
) -> RecordingResult:
    return run_pipeline(
        build_media_sink(sorted(packets)),
        names,
        channel_name="general",
        config=config_for(tmp_path),
        backend=backend or MockBackend(),
        recorded_at=RECORDED_AT,
    )


def test_three_speakers_on_unrelated_clocks_order_correctly(tmp_path: Path) -> None:
    # Each base is arbitrary and unrelated, which is what Discord actually
    # sends. Read against one shared origin these would land hours apart.
    packets = (
        media_speech(0.0, 1_000_000, 11)
        + media_speech(5.0, 4_000_000_000, 22)
        + media_speech(10.0, 77, 33)
    )
    backend = MockBackend(texts=["the asset pipeline", "which part broke", "the exporter"])

    result = run_media(
        tmp_path, packets, {11: "Alpha", 22: "Bravo", 33: "Charlie"}, backend=backend
    )

    assert result.transcript_path.read_text(encoding="utf-8") == (
        "[00:00:00] Alpha: the asset pipeline\n"
        "[00:00:05] Bravo: which part broke\n"
        "[00:00:10] Charlie: the exporter\n"
    )


def test_speakers_talking_over_each_other_both_survive(tmp_path: Path) -> None:
    # Discord sends a stream per participant, so overlap is not a conflict to
    # resolve: both are recorded and both appear, ordered by where they began.
    packets = media_speech(0.0, 1_000_000, 11) + media_speech(0.4, 9_000_000, 22)
    backend = MockBackend(texts=["so about the exporter", "sorry, go on"])

    result = run_media(tmp_path, packets, {11: "Alpha", 22: "Bravo"}, backend=backend)

    assert [(line.user_id, round(line.start, 1)) for line in result.lines] == [(11, 0.0), (22, 0.4)]
    assert result.speakers == 2


def test_two_speakers_starting_together_order_by_identifier(tmp_path: Path) -> None:
    # merge orders by (start, user_id), and the identifier only decides when
    # two speakers began in the same instant. Nothing reached that until now.
    packets = media_speech(0.0, 1_000_000, 22) + media_speech(0.0, 5_000, 11)
    backend = MockBackend(texts=["first by identifier", "second by identifier"])

    result = run_media(tmp_path, packets, {11: "Alpha", 22: "Bravo"}, backend=backend)

    assert [line.user_id for line in result.lines] == [11, 22]


def test_a_speaker_whose_stream_restarts_stays_on_the_call_timeline(tmp_path: Path) -> None:
    # A reconnect gives every speaker a new base part way through the call.
    packets = (
        media_speech(0.0, 1_000_000, 11)
        + media_speech(5.0, 2_000_000, 22)
        + media_speech(90.0, 4_000_000_000, 11)
    )
    backend = MockBackend(texts=["before the drop", "also before", "after the drop"])

    result = run_media(tmp_path, packets, {11: "Alpha", 22: "Bravo"}, backend=backend)

    assert [round(line.start, 1) for line in result.lines] == [0.0, 5.0, 90.0]


#: What the mock backend returns for the round trip below.
texts = ["the asset pipeline", "which part broke", "the exporter"]

# Transcribing files, which needs no Discord token and no connection. The round
# trip is the check: what KEEP_AUDIO wrote should transcribe back to the
# transcript the same call produced.


def test_a_recorded_call_transcribes_back_from_its_own_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bot_module, "load_backend", lambda *a, **k: MockBackend(texts=list(texts)))
    packets = (
        media_speech(0.0, 1_000_000, 11)
        + media_speech(5.0, 4_000_000_000, 22)
        + media_speech(10.0, 77, 11)
    )
    names = {11: "Alpha", 22: "Bravo"}
    live = run_pipeline(
        build_media_sink(sorted(packets)),
        names,
        channel_name="general",
        config=config_for(tmp_path, keep_audio=True),
        backend=MockBackend(texts=list(texts)),
        recorded_at=RECORDED_AT,
    )

    written = sorted(tmp_path.glob("*.wav"))
    assert len(written) == 2

    recovered = bot_module.transcribe_files(written, config_for(tmp_path, whisper_backend="mock"))

    # The same speakers at the same offsets, read out of the audio alone.
    assert [(line.user_id, round(line.start, 1)) for line in recovered.lines] == [
        (line.user_id, round(line.start, 1)) for line in live.lines
    ]


def test_a_file_this_project_did_not_write_becomes_its_own_speaker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bot_module, "load_backend", lambda *a, **k: MockBackend())
    path = tmp_path / "interview.wav"
    segment = Segment(user_id=1, start=0.0, pcm=bytearray(b"\x00\x04" * 16000))
    segment.sample_rate = 16000
    write_speaker_wav(path, [segment])

    result = bot_module.transcribe_files([path], config_for(tmp_path))

    assert result.lines
    # Named after the file, since nothing else says who is speaking.
    assert result.lines[0].speaker == "interview"


def test_transcribing_a_file_that_is_not_there_says_so(tmp_path: Path) -> None:
    assert bot_module.transcribe([tmp_path / "absent.wav"], config_for(tmp_path)) == 2


def test_the_extra_formats_go_next_to_the_transcript(tmp_path: Path) -> None:
    backend = MockBackend(texts=["hello"])

    result = run(
        tmp_path, speech(0.0, 11), {11: "Alpha"}, backend=backend, output_formats=("srt", "md")
    )

    stem = result.transcript_path.with_suffix("")
    assert result.extra_paths == [stem.with_suffix(".srt"), stem.with_suffix(".md")]
    assert "Alpha: hello" in stem.with_suffix(".srt").read_text(encoding="utf-8")
    assert stem.with_suffix(".md").read_text(encoding="utf-8").startswith("# general, ")
    assert not stem.with_suffix(".vtt").exists()


def test_no_extra_format_by_default(tmp_path: Path) -> None:
    result = run(tmp_path, speech(0.0, 11), {11: "Alpha"})

    assert result.extra_paths == []
