"""The offline pipeline that turns a recording into files.

It takes a sink, the names, and the settings, and returns values. It knows
nothing about Discord, so the tests run all of it offline, and the bot runs it
on a worker thread so that the gateway heartbeat continues.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .audio import Segment, prepare_segments, write_speaker_wav
from .config import Config
from .sink import TimestampedSink
from .transcribe import ProgressCallback, TranscriptionBackend, transcribe_segments
from .transcript import (
    TranscriptLine,
    build_sidecar,
    merge,
    render_markdown,
    render_srt,
    render_vtt,
    resolve_speaker,
    sanitize_filename,
    transcript_paths,
    write_sidecar,
    write_transcript,
)

__all__ = [
    "RecordingResult",
    "discard_audio",
    "run_pipeline",
    "save_audio",
    "sink_of",
    "write_extra_formats",
]

log = logging.getLogger("stenos")


@dataclass(frozen=True, slots=True)
class RecordingResult:
    """Everything produced by one recording, for reporting back to the caller."""

    transcript_path: Path
    sidecar_path: Path
    lines: list[TranscriptLine]
    segment_count: int
    duration: float
    packet_count: int
    speakers: int
    #: Written only when KEEP_AUDIO is set, one file per participant.
    audio_paths: list[Path] = field(default_factory=list)
    #: The SRT, WebVTT, and Markdown files that OUTPUT_FORMATS asked for.
    extra_paths: list[Path] = field(default_factory=list)


def discard_audio(sink: TimestampedSink) -> None:
    """Release the audio held by a sink, wherever it is being held.

    A recording that stayed inside its memory ceiling is emptied. One that
    outgrew it also has a directory of samples to take away, which is only safe
    here: this runs after the transcript and the sidecar are on disk, so what
    is being removed has already been read and written out.

    A recording that ends any other way leaves the directory behind on purpose.
    That is the whole point of it, and ``--recover`` is what reads it.
    """
    for segment in sink.segments():
        segment.clear()
    storage = sink.storage
    if storage is not None:
        try:
            storage.discard()
        except OSError:
            # The transcript is already written, so this costs disk rather than
            # the recording, and the directory can be removed by hand.
            log.warning("Could not remove %s.", storage.directory, exc_info=True)


#: Longest a speaker's name may run inside an audio file name.
_SPEAKER_IN_FILENAME = 32

#: The same limit in bytes of UTF-8. The stem holds up to 120 bytes of channel
#: name, so 80 bytes here keep the longest audio name inside 255 bytes, with
#: the counter and a user identifier of 20 digits.
_SPEAKER_BYTES_IN_FILENAME = 80


def save_audio(
    sink: TimestampedSink,
    names: Mapping[int, str],
    *,
    transcript_path: Path,
) -> list[Path]:
    """Write each participant's audio beside the transcript, one file each.

    Named after the speaker as well as their identifier: the name is what makes
    a directory of these readable, and the identifier is what keeps two people
    called the same thing in separate files.

    The stem comes from the transcript rather than being worked out again,
    because a transcript whose name was already taken carries a counter. Built
    separately, the audio would miss that counter, land on the previous
    recording's files, and pair with the wrong transcript.
    """
    stem = transcript_path.stem
    by_speaker: dict[int, list[Segment]] = {}
    for segment in sink.segments():
        by_speaker.setdefault(segment.user_id, []).append(segment)

    written: list[Path] = []
    for user_id, segments in sorted(by_speaker.items()):
        # Shortened well below what a channel name is allowed. The stem is
        # already up to 104 characters, and Windows measures the whole path
        # against 260, so a full length name here plus an identifier plus a
        # directory to live in can pass it.
        speaker = sanitize_filename(
            resolve_speaker(user_id, names),
            fallback="speaker",
            max_length=_SPEAKER_IN_FILENAME,
            max_bytes=_SPEAKER_BYTES_IN_FILENAME,
        )
        try:
            written.append(
                write_speaker_wav(
                    transcript_path.with_name(f"{stem}-{speaker}-{user_id}.wav"), segments
                )
            )
        except Exception:
            # The transcript is the deliverable and it is already written. A
            # disk that will not take the audio must not lose the text.
            log.exception("Could not write the audio for %s", user_id)
    return written


def run_pipeline(
    sink: TimestampedSink,
    names: Mapping[int, str],
    *,
    channel_name: str,
    config: Config,
    backend: TranscriptionBackend,
    recorded_at: datetime | None = None,
    progress: ProgressCallback | None = None,
) -> RecordingResult:
    """Convert, transcribe, merge, and write out one recording.

    Separated from the Discord command handlers so the whole path can be
    exercised offline, and so it can be run on a worker thread without
    blocking the gateway heartbeat.
    """
    recorded_at = recorded_at or datetime.now(UTC)
    duration = sink.duration
    packet_count = sink.packet_count

    segments = prepare_segments(sink.segments(), min_segment=config.min_segment)
    results = transcribe_segments(
        segments,
        backend,
        language=config.language,
        progress=progress,
    )
    lines = merge(results, names)

    transcript_path, sidecar_path = transcript_paths(config.output_dir, channel_name, recorded_at)
    write_transcript(transcript_path, lines)
    write_sidecar(
        sidecar_path,
        build_sidecar(
            results,
            names,
            channel=channel_name,
            recorded_at=recorded_at,
            duration=duration,
            backend=backend.name,
            model=config.whisper_model,
        ),
    )

    extra_paths = write_extra_formats(
        transcript_path, lines, config.output_formats, channel=channel_name, recorded_at=recorded_at
    )

    audio_paths: list[Path] = []
    if config.keep_audio:
        audio_paths = save_audio(sink, names, transcript_path=transcript_path)

    # Always, now that keeping it means writing it out. Holding the buffers
    # instead did nothing: the session is dropped the moment the command that
    # owns it returns, so what was kept was freed a few lines later and could
    # not be reached in between.
    discard_audio(sink)

    return RecordingResult(
        transcript_path=transcript_path,
        sidecar_path=sidecar_path,
        lines=lines,
        segment_count=len(segments),
        duration=duration,
        packet_count=packet_count,
        speakers=len({line.user_id for line in lines}),
        audio_paths=audio_paths,
        extra_paths=extra_paths,
    )


def write_extra_formats(
    transcript_path: Path,
    lines: list[TranscriptLine],
    formats: Sequence[str],
    *,
    channel: str,
    recorded_at: datetime,
) -> list[Path]:
    """Write each extra format next to the transcript, with the same stem.

    The .txt transcript is the deliverable and it is already written. A disk
    that refuses an extra file must not lose the transcript.
    """
    renderers = {
        "srt": lambda: render_srt(lines),
        "vtt": lambda: render_vtt(lines),
        "md": lambda: render_markdown(
            lines, title=f"{channel}, {recorded_at.strftime('%Y-%m-%d %H:%M')} UTC"
        ),
    }
    written: list[Path] = []
    for name in formats:
        path = transcript_path.with_suffix(f".{name}")
        try:
            path.write_text(renderers[name](), encoding="utf-8", newline="\n")
        except OSError:
            log.exception("Could not write %s", path)
            continue
        written.append(path)
    return written


def sink_of(segments: Iterable[Segment]) -> TimestampedSink:
    """A sink holding segments that were placed on a timeline somewhere else.

    Appended rather than written through, because ``write`` places a packet on
    a clock and these already carry the offsets they were given, whether by the
    call that spilled them or by the file they were split out of.
    """
    sink = TimestampedSink()
    sink._segments.extend(segments)
    return sink
