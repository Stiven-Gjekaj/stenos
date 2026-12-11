"""Discord bot commands and the offline pipeline that turns a recording into files."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import platform
import signal
import time
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import discord
from discord.ext import tasks

from . import __version__
from .audio import (
    TARGET_SAMPLE_RATE,
    Segment,
    prepare_segments,
    read_speaker_wav,
    segments_from_audio,
    write_speaker_wav,
)
from .config import Config, ConfigError, certificate_bundle, load_config
from .consent import OPT_OUT_FILE, OptOuts
from .integrity import check_recording
from .logs import configure_logging
from .sink import OPUS_PATH_VARIABLE, TimestampedSink, bundle_directory, ensure_opus
from .spill import (
    SPILL_SUFFIX,
    SpilledRecording,
    SpillWriter,
    partial_recordings,
    read_spill,
)
from .transcribe import (
    BackendUnavailableError,
    ProgressCallback,
    TranscriptionBackend,
    backend_status,
    load_backend,
    transcribe_segments,
)
from .transcript import (
    TranscriptLine,
    build_sidecar,
    merge,
    render_markdown,
    render_srt,
    render_vtt,
    resolve_speaker,
    sanitize_filename,
    speaker_from_filename,
    split_hms,
    transcript_paths,
    transcript_stem,
    write_sidecar,
    write_transcript,
)
from .upstream import (
    apply_receive_repair,
    quieten_rtcp_reports,
    quieten_stale_receive_warning,
    receive_repair_state,
    recover_decoded_audio,
    recover_flushed_packets,
    take_recovered_frames,
    take_skipped_frames,
    tolerate_double_stop,
    tolerate_undecodable_frames,
)
from .voice import PYCORD_RECEIVE_ISSUE, dave_state, dave_support, receive_support

__all__ = [
    "BUFFER_CHECK_SECONDS",
    "PROGRESS_INTERVAL",
    "RecordingError",
    "RecordingResult",
    "RecordingSession",
    "StenosBot",
    "announcement",
    "build_bot",
    "combine_progress",
    "deliverable",
    "describe_environment",
    "describe_result",
    "discard_audio",
    "discord_progress",
    "finish_recording",
    "format_duration",
    "log_progress",
    "main",
    "name_the_unnamed",
    "output_state",
    "prepare_voice",
    "recording_nickname",
    "recover",
    "register_commands",
    "run_pipeline",
    "save_audio",
    "transcribe_files",
    "write_extra_formats",
]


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
            resolve_speaker(user_id, names), fallback="speaker", max_length=_SPEAKER_IN_FILENAME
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


@dataclass
class RecordingSession:
    """State held for one guild while a recording is in progress."""

    guild_id: int
    channel_id: int
    channel_name: str
    text_channel: Any
    voice_client: Any
    sink: TimestampedSink
    #: Read for the upload limit when attaching a transcript. Held on the
    #: session rather than taken from the command, so a recording that stops
    #: itself reads the same thing a stopped one does.
    guild: Any = None
    names: dict[int, str] = field(default_factory=dict)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_monotonic: float = field(default_factory=time.perf_counter)
    #: When the voice connection was first seen down, or None while it is up.
    #: A reconnect reads as disconnected until it succeeds, so what decides a
    #: recording is how long this has been set rather than that it is.
    disconnected_since: float | None = None
    #: When the connection first went down, whether or not py-cord is still
    #: recovering. Kept apart from the field above, which only runs while
    #: nothing is being attempted, so the two ceilings measure different things
    #: and the message can say which one ended the recording.
    outage_since: float | None = None
    #: When the channel was first seen with nobody in it but bots, or None.
    empty_since: float | None = None
    #: The nickname of the bot before the recording, to put back at the end.
    #: None means that the bot had no nickname.
    previous_nick: str | None = None
    #: Whether the nickname shows the recording now.
    marked: bool = False

    def elapsed(self) -> float:
        """Seconds since recording began."""
        return time.perf_counter() - self.started_monotonic

    def remember(self, member: Any) -> None:
        """Cache a participant's display name.

        Names are resolved while recording because a participant may leave
        before the call ends, after which the guild no longer resolves them.
        """
        self.names[int(member.id)] = str(getattr(member, "display_name", member))

    def remember_all(self, members: Iterable[Any]) -> None:
        for member in members:
            self.remember(member)


async def name_the_unnamed(bot: Any, session: RecordingSession) -> int:
    """Find the name of each speaker that the session has no name for.

    Issue #13. The cache of names gets each person who is in the channel at the
    start and each person who joins. A speaker can still be missing: the
    member cache of the server can be incomplete, and a packet can arrive
    before Discord tells the bot who joined. The guild cache comes first, then
    a REST request for the member, then a request for the user. A request that
    fails leaves the speaker as "Unknown" with the user ID, as before.

    Returns how many names it found.
    """
    found = 0
    guild = session.guild
    for user_id in sorted(session.sink.user_ids):
        if user_id in session.names:
            continue
        member: Any = None
        lookups = (
            (getattr(guild, "get_member", None), False),
            (getattr(guild, "fetch_member", None), True),
            (getattr(bot, "fetch_user", None), True),
        )
        for method, remote in lookups:
            if not callable(method):
                continue
            try:
                member = await method(user_id) if remote else method(user_id)
            except Exception:
                log.debug("Could not look up the name of %s.", user_id, exc_info=True)
                member = None
            if member is not None:
                break
        if member is not None:
            session.remember(member)
            found += 1
    if found:
        log.info("Found the names of %d speakers that the cache did not have.", found)
    return found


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


#: How often a recording is measured against the buffer ceiling and its
#: connection checked. Often enough that a runaway is caught within a few
#: seconds of audio, rarely enough to be free.
BUFFER_CHECK_SECONDS = 15.0

#: Shortest gap between two progress lines, in seconds.
PROGRESS_INTERVAL = 15.0

log = logging.getLogger("stenos")


def log_progress(every: float = PROGRESS_INTERVAL) -> ProgressCallback:
    """Report transcription to the log, sparingly.

    Transcription is the longest part of a recording and the only part with no
    outward sign that it is working. A recording that stopped itself has nobody
    waiting on an interaction either, so the log is the only place its progress
    can appear at all.

    Reported on a timer rather than per segment, since an hour of conversation
    is hundreds of them and a line each would bury everything else. The first
    and last always report: the first is what says the work started, and the
    last is what says it finished rather than stalled.
    """
    # None rather than zero. perf_counter counts from an arbitrary point, and
    # on a host where that point is recent, zero is a time within the interval
    # and the opening report is the one held back.
    last: float | None = None

    def report(done: int, total: int) -> None:
        nonlocal last
        now = time.perf_counter()
        if last is not None and done < total and now - last < every:
            return
        last = now
        log.info("Transcribed %d of %d segments (%.0f%%).", done, total, 100.0 * done / total)

    return report


def discord_progress(
    channel: Any, loop: asyncio.AbstractEventLoop, every: float = PROGRESS_INTERVAL
) -> ProgressCallback:
    """Report transcription progress in the recording's text channel.

    ``log_progress`` writes to a place nobody watching the call is looking.
    This posts one message when transcription starts and edits it in place as
    segments complete, so the channel shows progress rather than the silence
    between the stop message and the eventual transcript.

    ``run_pipeline`` runs on a worker thread so it does not block the gateway
    heartbeat, and the callback it drives runs there too. Discord calls
    belong to the event loop, so each report is handed back to it with
    ``run_coroutine_threadsafe`` rather than awaited directly. Scheduling it
    is fire-and-forget and every failure inside it is swallowed: a channel
    that cannot be posted to, or a message deleted out from under an edit,
    must not interrupt a transcription that is otherwise succeeding.

    Shares ``every`` with ``log_progress`` so the two stay on one cadence
    rather than drifting into two schedules for the same event.

    Nothing is posted until there has been a wait worth reporting. The clock
    starts here, when transcription begins, rather than on the first segment,
    so a call that finishes inside one interval says nothing at all: a single
    segment recording used to announce "1/1 segments (100%)" after that segment
    had already been transcribed, which is noise, and short calls are most
    calls.
    """
    # Started here rather than left unset, so the first report is due at the
    # same remove from the start as every report after it is from the last.
    last = time.perf_counter()
    posted = False
    # A list rather than a bare variable: the coroutine below closes over it
    # and needs to see the message a later call stores, not the None it
    # captured when the closure was created.
    message: list[Any] = [None]
    # Reports are handed to the loop and not waited on, so two can be in flight
    # together. Without this the second finds message[0] still unset, because
    # the first has not returned from send yet, and posts a second message
    # instead of editing the first.
    posting = asyncio.Lock()

    async def _post_or_edit(done: int, total: int) -> None:
        text = f"Transcribing... {done}/{total} segments ({100.0 * done / total:.0f}%)"
        try:
            async with posting:
                if message[0] is None:
                    message[0] = await channel.send(text)
                else:
                    await message[0].edit(content=text)
        except Exception:
            log.warning("Could not update the Discord progress message.", exc_info=True)

    def report(done: int, total: int) -> None:
        nonlocal last, posted
        now = time.perf_counter()
        due = now - last >= every
        # The last report always lands, so the message does not sit at the
        # count it happened to be on when transcription finished. Only once
        # something has been posted, though: a run that ended inside the first
        # interval has nothing to correct and nothing to say.
        if not due and not (done == total and posted):
            return
        last = now
        posted = True
        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(_post_or_edit(done, total), loop)

    return report


def combine_progress(*callbacks: ProgressCallback) -> ProgressCallback:
    """Run several progress callbacks as one.

    ``run_pipeline`` takes a single ``progress`` callback. This is how
    ``finish_recording`` reports to both the log and the channel from the
    same calls without either callback knowing the other exists.
    """

    def report(done: int, total: int) -> None:
        for callback in callbacks:
            callback(done, total)

    return report


class StenosBot(discord.Bot):  # type: ignore[misc]
    """Discord client owning at most one recording per guild."""

    def __init__(self, config: Config, **options: Any) -> None:
        intents = discord.Intents.default()
        intents.voice_states = True
        super().__init__(intents=intents, **options)
        self.config = config
        self.sessions: dict[int, RecordingSession] = {}
        self.opt_outs = OptOuts(config.output_dir / OPT_OUT_FILE)
        self._shutting_down = False

    @tasks.loop(seconds=BUFFER_CHECK_SECONDS)
    async def _watch_recordings(self) -> None:
        # Connection first. A recording nothing is arriving on has no reason to
        # be measured against a ceiling it can no longer approach.
        #
        # Each is guarded separately, and neither is allowed to escape. A
        # discord.ext task re-raises after reporting, which ends the loop for
        # the lifetime of the process: every later recording would then run
        # with no ceiling and no disconnect detection, and the only sign would
        # be one traceback long since scrolled past. A check that fails is
        # worth a line in the log and another attempt in fifteen seconds.
        for check in (self.enforce_connection, self.enforce_buffer_limit, self.enforce_empty):
            try:
                await check()
            except Exception:
                log.exception(
                    "A recording check failed, and will run again shortly",
                    extra={"event": "check_failed", "check": check.__name__},
                )

    def watch_for_shutdown(self) -> bool:
        """Ask to be told about a termination signal, rather than stopped by it.

        py-cord binds both signals to the event loop's stop, which returns from
        run and cancels every task, so the close that would finish a recording
        is cancelled part way through. Bound here instead, after py-cord has
        bound them, because a later binding replaces an earlier one.

        Windows has no signal handlers on an event loop and says so. Ctrl+C
        there raises into the loop and reaches close by its own route, and
        there is no SIGTERM to catch.
        """
        loop = asyncio.get_running_loop()
        try:
            for received in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(received, self._begin_shutdown, received)
        except (NotImplementedError, RuntimeError, AttributeError, ValueError):
            log.debug("This platform does not take signal handlers on the event loop.")
            return False
        return True

    def _begin_shutdown(self, received: signal.Signals) -> None:
        """Close on the loop, once, however many signals arrive.

        A second signal while a recording is still transcribing would otherwise
        start a second close and transcribe it twice.
        """
        if self._shutting_down:
            log.warning("Already shutting down. %s ignored.", received.name)
            return
        self._shutting_down = True
        log.info(
            "%s received. Finishing any recording before exit.",
            received.name,
            extra={"event": "stop_signal", "signal": received.name},
        )
        self.loop.create_task(self.close())

    async def on_ready(self) -> None:
        log.info("Connected as %s", self.user)
        # on_ready fires again after every reconnect, and starting a loop that
        # is already running raises.
        if not self._watch_recordings.is_running():
            self._watch_recordings.start()
        self.watch_for_shutdown()

    async def over_budget(self) -> list[RecordingSession]:
        """Sessions holding more audio than the configured ceiling allows.

        Removed from the register as they are found, so a session cannot be
        stopped twice by two checks overlapping, and so the stop command sees a
        recording that is already ending as one that is not there.
        """
        over = [session for session in list(self.sessions.values()) if self._past_ceiling(session)]
        for session in over:
            self.sessions.pop(session.guild_id, None)
        return over

    def ceiling(self, session: RecordingSession) -> tuple[float, str]:
        """The limit that ends this recording, and the setting that named it.

        A recording with somewhere to spill is bounded by the disk it is
        spilling to. One without is bounded by memory, as every recording was
        before there was anywhere else for the audio to go.
        """
        if session.sink.spills:
            return self.config.max_disk_mb, "MAX_DISK_MB"
        return self.config.max_buffer_mb, "MAX_BUFFER_MB"

    def _past_ceiling(self, session: RecordingSession) -> bool:
        limit, _setting = self.ceiling(session)
        if limit <= 0:
            return False
        # Both halves, because a recording that spilled holds most of itself on
        # disk and measuring only what is resident would never fire again.
        return session.sink.total_bytes > int(limit * 1_000_000)

    def connection_lost(self, session: RecordingSession) -> bool:
        """Whether a session's voice client reports itself no longer connected.

        Read through a guard rather than directly. A py-cord that renames or
        removes ``is_connected`` would otherwise read as every recording having
        dropped, and the next check would end all of them.
        """
        probe = getattr(session.voice_client, "is_connected", None)
        if not callable(probe):
            return False
        try:
            return not bool(probe())
        except Exception:
            return False

    def reconnecting(self, session: RecordingSession) -> bool:
        """Whether py-cord is part way through restoring the voice connection.

        py-cord runs a voice connection through a handshake, from
        ``disconnected`` to ``connected``, and ``is_connected`` is true only at
        the end of it. A state that is neither endpoint is an attempt in
        flight, which is worth waiting for rather than ending a call over.

        Guarded the way ``connection_lost`` is, and falsely for the same
        reason turned around: a py-cord that renames this reads as not
        recovering, so a recording ends on the grace as it always did, rather
        than waiting on a recovery nothing can see the end of.
        """
        state = getattr(getattr(session.voice_client, "_connection", None), "state", None)
        name = getattr(state, "name", None)
        if not isinstance(name, str):
            return False
        return name not in {"disconnected", "connected"}

    async def stranded(self) -> list[RecordingSession]:
        """Sessions whose voice connection has been gone longer than the grace.

        Losing the network takes the gateway with it, so the voice state update
        that would have said so never arrives and the only account left is the
        connection's own. py-cord reconnects and resumes on its own and reads
        as disconnected for the whole of that attempt, which is why a recording
        ends on how long the connection has been gone rather than on the first
        check that finds it missing.

        Removed from the register as they are found, for the same reason
        ``over_budget`` removes them: two checks overlapping must not both end
        the same recording.
        """
        grace = self.config.disconnect_grace
        ceiling = self.config.max_outage
        if grace <= 0 and ceiling <= 0:
            return []

        now = time.perf_counter()
        lost = []
        for session in list(self.sessions.values()):
            if not self.connection_lost(session):
                # Cleared rather than left. A connection that came back must
                # not count the time it was away against the next outage.
                away = session.outage_since
                session.disconnected_since = None
                session.outage_since = None
                if away is not None:
                    await self.report_recovery(session, now - away)
                continue

            if session.outage_since is None:
                session.outage_since = now
            if ceiling > 0 and now - session.outage_since >= ceiling:
                # Whatever py-cord is doing, it has had long enough. A host
                # whose network never comes back would otherwise hold the
                # recording open reporting a call that receives nothing.
                lost.append(session)
                continue

            if self.reconnecting(session):
                # An attempt is in flight, so the grace has nothing to measure
                # yet. Cleared, so a recovery that fails and is retried gets
                # the whole grace rather than the remainder of an earlier one.
                if session.disconnected_since is not None:
                    session.disconnected_since = None
                continue

            if grace <= 0:
                continue
            if session.disconnected_since is None:
                session.disconnected_since = now
                log.warning(
                    "Voice connection to %s is down, waiting %.0fs for it to come back.",
                    session.channel_name,
                    grace,
                )
            elif now - session.disconnected_since >= grace:
                lost.append(session)

        for session in lost:
            self.sessions.pop(session.guild_id, None)
        return lost

    def outage_limit(self, session: RecordingSession) -> tuple[float, str]:
        """The limit that ended this recording, and the setting that named it.

        Read from the clocks rather than recorded when the decision was made,
        because the caller runs in the same tick as ``stranded`` and the two
        ceilings cannot both have just expired.
        """
        ceiling = self.config.max_outage
        since = session.outage_since
        if ceiling > 0 and since is not None and time.perf_counter() - since >= ceiling:
            return ceiling, "MAX_OUTAGE"
        return self.config.disconnect_grace, "DISCONNECT_GRACE"

    async def report_recovery(self, session: RecordingSession, away: float) -> None:
        """Say that a recording carried on through an outage.

        The transcript shows a stretch of nothing where the connection was
        down, and a reader has no way to tell that from a room that went quiet.
        Reported where the recording was started from, since nobody asked for
        this and there is no interaction to answer.
        """
        log.info(
            "Voice connection to %s came back after %.0fs. The recording continues.",
            session.channel_name,
            away,
        )
        await _reply(
            session.text_channel,
            f"The voice connection to {session.channel_name} dropped for "
            f"{format_duration(away)} and came back. The recording continued, so that "
            f"stretch is silent in the transcript rather than missing from it.",
            None,
        )

    async def enforce_connection(self) -> None:
        """End any recording whose connection did not come back, and say why."""
        for session in await self.stranded():
            limit, setting = self.outage_limit(session)
            log.warning(
                "Voice connection to %s did not come back within the %s limit, "
                "stopping the recording.",
                session.channel_name,
                setting,
            )
            await self.finish_and_report(
                session,
                stopped=(
                    f"Recording stopped after {format_duration(session.elapsed())}: "
                    f"the voice connection to {session.channel_name} was lost and did "
                    f"not come back within {limit:g} seconds"
                ),
                closing=(
                    "Everything captured before the connection dropped was transcribed. "
                    f"Raise {setting} to wait longer for a recovery."
                ),
            )

    def people_in(self, session: RecordingSession) -> int | None:
        """How many people are in the recorded channel, or None if unknown.

        Bots do not count, and this bot does not count. Read through guards,
        because a py-cord that moves ``channel`` must not look like an empty
        channel and stop each recording.
        """
        channel = getattr(session.voice_client, "channel", None)
        members = getattr(channel, "members", None)
        if members is None:
            return None
        try:
            return sum(
                1
                for member in members
                if not self.is_self(member) and not getattr(member, "bot", False)
            )
        except Exception:
            return None

    async def deserted(self) -> list[RecordingSession]:
        """Sessions whose channel has been empty for ``EMPTY_TIMEOUT``.

        Issue #16. A person can leave and come back, so one empty check does
        not stop a recording. Taken from the register as they are found, as in
        ``stranded``, so two checks cannot stop the same recording.
        """
        timeout = self.config.empty_timeout
        if timeout <= 0:
            return []
        now = time.perf_counter()
        empty = []
        for session in list(self.sessions.values()):
            people = self.people_in(session)
            if people is None or people > 0:
                session.empty_since = None
                continue
            if session.empty_since is None:
                session.empty_since = now
                log.info(
                    "Nobody is in %s. The recording stops in %.0fs if nobody comes back.",
                    session.channel_name,
                    timeout,
                )
            elif now - session.empty_since >= timeout:
                empty.append(session)
        for session in empty:
            self.sessions.pop(session.guild_id, None)
        return empty

    async def enforce_empty(self) -> None:
        """Stop each recording in a channel that stayed empty, and say why."""
        timeout = self.config.empty_timeout
        for session in await self.deserted():
            log.info("%s stayed empty, stopping the recording.", session.channel_name)
            await self.finish_and_report(
                session,
                stopped=(
                    f"Recording stopped after {format_duration(session.elapsed())}: "
                    f"nobody was in {session.channel_name} for {format_duration(timeout)}"
                ),
                closing="Set EMPTY_TIMEOUT to 0 to keep recording an empty channel.",
            )

    async def end_recording(self, guild_id: int) -> tuple[str, Any, RecordingResult | None] | None:
        """Stop the recording in a guild and produce what came of it.

        Returns None when there is nothing recording, so a caller can say so in
        its own words rather than being handed a sentence written for Discord.

        Deregistered before it is finished, not after. Transcription takes
        minutes, and a second stop arriving during it would otherwise find the
        session still registered and transcribe the same call twice.

        The rendering is inherited rather than chosen: ``finish_recording``
        already produced a message and an attachment for every other way a
        recording ends, and it knows nothing about interactions, which is why
        there is so little here. The result travels beside them, so a caller
        that wants the transcript path rather than a sentence written for
        Discord has it without running the pipeline again.
        """
        session = self.sessions.pop(guild_id, None)
        if session is None:
            return None
        return await finish_recording(self, session)

    async def stop_and_report(
        self, guild_id: int
    ) -> tuple[str, Any, RecordingResult | None] | None:
        """Stop the recording in a guild and post the result in its text channel.

        The window uses this. It has no interaction to answer, so the result
        goes to the channel where the recording started, as for a recording
        that stops by itself. Returns None when nothing records in the guild.
        """
        session = self.sessions.get(guild_id)
        finished = await self.end_recording(guild_id)
        if session is None or finished is None:
            return None
        message, attachment, _result = finished
        await _reply(session.text_channel, message, attachment)
        return finished

    async def finish_and_report(
        self,
        session: RecordingSession,
        *,
        stopped: str,
        closing: str = "",
    ) -> None:
        """Finish a recording nobody asked to stop, and post what came of it.

        There is no interaction to answer, so what the stop command would have
        replied goes to the channel the recording was started from instead.
        Sending is guarded: that channel may be gone by now, and failing to
        announce a transcript must not discard one already written to disk.
        """
        message, attachment, _result = await finish_recording(
            self, session, stopped=stopped, closing=closing
        )
        await _reply(session.text_channel, message, attachment)

    async def enforce_buffer_limit(self) -> None:
        """End any recording that has outgrown the ceiling, and say why.

        A recording that runs until the host is out of memory takes the whole
        call with it. Stopping it leaves everything captured so far written out
        and a message naming the setting that decided it.
        """
        for session in await self.over_budget():
            limit, setting = self.ceiling(session)
            held = session.sink.total_bytes / 1_000_000
            log.warning(
                "Recording in %s reached the %s limit at %.1f MB, stopping it.",
                session.channel_name,
                setting,
                held,
            )
            await self.finish_and_report(
                session,
                stopped=(
                    f"Recording stopped at the {limit:g} MB limit after "
                    f"{format_duration(session.elapsed())}"
                ),
                closing=f"Raise {setting} to record for longer.",
            )

    async def finish_all(self, *, stopped: str, closing: str = "") -> None:
        """End every live recording, one at a time, reporting each.

        Sessions are taken from the register as they are handled, so a check
        running alongside this finds nothing left to end rather than ending the
        same recording twice.
        """
        for guild_id in list(self.sessions):
            session = self.sessions.pop(guild_id, None)
            if session is None:
                continue
            log.warning(
                "Finishing the recording in %s before exit.",
                session.channel_name,
                extra={"event": "recording_finished_on_exit", "channel": session.channel_name},
            )
            await self.finish_and_report(session, stopped=stopped, closing=closing)

    async def close(self) -> None:
        """Finish every live recording before disconnecting.

        A recording exists only in memory until it is transcribed and written,
        so a process that exits with one running loses the whole call. The
        intended host is unattended and runs under a service manager that
        restarts it, which makes this the ordinary path rather than a rare one.

        Transcription can take minutes, and this is what keeps the process
        alive for them. A service manager that kills rather than waits is the
        one thing that can still lose a recording here, which is why the
        operational notes ask for a stop timeout that allows for it.
        """
        if self._watch_recordings.is_running():
            self._watch_recordings.cancel()

        await self.finish_all(
            stopped="Recording stopped because the bot is shutting down",
            closing="Everything captured up to that point was transcribed.",
        )
        await super().close()

    def is_self(self, member: Any) -> bool:
        """Whether a voice state update is about this bot rather than a participant."""
        user = self.user
        if user is None:
            return False
        return int(getattr(member, "id", 0)) == int(user.id)

    async def begin_recording(
        self,
        channel: Any,
        *,
        text_channel: Any,
        guild: Any = None,
    ) -> RecordingSession:
        """Join a voice channel and start recording it.

        Everything a recording needs to begin, with nothing about how it was
        asked for. The slash command validates an interaction and renders the
        answer; this does the work, so an interface that has no interaction to
        validate can drive the same path rather than imitating a command.

        The session is returned rather than registered. A recording is not
        announced yet at this point, and announcing is what gates it: one that
        cannot say it has started does not start. ``keep_recording`` registers
        it once that has happened, and ``abandon_recording`` undoes this.

        Raises ``RecordingError`` with a sentence for whoever asked, having
        already disconnected, so a failure leaves nothing behind.
        """
        guild_id = int(getattr(guild, "id", 0) or 0)
        if guild_id and guild_id in self.sessions:
            raise RecordingError("A recording is already in progress.")

        try:
            voice_client = await channel.connect()
        except Exception as error:
            log.exception("Could not join %s", channel.name)
            raise RecordingError(
                f"Could not join {channel.name}: {error.__class__.__name__}: {error}. "
                f"Check that the bot has the Connect permission for that channel."
            ) from error

        started_at = datetime.now(UTC)
        channel_name = str(channel.name)
        sink = TimestampedSink(
            segment_gap=self.config.segment_gap,
            max_segment=self.config.max_segment,
            storage=open_storage(self.config, channel_name, started_at),
            spill_above=int(self.config.max_buffer_mb * 1_000_000),
            excluded=self.opt_outs.__contains__,
        )
        session = RecordingSession(
            guild_id=guild_id,
            channel_id=int(channel.id),
            channel_name=channel_name,
            text_channel=text_channel,
            voice_client=voice_client,
            sink=sink,
            guild=guild,
            started_at=started_at,
        )
        session.remember_all(getattr(channel, "members", []))

        # py-cord 2.8 never tells a sink which client it belongs to. The line
        # that did is commented out in its reader, and the opus decoder asserts
        # on it while handling the first packet, so the router thread dies with
        # the audio already decrypted and one step from being buffered.
        sink.init(voice_client)

        # One malformed frame would otherwise stop the router thread and
        # with it the recording, discarding everything that follows.
        tolerate_undecodable_frames()

        try:
            voice_client.start_recording(sink, _on_recording_finished)
        except Exception as error:
            log.exception("Could not start recording")
            with contextlib.suppress(Exception):
                await voice_client.disconnect()
            raise RecordingError(
                f"Could not start recording: {error.__class__.__name__}: {error}. "
                f"Voice reception is currently broken in {receive_support().version}, "
                f"tracked at {PYCORD_RECEIVE_ISSUE}."
            ) from error

        return session

    async def start_announced(
        self,
        channel: Any,
        *,
        text_channel: Any,
        guild: Any = None,
        announce_to: Any = None,
    ) -> RecordingSession:
        """Join a channel, announce the recording, and keep it.

        The slash command and the window both start a recording this way.
        ``announce_to`` gets the announcement. It is the interaction of a slash
        command, or the text channel when nobody used a command.

        Recording law is different in each country, and a silent recording is
        never the intent. Thus a recording that the bot cannot announce does
        not start. This raises ``RecordingError`` in that case too.
        """
        session = await self.begin_recording(channel, text_channel=text_channel, guild=guild)
        destination = announce_to if announce_to is not None else text_channel
        if not await _reply(destination, announcement(session.channel_name), None):
            log.warning(
                "Could not announce the recording in %s, so it was not started.",
                session.channel_name,
            )
            await self.abandon_recording(session)
            raise RecordingError(
                f"Could not post the announcement for {session.channel_name}, "
                f"so the recording did not start."
            )
        self.keep_recording(session)
        log.info(
            "Recording %s.",
            session.channel_name,
            extra={
                "event": "recording_started",
                "guild": session.guild_id,
                "channel": session.channel_name,
            },
        )
        await self.show_recording(session)
        return session

    async def show_recording(self, session: RecordingSession) -> None:
        """Show in the nickname of the bot that it records.

        A person who joins the channel later did not see the announcement.
        The member list shows the nickname to each person in the server.
        The bot needs the Change Nickname permission for this. Without it,
        the recording continues and only the log says so.
        """
        me = getattr(session.guild, "me", None)
        if me is None:
            return
        current = getattr(me, "nick", None)
        name = current or str(getattr(me, "display_name", "") or "Stenos")
        try:
            await me.edit(nick=recording_nickname(name))
        except Exception as error:
            log.info("Could not change the nickname to show the recording: %s", error)
            return
        session.previous_nick = current
        session.marked = True

    async def hide_recording(self, session: RecordingSession) -> None:
        """Put back the nickname that the bot had before the recording."""
        if not session.marked:
            return
        me = getattr(session.guild, "me", None)
        if me is None:
            return
        try:
            await me.edit(nick=session.previous_nick)
        except Exception as error:
            log.info("Could not put back the nickname: %s", error)
            return
        session.marked = False

    def keep_recording(self, session: RecordingSession) -> None:
        """Register a recording that has been announced, so it can be stopped."""
        self.sessions[session.guild_id] = session

    async def abandon_recording(self, session: RecordingSession) -> None:
        """Undo a recording that began and must not continue.

        Used where announcing it failed, which is the one case that starts a
        recording and then must not have one: silent recording is never the
        intent, so a recording nobody was told about is stopped rather than
        kept.
        """
        with contextlib.suppress(Exception):
            session.voice_client.stop_recording()
        session.sink.cleanup()
        with contextlib.suppress(Exception):
            await session.voice_client.disconnect()

    async def on_voice_state_update(self, member: Any, before: Any, after: Any) -> None:
        """Track a recorded channel's membership, and notice the bot leaving it."""
        session = self.sessions.get(getattr(member.guild, "id", 0))
        if session is None:
            return

        if self.is_self(member):
            await self.left_the_channel(session, after)
            return

        if getattr(after.channel, "id", None) == session.channel_id:
            session.remember(member)

    async def left_the_channel(self, session: RecordingSession, after: Any) -> None:
        """React to the bot's own voice state changing during a recording.

        Being moved to another channel ends the recording at once. It cannot be
        carried on through: what was captured belongs to the channel the
        transcript is named after, and a recording that quietly followed the
        bot elsewhere would file one call's speech under another's. A reconnect
        rejoins the channel it left, so a different one is always a real move.

        Leaving the channel entirely does not end it, though it looks like the
        clearer signal of the two. py-cord's reconnect asks Discord to remove
        the bot from the channel before rejoining, so this arrives during a
        recovery exactly as it does during a kick, and nothing here can tell
        them apart. It starts the disconnect clock instead and leaves the
        decision to the grace period, which costs a kicked recording that grace
        and saves a recovering one entirely.
        """
        channel_id = getattr(getattr(after, "channel", None), "id", None)
        if channel_id == session.channel_id:
            return

        if channel_id is None:
            if session.disconnected_since is None:
                session.disconnected_since = time.perf_counter()
                log.warning(
                    "Removed from %s. Waiting to see whether it is a reconnect.",
                    session.channel_name,
                )
            return

        # Deregistered here, since the handler above only looked the session up.
        # Discord repeats voice state updates, so a session left registered
        # would be transcribed once per arrival.
        if self.sessions.pop(session.guild_id, None) is None:
            return

        log.warning("Moved out of %s, stopping the recording.", session.channel_name)
        await self.finish_and_report(
            session,
            stopped=(
                f"Recording stopped after {format_duration(session.elapsed())}: "
                f"the bot was moved out of {session.channel_name}"
            ),
            closing="Everything captured up to that point was transcribed.",
        )


