"""The text that Stenos posts, and the file that it attaches."""

from __future__ import annotations

import logging
import zipfile
from pathlib import Path

from .pipeline import RecordingResult
from .transcript import split_hms

__all__ = [
    "NICKNAME_LIMIT",
    "RECORDING_MARK",
    "announcement",
    "deliverable",
    "describe_result",
    "format_duration",
    "recording_nickname",
]

log = logging.getLogger("stenos")


def format_duration(seconds: float) -> str:
    """Render a duration as hours, minutes, and seconds, dropping empty units."""
    hours, minutes, secs = split_hms(seconds)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def describe_result(result: RecordingResult, *, stopped: str = "Recording stopped") -> str:
    """Summarise a finished recording for the text channel.

    ``stopped`` opens the message, so a recording that ended itself can say why
    in the same sentence rather than in one placed awkwardly before it.
    """
    if result.packet_count == 0:
        return (
            f"{stopped}, but no audio was received. "
            "No transcript was produced. This is expected when the voice "
            "connection carried no decodable audio; see the known limitations "
            "section of the documentation."
        )
    if not result.lines:
        # Audio arrived and was transcribed, and none of it survived into the
        # transcript: every segment came back empty, or was held back as
        # something the model invented rather than heard. Reporting the segment
        # count and "from 0 speakers" described that as a success.
        return (
            f"{stopped} after {format_duration(result.duration)}. "
            f"{result.segment_count} segments were transcribed and none produced "
            f"a usable line, so the transcript is empty. Audio with nothing in it "
            f"is held back rather than written out, since the model returns a "
            f"confident sentence for it."
        )
    return (
        f"{stopped}. Transcribed {result.segment_count} segments "
        f"from {result.speakers} speakers over {format_duration(result.duration)}."
    )


#: Added to the nickname of the bot while it records.
RECORDING_MARK = " [recording]"


#: The longest nickname that Discord accepts.
NICKNAME_LIMIT = 32


def recording_nickname(name: str) -> str:
    """The nickname that shows a recording, short enough for Discord."""
    return name[: NICKNAME_LIMIT - len(RECORDING_MARK)] + RECORDING_MARK


def announcement(channel_name: str) -> str:
    """The message that tells a channel that a recording started."""
    return (
        f"Recording {channel_name}. Every participant is recorded separately "
        f"and transcribed locally when the recording stops. "
        f"Run /record optout to not be recorded."
    )


def deliverable(result: RecordingResult, limit: int) -> tuple[Path | None, str]:
    """The file to attach to the message, and a sentence about it if needed.

    Issue #7. The transcript goes as it is when it is smaller than the upload
    limit of the server. Plain text compresses well, so a larger transcript
    goes as a zip file. When the zip is also too large, nothing is attached,
    and the sentence says where the transcript is, so that a person who does
    not sit at the host can find it.
    """
    if result.packet_count == 0 or not result.lines:
        return None, ""
    transcript = result.transcript_path
    if transcript.stat().st_size < limit:
        return transcript, ""

    archive = transcript.with_suffix(".zip")
    try:
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.write(transcript, arcname=transcript.name)
    except OSError:
        log.warning("Could not write %s.", archive, exc_info=True)
    else:
        if archive.stat().st_size < limit:
            return archive, "The transcript is too large to attach, so it is in a zip file."
        archive.unlink(missing_ok=True)
    return None, (
        f"The transcript is too large to attach, also as a zip file. "
        f"It is at {transcript} on the host."
    )
