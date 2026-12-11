"""What the interface shows, worked out without drawing any of it.

The screens in [interface.md](../../docs/interface.md) need three things: a
recording in progress, the transcripts already written, and the recordings a
crash left unfinished. Deriving those is where the decisions are, and drawing
them is not, so the deriving lives here where it can be tested without a
display and the widgets stay a rendering of values.

Nothing here imports a toolkit, and nothing here talks to Discord. A live
recording is read from the session objects the bot already holds, and the
library is read from ``OUTPUT_DIR``, which is the same thing a person sees
looking in that folder.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .bot import RecordingSession, StenosBot
from .config import Config, load_config
from .messages import format_duration
from .spill import SPILL_SUFFIX, partial_recordings, read_spill

__all__ = [
    "SETTING_FIELDS",
    "ChannelChoice",
    "Library",
    "LiveRecording",
    "PastTranscript",
    "Unfinished",
    "check_settings",
    "find_channel",
    "library",
    "live_recordings",
    "open_command",
    "setting_values",
    "voice_channels",
]


@dataclass(frozen=True, slots=True)
class LiveRecording:
    """A recording in progress, as the live screen shows it."""

    guild_id: int
    channel: str
    elapsed: float
    speakers: int
    held_bytes: int
    total_bytes: int
    spilling: bool
    connected: bool
    unattributed: int

    @property
    def held(self) -> str:
        """What is in memory, in the unit the ceilings are set in."""
        return f"{self.held_bytes / 1_000_000:.1f} MB"

    @property
    def running_for(self) -> str:
        return format_duration(self.elapsed)

    @property
    def summary(self) -> str:
        """One line, for a window that has room for one line."""
        state = "recording" if self.connected else "connection down"
        return f"{self.channel}: {state}, {self.running_for}, {self.speakers} speakers"


def live_recordings(bot: StenosBot) -> list[LiveRecording]:
    """Every recording the bot currently holds.

    Read from the sessions directly rather than from a summary written for the
    screen, so the interface cannot show a recording the bot does not have or
    miss one it does.
    """
    return [_live(bot, session) for session in list(bot.sessions.values())]


def _live(bot: StenosBot, session: RecordingSession) -> LiveRecording:
    sink = session.sink
    return LiveRecording(
        guild_id=session.guild_id,
        channel=session.channel_name,
        elapsed=session.elapsed(),
        speakers=len(sink.user_ids),
        held_bytes=sink.buffered_bytes,
        total_bytes=sink.total_bytes,
        spilling=sink.spilling,
        # Asked of the bot rather than of the client, so the interface reads
        # the same answer the watchdog acts on.
        connected=not bot.connection_lost(session),
        unattributed=sink.unattributed_packets,
    )


@dataclass(frozen=True, slots=True)
class PastTranscript:
    """A finished recording, read back from what it wrote."""

    transcript: Path
    sidecar: Path | None
    channel: str
    recorded_at: datetime | None
    duration: float
    speakers: tuple[str, ...]
    segments: int

    @property
    def title(self) -> str:
        when = self.recorded_at.strftime("%Y-%m-%d %H:%M") if self.recorded_at else "unknown time"
        return f"{self.channel}, {when}"

    @property
    def summary(self) -> str:
        who = ", ".join(self.speakers) if self.speakers else "nobody named"
        return f"{format_duration(self.duration)}, {who}"


@dataclass(frozen=True, slots=True)
class Unfinished:
    """A recording a crash left behind, waiting for ``--recover``."""

    directory: Path
    channel: str
    started_at: datetime | None
    segments: int

    @property
    def summary(self) -> str:
        when = self.started_at.strftime("%Y-%m-%d %H:%M") if self.started_at else "unknown time"
        return f"{self.channel}, {when}: {self.segments} segments, never transcribed"


@dataclass(frozen=True, slots=True)
class Library:
    """Everything in the output directory worth showing."""

    transcripts: list[PastTranscript] = field(default_factory=list)
    unfinished: list[Unfinished] = field(default_factory=list)


def library(output_dir: Path) -> Library:
    """Read the output directory as the interface presents it.

    Newest first, because that is the one somebody has just made. A transcript
    with no sidecar is still listed: the sidecar carries the speakers and the
    timings, and losing it costs those rather than the transcript.
    """
    if not output_dir.is_dir():
        return Library()

    transcripts = [_past(path) for path in sorted(output_dir.glob("*.txt"))]
    transcripts.sort(key=_sort_key, reverse=True)
    return Library(transcripts=transcripts, unfinished=_unfinished(output_dir))


def _sort_key(item: PastTranscript) -> tuple[datetime, str]:
    # A missing timestamp sorts oldest rather than crashing the comparison.
    return (item.recorded_at or datetime.min.replace(tzinfo=UTC), item.transcript.name)


def _past(transcript: Path) -> PastTranscript:
    sidecar = transcript.with_suffix(".json")
    payload = _sidecar(sidecar)
    if payload is None:
        return PastTranscript(
            transcript=transcript,
            sidecar=None,
            channel=transcript.stem,
            recorded_at=None,
            duration=0.0,
            speakers=(),
            segments=0,
        )
    speakers = payload.get("speakers") or {}
    return PastTranscript(
        transcript=transcript,
        sidecar=sidecar,
        channel=str(payload.get("channel", transcript.stem)),
        recorded_at=_when(payload.get("recorded_at")),
        duration=float(payload.get("duration", 0.0)),
        speakers=tuple(str(name) for name in speakers.values()),
        segments=len(payload.get("segments") or []),
    )


def _sidecar(path: Path) -> dict[str, Any] | None:
    """The sidecar beside a transcript, or None if it cannot be read.

    A sidecar that will not parse is treated as one that is not there. It
    carries the speakers and the timings, so the cost is a row with less on it
    rather than a library that refuses to open.
    """
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _unfinished(output_dir: Path) -> list[Unfinished]:
    found = []
    for directory in partial_recordings(output_dir):
        spilled = read_spill(directory)
        if spilled is None:
            found.append(
                Unfinished(
                    directory=directory,
                    channel=directory.name.removesuffix(SPILL_SUFFIX),
                    started_at=None,
                    segments=0,
                )
            )
            continue
        found.append(
            Unfinished(
                directory=directory,
                channel=spilled.channel,
                started_at=spilled.started_at,
                segments=len(spilled.segments),
            )
        )
    return found


@dataclass(frozen=True, slots=True)
class ChannelChoice:
    """A voice channel that the window offers to record."""

    guild_id: int
    guild: str
    channel_id: int
    channel: str
    members: int
    recording: bool

    @property
    def label(self) -> str:
        """One line for a list: the server, the channel, and the people in it."""
        people = "1 person" if self.members == 1 else f"{self.members} people"
        state = ", recording" if self.recording else ""
        return f"{self.guild} / {self.channel} ({people}{state})"


def voice_channels(bot: Any) -> list[ChannelChoice]:
    """Each voice channel that the bot can see, sorted by server and position.

    A channel with people in it comes first in each server, because that is
    the channel that a person wants to record.
    """
    choices: list[ChannelChoice] = []
    for guild in sorted(getattr(bot, "guilds", []) or [], key=lambda item: str(item.name)):
        channels = list(getattr(guild, "voice_channels", []) or [])
        channels.sort(
            key=lambda item: (not getattr(item, "members", []), getattr(item, "position", 0))
        )
        recording = int(guild.id) in getattr(bot, "sessions", {})
        choices.extend(
            ChannelChoice(
                guild_id=int(guild.id),
                guild=str(guild.name),
                channel_id=int(channel.id),
                channel=str(channel.name),
                members=len(getattr(channel, "members", []) or []),
                recording=recording,
            )
            for channel in channels
        )
    return choices


def find_channel(bot: Any, choice: ChannelChoice) -> Any:
    """The voice channel object for a choice, or None if it is gone."""
    for guild in getattr(bot, "guilds", []) or []:
        if int(guild.id) != choice.guild_id:
            continue
        for channel in getattr(guild, "voice_channels", []) or []:
            if int(channel.id) == choice.channel_id:
                return channel
    return None


#: The settings that the window can edit, in the order of configuration.md.
SETTING_FIELDS: tuple[tuple[str, str], ...] = (
    ("DISCORD_TOKEN", "Discord token"),
    ("GUILD_ID", "Server ID"),
    ("WHISPER_BACKEND", "Backend"),
    ("WHISPER_MODEL", "Model"),
    ("LANGUAGE", "Language"),
    ("SEGMENT_GAP", "Segment gap (s)"),
    ("MIN_SEGMENT", "Minimum segment (s)"),
    ("MAX_SEGMENT", "Maximum segment (s)"),
    ("MAX_BUFFER_MB", "Memory limit (MB)"),
    ("MAX_DISK_MB", "Disk limit (MB)"),
    ("DISCONNECT_GRACE", "Disconnect grace (s)"),
    ("MAX_OUTAGE", "Maximum outage (s)"),
    ("EMPTY_TIMEOUT", "Empty channel timeout (s)"),
    ("OUTPUT_DIR", "Output directory"),
    ("KEEP_AUDIO", "Keep audio"),
    ("OUTPUT_FORMATS", "Extra formats (srt, vtt, md)"),
)


def setting_values(config: Config) -> dict[str, str]:
    """The settings as the text that the window shows in each field."""
    return {
        "DISCORD_TOKEN": config.discord_token,
        "GUILD_ID": "" if config.guild_id is None else str(config.guild_id),
        "WHISPER_BACKEND": config.whisper_backend,
        "WHISPER_MODEL": config.whisper_model,
        "LANGUAGE": config.language or "auto",
        "SEGMENT_GAP": f"{config.segment_gap:g}",
        "MIN_SEGMENT": f"{config.min_segment:g}",
        "MAX_SEGMENT": f"{config.max_segment:g}",
        "MAX_BUFFER_MB": f"{config.max_buffer_mb:g}",
        "MAX_DISK_MB": f"{config.max_disk_mb:g}",
        "DISCONNECT_GRACE": f"{config.disconnect_grace:g}",
        "MAX_OUTAGE": f"{config.max_outage:g}",
        "EMPTY_TIMEOUT": f"{config.empty_timeout:g}",
        "OUTPUT_DIR": str(config.output_dir),
        "KEEP_AUDIO": "true" if config.keep_audio else "false",
        "OUTPUT_FORMATS": ",".join(config.output_formats),
    }


def check_settings(values: dict[str, str]) -> Config:
    """Check the settings from the form with the same rules as at start.

    Raises ``ConfigError`` with the name of the setting that is wrong, so the
    window can refuse the value before it writes anything.
    The token can be empty here: a person can transcribe files without it.
    """
    return load_config(values, use_dotenv=False, require_token=False)


def open_command(path: Path, system: str) -> list[str] | None:
    """The command that opens a file in its usual application.

    Returns None on Windows, where ``os.startfile`` does this and there is no
    command to run.
    """
    if system == "Windows":
        return None
    if system == "Darwin":
        return ["open", str(path)]
    return ["xdg-open", str(path)]