async def finish_recording(
    bot: StenosBot,
    session: RecordingSession,
    *,
    stopped: str = "Recording stopped",
    closing: str = "",
) -> tuple[str, Any, RecordingResult | None]:
    """Stop, transcribe, and write out one recording, whoever asked for it.

    Shared by the stop command and the buffer ceiling, so a recording that ends
    itself produces the same transcript and the same message as one that was
    asked to stop, rather than a second implementation that drifts from this.

    Returns what to say, what to attach if anything, and the result itself.
    The result is None wherever there is not one: a recording that captured
    nothing, a backend that would not load, a transcription that failed. Every
    caller so far wanted only the first two, but a sentence written for Discord
    is no use to anything else, and the paths and speakers are only here.

    Nothing here raises: a caller is usually answering a deferred command, and
    an exception escaping would leave it answering forever, which is
    indistinguishable from a transcription that is merely slow.
    """
    try:
        session.voice_client.stop_recording()
    except Exception as error:
        log.warning("Stopping the recording failed: %s", error)
    session.sink.cleanup()
    await bot.hide_recording(session)

    # Read before disconnecting. The connection state is gone afterwards, and
    # it is the only account of why a recording captured nothing.
    dave = dave_state(session.voice_client)
    with contextlib.suppress(Exception):
        await session.voice_client.disconnect()

    # A speaker who was in the channel before the bot joined, or whose name
    # was not in the cache, would be "Unknown" in the transcript.
    await name_the_unnamed(bot, session)

    # Checked before the backend is loaded, so a recording that captured
    # nothing does not wait on a model that has nothing to do.
    integrity = check_recording(session.sink, dave)
    if not integrity.ok:
        log.warning(
            "Recording captured no usable audio (%s): %s",
            integrity.reason,
            dave.summary,
        )
        return f"{stopped}. {integrity.detail}", None, None

    try:
        backend = await asyncio.to_thread(
            load_backend,
            bot.config.whisper_backend,
            bot.config.whisper_model,
        )
        result = await asyncio.to_thread(
            run_pipeline,
            session.sink,
            session.names,
            channel_name=session.channel_name,
            config=bot.config,
            backend=backend,
            recorded_at=session.started_at,
            progress=combine_progress(
                log_progress(),
                discord_progress(session.text_channel, asyncio.get_running_loop()),
            ),
        )
    except BackendUnavailableError as error:
        log.error("Transcription backend unavailable: %s", error)
        return (
            (
                f"{stopped}, but the transcription backend is unavailable, "
                f"so the audio could not be transcribed. {error}"
            ),
            None,
            None,
        )
    except Exception as error:
        log.exception("Transcription failed")
        return (
            (f"{stopped}, but transcription failed: {error.__class__.__name__}: {error}"),
            None,
            None,
        )

    # Recorded before anything is sent. Both ways of announcing a recording can
    # fail, an interaction that expired and a channel the bot can no longer
    # post to, and the transcript exists either way: the log is then the only
    # thing that can say where it went.
    log.info(
        "Wrote %s (%d lines, %d segments).",
        result.transcript_path,
        len(result.lines),
        result.segment_count,
        extra={
            "event": "transcript_written",
            "path": result.transcript_path,
            "lines": len(result.lines),
            "segments": result.segment_count,
            "speakers": result.speakers,
            "duration": round(result.duration, 3),
        },
    )
    for path in [*result.extra_paths, *result.audio_paths]:
        log.info("Wrote %s.", path, extra={"event": "file_written", "path": path})

    message = describe_result(result, stopped=stopped)
    # Taken rather than read. The counter belongs to a method shared by every
    # recording, so leaving it standing makes the next recording report these
    # frames as its own.
    skipped = take_skipped_frames()

    # Logged rather than posted. Recovered packets are audio the repairs kept
    # rather than anything the caller has to act on, and the count has never
    # been surfaced anywhere despite being kept since the repair was written.
    recovered = take_recovered_frames()
    if recovered:
        log.info(
            "Recovered %d packets a jitter buffer flush would have discarded.",
            recovered,
            extra={"event": "packets_recovered", "packets": recovered},
        )
    if skipped:
        # A gap in a transcript should have a stated cause rather than looking
        # like a pause in the conversation.
        message += (
            f" {skipped} packets would not decode and were skipped, "
            f"so short stretches of audio are missing."
        )
    if closing:
        message += f" {closing}"

    upload, note = deliverable(result, getattr(session.guild, "filesize_limit", 0) or 0)
    if note:
        message += f" {note}"
    return message, None if upload is None else discord.File(upload), result


