"""Merging transcribed segments into a single speaker-attributed transcript.

Output paths and file encodings are chosen so a transcript written on Windows is
byte identical to one written on macOS or Linux.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .transcribe import TranscribedSegment

__all__ = [
    "TranscriptLine",
    "build_sidecar",
    "display_name",
    "format_timestamp",
    "merge",
    "render",
    "render_markdown",
    "render_srt",
    "render_vtt",
    "resolve_speaker",
    "sanitize_filename",
    "speaker_from_filename",
    "split_hms",
    "transcript_paths",
    "transcript_stem",
    "write_sidecar",
    "write_transcript",
]

#: Characters Windows rejects in a file name. Applied on every platform so a
#: transcript recorded on Linux can be copied to Windows unchanged.
_ILLEGAL_CHARACTERS = '<>:"/\\|?*'

#: Device names Windows reserves regardless of extension.
_RESERVED_STEMS = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)

#: ISO 8601 basic format. The extended format separates time components with
#: colons, which are not legal in Windows file names.
_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"

_SEPARATOR_RUN = re.compile(r"-{2,}")
_WHITESPACE_RUN = re.compile(r"\s+")


def split_hms(seconds: float) -> tuple[int, int, int]:
    """Whole hours, minutes, and seconds of an offset, never negative.

    Hours are not wrapped at 24, so a long recording keeps increasing rather
    than starting again. Shared with the duration the bot reports, which
    decomposed the same value the same way and rendered it differently.
    """
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return hours, minutes, secs


def format_timestamp(seconds: float) -> str:
    """Render an offset in seconds as a bracketed clock time."""
    hours, minutes, secs = split_hms(seconds)
    return f"[{hours:02d}:{minutes:02d}:{secs:02d}]"


def _cut_to_bytes(text: str, max_bytes: int) -> str:
    """Cut ``text`` so that its UTF-8 form is at most ``max_bytes`` long.

    Whole characters only: a cut in the middle of a character gives bytes
    that no file system can read back as the name that was asked for.
    """
    kept: list[str] = []
    used = 0
    for character in text:
        size = len(character.encode("utf-8"))
        if used + size > max_bytes:
            break
        kept.append(character)
        used += size
    return "".join(kept)


def sanitize_filename(
    name: str, *, fallback: str = "channel", max_length: int = 80, max_bytes: int = 120
) -> str:
    """Reduce an arbitrary channel name to a portable file name component.

    Non-ASCII characters are preserved, since every supported platform accepts
    them in UTF-8 file names. Characters that are illegal on Windows, control
    characters, trailing dots and spaces, and reserved device names are not.

    The name is cut at ``max_length`` characters and at ``max_bytes`` bytes of
    UTF-8, whichever comes first. A file system limits a name to 255 bytes,
    and a character outside ASCII uses more than one byte, so the character
    limit alone let a long name in such a script pass here and fail when the
    file was written. The byte cut never splits a character.
    """
    cleaned = "".join(
        "-" if character in _ILLEGAL_CHARACTERS or ord(character) < 32 else character
        for character in name
    )
    cleaned = _WHITESPACE_RUN.sub("-", cleaned)
    cleaned = _SEPARATOR_RUN.sub("-", cleaned).strip("-. ")
    # Truncation can leave a trailing separator, so the strip runs again. The
    # collapse does not: a prefix of a string with no run of separators in it
    # has none either, which 200,000 generated names agree on.
    cleaned = cleaned[:max_length].strip("-. ")
    cleaned = _cut_to_bytes(cleaned, max_bytes).strip("-. ")

    if not cleaned:
        return fallback
    if cleaned.split(".")[0].upper() in _RESERVED_STEMS:
        # Prefixed rather than suffixed: Windows resolves a reserved device
        # name from the component before the first dot, so appending to
        # "NUL.txt" would leave it reserved.
        return f"{fallback}-{cleaned}"
    return cleaned


#: An audio file written beside a transcript: a stem, a speaker, an identifier.
_AUDIO_NAME = re.compile(r"^(?P<stem>.+)-(?P<speaker>[^-]*)-(?P<user_id>\d+)$")


def speaker_from_filename(name: str) -> tuple[int, str] | None:
    """Who an audio file written beside a transcript belongs to.

    ``save_audio`` writes ``<stem>-<speaker>-<user id>.wav``, and this reads it
    back. The identifier is authoritative and the name is a convenience, which
    matters because the format is not unambiguous: a stem carries dashes of its
    own, and ``sanitize_filename`` can leave one in a display name, so a
    speaker called "Alpha Bravo" survives and one called "Alpha-Bravo" parses
    as "Bravo". The identifier is unaffected either way, and it is what the
    sidecar and the merge order key on.

    Returns None for a name that does not carry an identifier at all, which is
    any file this project did not write.
    """
    found = _AUDIO_NAME.match(name)
    if found is None:
        return None
    return int(found.group("user_id")), found.group("speaker")


def transcript_stem(channel_name: str, recorded_at: datetime) -> str:
    """Build the shared file name stem for a recording."""
    stamp = recorded_at.strftime(_TIMESTAMP_FORMAT)
    return f"stenos-{sanitize_filename(channel_name)}-{stamp}"


def transcript_paths(
    output_dir: Path,
    channel_name: str,
    recorded_at: datetime,
    *,
    limit: int = 100,
) -> tuple[Path, Path]:
    """Return the transcript and sidecar paths for a recording.

    A stem carries the channel name and the second the recording started, which
    two recordings can share: one bot in two servers that both have a channel
    called ``general``, both started in the same second, is the ordinary case.
    Writing a transcript truncates, so the second recording used to destroy the
    first without saying anything.

    A stem already on disk therefore gains a counter. Both files take it, so
    the pair stays together. The check is not atomic, and two recordings
    finishing in the same instant can still choose the same name, which is a
    far smaller window than sharing a second.
    """
    stem = transcript_stem(channel_name, recorded_at)
    for suffix in ("", *(f"-{index}" for index in range(2, limit + 1))):
        transcript = output_dir / f"{stem}{suffix}.txt"
        sidecar = output_dir / f"{stem}{suffix}.json"
        if not transcript.exists() and not sidecar.exists():
            return transcript, sidecar

    # Refusing here would lose the recording that is already transcribed, and
    # a hundred recordings of one channel in one second is not a real call.
    return output_dir / f"{stem}.txt", output_dir / f"{stem}.json"


@dataclass(frozen=True, slots=True)
class TranscriptLine:
    """One attributed utterance, positioned by its offset into the recording."""

    start: float
    user_id: int
    speaker: str
    text: str
    #: Seconds of audio that the line came from. Subtitles need an end time.
    duration: float = 0.0


#: Collapsed out of a rendered name. A transcript line is
#: "[HH:MM:SS] Speaker: text", so a name carrying the separator leaves no way
#: to tell where the speaker ends, and Discord allows one in a display name.
_SEPARATOR_IN_NAME = re.compile(r"\s*:\s*")


def display_name(speaker: str) -> str:
    """A speaker name that cannot be mistaken for the end of the speaker.

    Only the separator is touched. Everything else survives, including
    punctuation and non-ASCII, because a transcript should read as the names
    the participants chose.
    """
    cleaned = _SEPARATOR_IN_NAME.sub(" ", speaker).strip()
    # A name made only of separators leaves nothing. Falling back to what was
    # given would put the separator straight back, which is the one thing this
    # exists to prevent.
    return cleaned or "Unknown"


def resolve_speaker(user_id: int, names: Mapping[int, str]) -> str:
    """Name a participant from the cache captured while recording.

    Names are cached on join because a participant may disconnect before the
    call ends, at which point the guild no longer resolves them.
    """
    return names.get(user_id, f"Unknown ({user_id})")


def merge(
    results: Iterable[TranscribedSegment],
    names: Mapping[int, str],
) -> list[TranscriptLine]:
    """Flatten every speaker's segments into one ordered transcript.

    Segments that produced no text are dropped here rather than during
    transcription, so the sidecar still records them. So is text the model
    invented, for the same reason: the transcript should read as what was said,
    and the sidecar keeps what was discarded and why.
    """
    lines = [
        TranscriptLine(
            start=result.start,
            user_id=result.user_id,
            speaker=resolve_speaker(result.user_id, names),
            text=result.text.strip(),
            duration=result.duration,
        )
        for result in results
        if result.text.strip() and not result.suppressed
    ]
    return sorted(lines, key=lambda line: (line.start, line.user_id))


def render(lines: Iterable[TranscriptLine]) -> str:
    """Format merged lines as the transcript body."""
    return "".join(
        f"{format_timestamp(line.start)} {display_name(line.speaker)}: {line.text}\n"
        for line in lines
    )


#: The shortest time that a subtitle stays on the screen, in seconds.
_MIN_CUE = 1.0


def _cue_time(seconds: float, separator: str) -> str:
    """A subtitle time, such as 00:01:02,500 for SRT or 00:01:02.500 for WebVTT."""
    milliseconds = max(0, round(seconds * 1000))
    hours, rest = divmod(milliseconds, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def _cue_end(line: TranscriptLine) -> float:
    return line.start + max(line.duration, _MIN_CUE)


def render_srt(lines: Iterable[TranscriptLine]) -> str:
    """The transcript as SubRip subtitles, one cue for each line."""
    cues = []
    for index, line in enumerate(lines, start=1):
        start = _cue_time(line.start, ",")
        end = _cue_time(_cue_end(line), ",")
        cues.append(f"{index}\n{start} --> {end}\n{display_name(line.speaker)}: {line.text}\n")
    return "\n".join(cues)


def render_vtt(lines: Iterable[TranscriptLine]) -> str:
    """The transcript as WebVTT subtitles, with a voice tag for each speaker."""
    cues = ["WEBVTT\n"]
    for line in lines:
        start = _cue_time(line.start, ".")
        end = _cue_time(_cue_end(line), ".")
        # A voice tag ends at ">", so the name must not hold one.
        speaker = display_name(line.speaker).replace(">", "")
        text = line.text.replace("-->", "->")
        cues.append(f"{start} --> {end}\n<v {speaker}>{text}\n")
    return "\n".join(cues)


def render_markdown(lines: Iterable[TranscriptLine], *, title: str) -> str:
    """The transcript as Markdown, with a title and one item for each line."""
    body = "".join(
        f"- **{format_timestamp(line.start)[1:-1]} {display_name(line.speaker)}:** {line.text}\n"
        for line in lines
    )
    return f"# {title}\n\n{body}"


def write_transcript(path: Path, lines: Iterable[TranscriptLine]) -> Path:
    """Write the transcript as UTF-8 with line feed endings on every platform.

    Windows defaults to the system code page and to carriage return line feed
    endings, either of which would make output differ between hosts.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(lines), encoding="utf-8", newline="\n")
    return path