def register_commands(bot: StenosBot, guild_ids: list[int] | None = None) -> Any:
    """Attach the record command group to a bot instance."""
    group = bot.create_group(
        "record",
        "Record the voice channel and produce a speaker attributed transcript",
        guild_ids=guild_ids,
    )

    @group.command(name="start", description="Join your voice channel and begin recording")
    async def record_start(ctx: discord.ApplicationContext) -> None:
        guild_id = ctx.guild_id
        if guild_id is None:
            await ctx.respond("This command works only inside a server.", ephemeral=True)
            return

        voice_state = getattr(ctx.author, "voice", None)
        channel = getattr(voice_state, "channel", None)
        if channel is None:
            await ctx.respond("Join a voice channel first.", ephemeral=True)
            return

        if guild_id in bot.sessions:
            await ctx.respond("A recording is already in progress.", ephemeral=True)
            return

        # Deferred before connecting, not after. Joining a voice channel takes
        # several seconds and an interaction token expires after three, so a
        # reply written afterwards is refused as an unknown interaction and the
        # caller is told the application did not respond.
        await ctx.defer()

        try:
            await bot.start_announced(
                channel,
                text_channel=ctx.channel,
                guild=getattr(ctx, "guild", None),
                announce_to=ctx.followup,
            )
        except RecordingError as refused:
            await _reply(ctx.followup, str(refused), None)

    @group.command(name="stop", description="Stop recording and post the transcript")
    async def record_stop(ctx: discord.ApplicationContext) -> None:
        guild_id = getattr(ctx, "guild_id", 0)
        session = bot.sessions.get(guild_id)
        if session is None:
            await ctx.respond("No recording is in progress.", ephemeral=True)
            return

        await ctx.defer()
        finished = await bot.end_recording(guild_id)
        if finished is None:
            # Stopped by something else between the check above and here: the
            # buffer ceiling, a lost connection, or a shutdown. That path posts
            # its own message, so saying anything more would be a second one.
            await _reply(ctx.followup, "The recording had already stopped.", None)
            return
        message, attachment, _result = finished

        if not await _reply(ctx.followup, message, attachment):
            # A deferred interaction is good for fifteen minutes. An hour of
            # conversation on a CPU backend transcribes for longer than that,
            # which is the case this project is built for, and the token is
            # dead by the time there is anything to say. The transcript is
            # already written, so the only thing at stake is whether anyone is
            # told: the channel the recording was started from is told instead.
            log.warning("The stop interaction expired, so the result went to the channel.")
            await _reply(session.text_channel, message, attachment)

    @group.command(name="status", description="Report the state of the current recording")
    async def record_status(ctx: discord.ApplicationContext) -> None:
        session = bot.sessions.get(getattr(ctx, "guild_id", 0))
        if session is None:
            await ctx.respond("No recording is in progress.", ephemeral=True)
            return

        # Packets arriving is the ground truth, so the encryption state is only
        # raised when nothing has been captured yet. Reporting it while audio
        # is plainly coming in would be noise, and would misread any py-cord
        # that moves the attribute this is read from.
        note = ""
        if session.sink.packet_count == 0:
            dave = dave_state(session.voice_client)
            if not dave.receives_audio:
                note = f" No audio has arrived yet: {dave.summary}."

        # What it holds, against what it is allowed to hold. Nothing surfaced
        # this before, so the first sign of approaching the ceiling was the
        # recording stopping itself at it.
        held = session.sink.buffered_bytes / 1_000_000
        limit = bot.config.max_buffer_mb
        ceiling = f"of {limit:g} MB" if limit > 0 else "with no limit set"
        unattributed = session.sink.unattributed_packets
        if unattributed:
            note += (
                f" {unattributed} packets arrived before their speaker was known "
                f"and were not attributed to anyone."
            )

        await ctx.respond(
            f"Recording {session.channel_name} for {format_duration(session.elapsed())}. "
            f"{len(session.sink.user_ids)} participants have spoken so far, "
            f"holding {held:.1f} MB {ceiling}.{note}",
            ephemeral=True,
        )

    @group.command(name="optout", description="Do not record me, on any server")
    async def record_optout(ctx: discord.ApplicationContext) -> None:
        user_id = int(ctx.author.id)
        changed = bot.opt_outs.add(user_id)
        live = any(user_id in session.names for session in bot.sessions.values())
        message = (
            "You opted out. Stenos keeps no audio of you and writes no line for you, "
            "in this recording and in later recordings. Run /record optin to undo this."
            if changed
            else "You already opted out. Run /record optin to undo this."
        )
        if changed and live:
            message += " The audio of you that this recording already has is removed."
        await ctx.respond(message, ephemeral=True)

    @group.command(name="optin", description="Record me again")
    async def record_optin(ctx: discord.ApplicationContext) -> None:
        changed = bot.opt_outs.remove(int(ctx.author.id))
        await ctx.respond(
            "You opted in. Stenos records you again from now on."
            if changed
            else "You did not opt out, so nothing changed.",
            ephemeral=True,
        )

    return group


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


def _on_recording_finished(exception: BaseException | None = None) -> None:
    """Surface any error raised by the receive loop.

    Deliberately not a coroutine. py-cord calls this straight from the router
    thread rather than awaiting it, so a coroutine would be created, never run,
    and the error it was meant to report would be lost behind a warning about
    a coroutine that was never awaited.
    """
    if exception is not None:
        log.error("Recording ended with an error: %s", exception)


async def _reply(destination: Any, message: str, attachment: Any) -> bool:
    """Send a result, reporting whether it arrived rather than raising.

    The keyword is omitted rather than passed as None. Discord's helper reads
    an attribute off whatever it is given, so an explicit None raises while
    building the message and the caller is left waiting.
    """
    try:
        if attachment is None:
            await destination.send(message)
        else:
            await destination.send(message, file=attachment)
    except Exception as error:
        log.warning("Could not deliver the result: %s: %s", error.__class__.__name__, error)
        return False
    return True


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


def build_bot(config: Config) -> StenosBot:
    """Construct a bot with the record commands registered."""
    bot = StenosBot(config)
    guild_ids = [config.guild_id] if config.guild_id is not None else None
    register_commands(bot, guild_ids)
    return bot


def _repaired(applied: bool) -> str:
    """How a repair that reports only whether it was needed reads in the report."""
    return "applied" if applied else "not needed"