def build_sidecar(
    results: Iterable[TranscribedSegment],
    names: Mapping[int, str],
    *,
    channel: str,
    recorded_at: datetime,
    duration: float,
    backend: str,
    model: str,
) -> dict[str, Any]:
    """Assemble the machine readable record of a recording.

    Every segment is included, including those that produced no text, so
    downstream tooling sees the full timing structure of the call.
    """
    ordered = sorted(results, key=lambda result: (result.start, result.user_id))
    return {
        "version": 1,
        "channel": channel,
        "recorded_at": recorded_at.isoformat(),
        "duration": round(duration, 3),
        "backend": backend,
        "model": model,
        "speakers": {str(user_id): name for user_id, name in sorted(names.items())},
        "segments": [_sidecar_segment(result, names) for result in ordered],
    }


def _sidecar_segment(result: TranscribedSegment, names: Mapping[int, str]) -> dict[str, Any]:
    """One segment as the sidecar records it.

    The suppression reason appears only on the segments that carry one, so a
    reader written against an earlier sidecar sees no change.
    """
    segment: dict[str, Any] = {
        "user_id": result.user_id,
        "speaker": resolve_speaker(result.user_id, names),
        "start": round(result.start, 3),
        "duration": round(result.duration, 3),
        "text": result.text,
    }
    if result.suppressed:
        segment["suppressed"] = result.suppressed
    # Only where the backend reported them, so a reader can tell a model that
    # was unsure from one that was never asked.
    if result.no_speech is not None:
        segment["no_speech"] = round(result.no_speech, 4)
    if result.logprob is not None:
        segment["logprob"] = round(result.logprob, 4)
    return segment


def write_sidecar(path: Path, payload: Mapping[str, Any]) -> Path:
    """Write the sidecar as UTF-8 JSON, preserving non-ASCII text verbatim."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False)
    path.write_text(f"{body}\n", encoding="utf-8", newline="\n")
    return path