def _limit(value: float, unit: str) -> str:
    """A ceiling that zero switches off, rendered so the report says which."""
    return f"{value:g}{unit}" if value > 0 else "none"


class RecordingError(RuntimeError):
    """A recording could not be started, with a sentence saying why.

    Carries what to tell whoever asked rather than a stack trace, because both
    callers report it: a slash command answers an interaction with it and the
    interface will put it on screen.
    """


def open_storage(config: Config, channel_name: str, started_at: datetime) -> SpillWriter | None:
    """Somewhere for this recording's audio to go if it outgrows memory.

    Handed to the sink at the start rather than made when the ceiling is
    reached, so the manifest carries the channel and the moment the call began
    rather than the moment memory ran out. Nothing is created until something
    actually spills.

    A ceiling of zero means the caller wants the whole call resident, so there
    is nowhere to spill and nothing to open.
    """
    if config.max_buffer_mb <= 0:
        return None
    stem = transcript_stem(channel_name, started_at)
    return SpillWriter(
        config.output_dir / f"{stem}{SPILL_SUFFIX}",
        channel=channel_name,
        started_at=started_at,
        sample_rate=TARGET_SAMPLE_RATE,
    )


def output_state(directory: Path) -> str:
    """Whether a transcript could actually be written to this directory.

    Tried rather than inspected, because the answer depends on the filesystem
    and on who is running, and because a recording finds out at the end of a
    call: the transcript is written once, after transcription, and a directory
    that will not take it costs the whole recording. This is the one command
    somebody runs before leaving a host unattended.
    """
    probe = directory / ".stenos-write-check"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError as error:
        reason = error.strerror or error
        return f"{directory} CANNOT BE WRITTEN ({error.__class__.__name__}: {reason})"
    return str(directory)


def describe_environment(config: Config) -> str:
    """Report the resolved runtime configuration without connecting to Discord.

    Reporting a repair applies it, which is the same thing asking about the
    decryption has always done. The command exits immediately afterwards, so
    nothing is left half prepared.
    """
    resolved, available, detail = backend_status(config.whisper_backend)
    runtime = "frozen executable" if bundle_directory() is not None else "installation"
    lines = [
        f"stenos {__version__} ({runtime})",
        f"python           {platform.python_version()} on {platform.system()} {platform.machine()}",
        f"backend          {config.whisper_backend} resolves to {resolved}",
        f"backend usable   {available} ({detail})",
        f"model            {config.whisper_model}",
        f"language         {config.language or 'auto'}",
        f"segment gap      {config.segment_gap}s",
        f"minimum segment  {config.min_segment}s",
        f"maximum segment  {config.max_segment}s",
        f"buffer limit     {_limit(config.max_buffer_mb, 'MB')}",
        f"disk limit       {_limit(config.max_disk_mb, 'MB')}",
        f"disconnect grace {_limit(config.disconnect_grace, 's')}",
        f"max outage       {_limit(config.max_outage, 's')}",
        f"empty timeout    {_limit(config.empty_timeout, 's')}",
        f"output directory {output_state(config.output_dir)}",
        f"keep audio       {config.keep_audio}",
        f"output formats   {', '.join(('txt', 'json', *config.output_formats))}",
        f"opus loaded      {ensure_opus()}",
        f"encryption       {dave_support().summary}",
        f"receive          {receive_support().summary}",
        f"receive repair   {receive_repair_state().summary}",
        f"decode repair    {_repaired(recover_decoded_audio())}",
        f"handoff repair   {_repaired(recover_flushed_packets())}",
        f"certificates     {certificate_bundle() or 'system default'}",
    ]
    return "\n".join(lines)


def sink_of(segments: Iterable[Segment]) -> TimestampedSink:
    """A sink holding segments that were placed on a timeline somewhere else.

    Appended rather than written through, because ``write`` places a packet on
    a clock and these already carry the offsets they were given, whether by the
    call that spilled them or by the file they were split out of.
    """
    sink = TimestampedSink()
    sink._segments.extend(segments)
    return sink


def recover_recording(found: SpilledRecording, config: Config) -> RecordingResult:
    """Transcribe a recording its own process never finished.

    The audio is read back into segments and put through the same pipeline a
    live recording ends with, so a recovered transcript is the same file, named
    the same way, as the one the call would have produced. Nothing about the
    directory says which participant said what beyond the identifiers, which is
    why the manifest carries the names.
    """
    segments = []
    for item in found.segments:
        segment = Segment(
            user_id=item.user_id,
            start=item.start,
            pcm=bytearray(found.audio_of(item)),
        )
        segment.sample_rate = item.sample_rate
        segments.append(segment)
    return run_pipeline(
        sink_of(segments),
        found.names,
        channel_name=found.channel,
        config=config,
        backend=load_backend(config.whisper_backend, config.whisper_model),
        recorded_at=found.started_at,
    )


def transcribe_files(paths: Sequence[Path], config: Config) -> RecordingResult:
    """Transcribe audio files as though they were one recording.

    One file per participant, which is the shape ``KEEP_AUDIO`` writes: each is
    laid out on the call's timeline with silence in the gaps, so splitting on
    that silence recovers where each stretch of speech belongs and the files
    merge into a single transcript the way the streams did.

    A file whose name does not carry an identifier becomes an unnamed speaker
    of its own, so audio recorded elsewhere still transcribes, with attribution
    that says only which file a line came from.
    """
    segments: list[Segment] = []
    names: dict[int, str] = {}
    for index, path in enumerate(paths):
        found = speaker_from_filename(path.stem)
        # Negative, so an invented identifier can never collide with a Discord
        # one, and stable within a run so two files stay two speakers.
        user_id, name = found if found is not None else (-(index + 1), path.stem)
        names[user_id] = name
        pcm, rate = read_speaker_wav(path)
        segments.extend(
            segments_from_audio(
                pcm,
                user_id=user_id,
                sample_rate=rate,
                gap=config.segment_gap,
            )
        )

    channel = paths[0].parent.name or "audio"
    return run_pipeline(
        sink_of(sorted(segments, key=lambda segment: (segment.start, segment.user_id))),
        names,
        channel_name=channel,
        config=config,
        backend=load_backend(config.whisper_backend, config.whisper_model),
    )


#: Said when tkinter is not installed. Here rather than beside the widgets,
#: because the module holding those imports tkinter and so cannot be imported
#: to ask it, and here rather than in interface.py, which imports this module.
MISSING_TOOLKIT = (
    "The interface needs tkinter, which this Python was built without. It ships "
    "with Python on Windows and macOS. On Linux it is a separate package: "
    "apt install python3-tk, or the equivalent for your distribution."
)


def open_interface(config: Config) -> int:
    """Open the window, or say why there is none to open.

    The import is here rather than at the top of the module because it reaches
    tkinter, which ships with Python on Windows and macOS and is routinely a
    separate package on Linux. Absent, that is a sentence naming the package to
    install rather than a traceback, and nothing else in the program is
    affected by it.
    """
    try:
        from .window import run as open_window
    except ImportError:
        log.error("%s", MISSING_TOOLKIT)
        return 2
    return open_window(config)


def transcribe(paths: Sequence[Path], config: Config) -> int:
    """Transcribe files named on the command line, reporting what was written."""
    missing = [path for path in paths if not path.is_file()]
    if missing:
        for path in missing:
            log.error("%s is not a file.", path)
        return 2

    try:
        result = transcribe_files(paths, config)
    except (OSError, ValueError) as error:
        log.error("Could not transcribe: %s: %s", error.__class__.__name__, error)
        return 1

    print(result.transcript_path)  # noqa: T201  this is the command's output
    log.info(
        "Wrote %s from %d file(s): %d segments, %d speakers.",
        result.transcript_path,
        len(paths),
        result.segment_count,
        result.speakers,
    )
    return 0


def recover(config: Config) -> int:
    """Transcribe every recording left behind by a process that did not finish.

    Reports rather than raises, per directory, because one unreadable manifest
    among several is not a reason to leave the rest where they are.
    """
    left = partial_recordings(config.output_dir)
    if not left:
        print(f"Nothing to recover in {config.output_dir}.")  # noqa: T201  this is the output
        return 0

    failed = 0
    for directory in left:
        found = read_spill(directory)
        if found is None:
            log.warning("%s holds no recording this version can read.", directory)
            failed += 1
            continue
        log.info(
            "Recovering %s from %s: %d segments.",
            found.channel,
            directory,
            len(found.segments),
        )
        try:
            result = recover_recording(found, config)
        except Exception:
            log.exception("Could not transcribe %s, so it is left where it is.", directory)
            failed += 1
            continue
        print(f"{directory} -> {result.transcript_path}")  # noqa: T201  this is the output
        for child in sorted(directory.glob("*")):
            child.unlink(missing_ok=True)
        directory.rmdir()

    return 1 if failed else 0


def prepare_voice() -> None:
    """Make py-cord ready to receive voice, before the bot connects.

    The command line and the window both start a bot, and both need the same
    repairs in the same order. The order is important, so it is in one place.
    """
    if not ensure_opus():
        log.warning(
            "libopus could not be loaded, so received audio cannot be decoded. "
            "Install it with brew install opus on macOS or libopus0 on Linux, "
            "or set %s to its path.",
            OPUS_PATH_VARIABLE,
        )

    # Before connecting. py-cord 2.8.1 loses received audio twice over, once on
    # a call that carries no encryption and once on every call that does, which
    # would otherwise produce a recording of silence. Applied only when that is
    # what the installed version actually does.
    apply_receive_repair()

    # Before the tolerance below, which wraps the method this replaces. The
    # other order would wrap the version being replaced, and the tolerance
    # would go with it.
    recover_decoded_audio()

    # py-cord drops every buffered packet but one at the first sign of a
    # sequence gap, which is most likely where a stream starts.
    recover_flushed_packets()

    # With reception repaired, what py-cord says about reception is out of date,
    # and the traceback its router prints at the end of a working recording
    # describes nothing that went wrong.
    quieten_stale_receive_warning()
    quieten_rtcp_reports()
    tolerate_double_stop()

    # Before connecting. Without a certificate list that exists on this
    # machine, logging in fails at the TLS handshake with an error about a
    # missing local issuer, which says nothing about the real cause.
    certificate_bundle()


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the stenos command."""
    parser = argparse.ArgumentParser(
        prog="stenos",
        description=(
            "Record each participant of a Discord voice channel separately and "
            "produce a timestamped, speaker attributed transcript locally."
        ),
    )
    parser.add_argument("--version", action="version", version=f"stenos {__version__}")
    parser.add_argument(
        "--check",
        action="store_true",
        help="report the resolved configuration and exit without connecting",
    )
    parser.add_argument(
        "--interface",
        action="store_true",
        help="open the window instead of connecting to Discord",
    )
    parser.add_argument(
        "--transcribe",
        nargs="+",
        metavar="FILE",
        type=Path,
        help="transcribe audio files instead of connecting, one file per speaker",
    )
    parser.add_argument(
        "--recover",
        action="store_true",
        help="transcribe recordings left behind by a process that did not finish",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="logging verbosity (default: INFO)",
    )
    parser.add_argument(
        "--log-format",
        default="text",
        choices=["text", "json"],
        help="text for a person, json for a program that reads the log (default: text)",
    )
    args = parser.parse_args(argv)

    configure_logging(args.log_level, args.log_format)

    # Only the bot and --check need a token. The other modes do not connect.
    offline = bool(args.interface or args.transcribe or args.recover)
    try:
        config = load_config(require_token=not offline)
    except ConfigError as error:
        parser.exit(2, f"configuration error: {error}\n")

    if args.check:
        print(describe_environment(config))  # noqa: T201  the report is this command's output
        return 0

    if args.interface:
        return open_interface(config)

    if args.transcribe:
        return transcribe(args.transcribe, config)

    if args.recover:
        return recover(config)

    waiting = partial_recordings(config.output_dir)
    if waiting:
        # Nothing else would say so. A recording the last process did not
        # finish sits there being no transcript, and the operator's only clue
        # is a stop message that never arrived, hours ago.
        log.warning(
            "%d recording(s) in %s were never finished. Transcribe them with stenos --recover.",
            len(waiting),
            config.output_dir,
        )

    prepare_voice()
    build_bot(config).run(config.discord_token)
    return 0
