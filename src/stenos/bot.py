"""Discord bot commands and the offline pipeline that turns a recording into files."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import platform
import signal
import time
from collections.abc import Iterable, Sequence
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
    read_speaker_wav,
    segments_from_audio,
)
from .config import Config, ConfigError, certificate_bundle, load_config
from .consent import OPT_OUT_FILE, OptOuts
from .integrity import check_recording
from .logs import configure_logging
from .messages import (
    announcement,
    deliverable,
    describe_result,
    format_duration,
    recording_nickname,
)
from .pipeline import RecordingResult, run_pipeline, sink_of
from .progress import combine_progress, discord_progress, log_progress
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
    backend_status,
    load_backend,
)
from .transcript import (
    speaker_from_filename,
    transcript_stem,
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
    "RecordingError",
    "RecordingSession",
    "StenosBot",
    "build_bot",
    "build_parser",
    "describe_environment",
    "finish_recording",
    "main",
    "name_the_unnamed",
    "output_state",
    "prepare_voice",
    "recover",
    "register_commands",
    "transcribe_files",
]


#: How often the bot checks each recording against the buffer limit, the
#: connection, and the empty channel. A runaway recording stops within a few
#: seconds of audio, and the check costs almost nothing.
BUFFER_CHECK_SECONDS = 15.0

log = logging.getLogger("stenos")


class RecordingError(RuntimeError):
    """A recording could not start. The message tells the person why.

    The slash command sends the message as its answer, and the window shows
    it on the screen.
    """


@dataclass
class RecordingSession:
    """State held for one guild while a recording is in progress."""

    guild_id: int
    channel_id: int
    channel_name: str
    text_channel: Any
    voice_client: Any
    sink: TimestampedSink
    #: Gives the upload limit for the transcript. The session keeps it, so a
    #: recording that stops itself has the same limit as one that a person stops.
    guild: Any = None
    names: dict[int, str] = field(default_factory=dict)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_monotonic: float = field(default_factory=time.perf_counter)
    #: When the bot first saw the voice connection down, or None while it is up.
    #: A reconnect shows as disconnected until it succeeds. Thus the time since
    #: this value decides, not the value alone.
    disconnected_since: float | None = None
    #: When the connection first went down, also while py-cord tries to
    #: reconnect. The field above counts only while no reconnect is in progress.
    #: Two fields let the two limits measure different times, and let the
    #: message tell which limit ended the recording.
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
        """Keep the display name of a participant.

        The bot keeps names during the recording. A participant can leave before
        the call ends, and then the guild cannot give the name.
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
        # The connection check is first. A recording that receives nothing
        # cannot reach the buffer limit.
        #
        # Each check has its own guard, and no exception goes out. A
        # discord.ext task that raises stops its loop until the process ends.
        # Each later recording then has no limit and no disconnect check. A
        # check that fails writes one line to the log and runs again later.
        for check in (self.enforce_connection, self.enforce_buffer_limit, self.enforce_empty):
            try:
                await check()
            except Exception:
                log.exception(
                    "A recording check failed, and will run again shortly",
                    extra={"event": "check_failed", "check": check.__name__},
                )

    def watch_for_shutdown(self) -> bool:
        """Catch a stop signal, so the bot can finish each recording first.

        py-cord connects both signals to the stop of the event loop. That stop
        cancels each task, also the close that finishes a recording. This
        function connects the signals after py-cord does, and the later
        connection replaces the earlier one.

        Windows has no signal handlers on an event loop. There, Ctrl+C raises
        into the loop and gets to close in a different way. Windows has no
        SIGTERM.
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
        """Start the close on the loop one time, for all signals.

        Without this, a second signal during a transcription starts a second
        close, and the recording is transcribed two times.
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
        """Return the sessions that hold more audio than the limit.

        This function removes them from the register.
        """
        return self._deregister(
            [session for session in list(self.sessions.values()) if self._past_ceiling(session)]
        )

    def _deregister(self, sessions: list[RecordingSession]) -> list[RecordingSession]:
        """Remove each session from the register, and return the same list.

        A check that ends a recording calls this before it ends it. Thus two
        checks that overlap cannot end the same recording twice.
        """
        for session in sessions:
            self.sessions.pop(session.guild_id, None)
        return sessions

    def ceiling(self, session: RecordingSession) -> tuple[float, str]:
        """Return the limit for this recording, and the name of its setting.

        A recording that can spill to disk has the disk limit. A recording that
        cannot spill has the memory limit.
        """
        if session.sink.spills:
            return self.config.max_disk_mb, "MAX_DISK_MB"
        return self.config.max_buffer_mb, "MAX_BUFFER_MB"

    def _past_ceiling(self, session: RecordingSession) -> bool:
        limit, _setting = self.ceiling(session)
        if limit <= 0:
            return False
        # Count the memory and the disk. A recording that spilled has most of
        # its audio on disk.
        return session.sink.total_bytes > int(limit * 1_000_000)

    def connection_lost(self, session: RecordingSession) -> bool:
        """Tell if the voice client of a session says that it is not connected.

        A guard reads the value. If a new py-cord renames or removes
        ``is_connected``, each recording would show as dropped, and the next
        check would end all of them.
        """
        probe = getattr(session.voice_client, "is_connected", None)
        if not callable(probe):
            return False
        try:
            return not bool(probe())
        except Exception:
            return False

    def reconnecting(self, session: RecordingSession) -> bool:
        """Tell if py-cord is reconnecting the voice connection now.

        py-cord moves a voice connection through a handshake, from
        ``disconnected`` to ``connected``. ``is_connected`` is true only at the
        end. A state between the two ends is a reconnect in progress. The bot
        waits for it and does not end the call.

        The guard is the same as in ``connection_lost``. If a new py-cord
        renames the state, this returns False, and the grace ends the recording
        as before.
        """
        state = getattr(getattr(session.voice_client, "_connection", None), "state", None)
        name = getattr(state, "name", None)
        if not isinstance(name, str):
            return False
        return name not in {"disconnected", "connected"}

    async def stranded(self) -> list[RecordingSession]:
        """Return the sessions whose voice connection is down longer than the grace.

        When the network goes down, the gateway goes down too. Thus no voice
        state update comes, and only the connection itself shows the problem.
        py-cord reconnects without help and shows as disconnected during each
        attempt. Thus the time that the connection is down ends a recording,
        not the first check that sees it down.

        This function removes the sessions from the register, as
        ``over_budget`` does.
        """
        grace = self.config.disconnect_grace
        ceiling = self.config.max_outage
        if grace <= 0 and ceiling <= 0:
            return []

        now = time.perf_counter()
        lost = []
        for session in list(self.sessions.values()):
            if not self.connection_lost(session):
                # Clear both values. The time of this outage must not count
                # toward the next outage.
                away = session.outage_since
                session.disconnected_since = None
                session.outage_since = None
                if away is not None:
                    await self.report_recovery(session, now - away)
                continue

            if session.outage_since is None:
                session.outage_since = now
            if ceiling > 0 and now - session.outage_since >= ceiling:
                # py-cord had enough time. Without this limit, a host whose
                # network does not come back keeps a recording that receives
                # nothing.
                lost.append(session)
                continue

            if self.reconnecting(session):
                # A reconnect is in progress, so the grace does not count yet.
                # Clear it, so a reconnect that fails gets the full grace on
                # the next try.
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

        return self._deregister(lost)

    def outage_limit(self, session: RecordingSession) -> tuple[float, str]:
        """Return the limit that ended this recording, and the name of its setting.

        This function reads the clocks. The caller runs in the same tick as
        ``stranded``, and the two limits cannot both expire in that tick.
        """
        ceiling = self.config.max_outage
        since = session.outage_since
        if ceiling > 0 and since is not None and time.perf_counter() - since >= ceiling:
            return ceiling, "MAX_OUTAGE"
        return self.config.disconnect_grace, "DISCONNECT_GRACE"

    async def report_recovery(self, session: RecordingSession, away: float) -> None:
        """Tell the channel that a recording continued through an outage.

        The transcript has silence where the connection was down. A reader
        cannot tell that silence from a quiet room without this message. The
        message goes to the channel where the recording started, because no
        interaction asked for it.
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
        """Return how many people are in the recorded channel, or None.

        Bots do not count, and this bot does not count. Guards read the values.
        If a new py-cord moves ``channel``, the channel must not look empty and
        stop each recording.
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
        """Return the sessions whose channel is empty for ``EMPTY_TIMEOUT``.

        Issue #16. A person can leave and come back, so one empty check does
        not stop a recording. This function removes the sessions from the
        register, as ``stranded`` does.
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
        return self._deregister(empty)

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
        """Stop the recording in a guild and return the result.

        Returns None when nothing records, so the caller can write its own
        message.

        The session leaves the register before the transcription starts.
        Transcription takes minutes. Without this, a second stop during that
        time finds the session and transcribes the call two times.

        The return value is the message, the attachment, and the result of
        ``finish_recording``. A caller that needs the transcript path gets it
        from the result.
        """
        session = self.sessions.pop(guild_id, None)
        if session is None:
            return None
        return await finish_recording(self, session)

    async def stop_and_report(
        self, guild_id: int
    ) -> tuple[str, Any, RecordingResult | None] | None:
        """Stop the recording in a guild and send the result to its text channel.

        The window uses this. It has no interaction to answer, so the result
        goes to the channel where the recording started. Returns None when
        nothing records in the guild.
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
        """Finish a recording that nobody stopped, and send the result.

        No interaction asked for it, so the message goes to the channel where
        the recording started. The send has a guard: that channel can be gone,
        and a failed send must not lose a transcript that is on disk.
        """
        message, attachment, _result = await finish_recording(
            self, session, stopped=stopped, closing=closing
        )
        await _reply(session.text_channel, message, attachment)

    async def enforce_buffer_limit(self) -> None:
        """End each recording that is larger than the limit, and tell why.

        A recording that fills all the memory of the host stops the full call.
        This function stops it first. The audio up to that point is written,
        and the message names the setting.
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
        """End each live recording, one at a time, and report each.

        This function removes each session from the register before it ends
        it. Thus a check that runs at the same time cannot end it again.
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
        """Finish each live recording, then disconnect.

        A recording is in memory until it is transcribed. A process that stops
        during a recording loses the full call. A service manager restarts the
        host, so this path is usual.

        Transcription can take minutes, and this function keeps the process
        alive for that time. A service manager that kills the process can still
        lose a recording. Thus the operation notes ask for a long stop timeout.
        """
        if self._watch_recordings.is_running():
            self._watch_recordings.cancel()

        await self.finish_all(
            stopped="Recording stopped because the bot is shutting down",
            closing="Everything captured up to that point was transcribed.",
        )
        await super().close()

    def is_self(self, member: Any) -> bool:
        """Tell if a member is this bot and not a participant."""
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
        """Join a voice channel and start to record it.

        The slash command and the window both use this function. It does the
        work, and the caller does the checks and writes the answer.

        This function returns the session and does not register it. The
        recording is not announced yet, and a recording that cannot be announced
        does not start. ``keep_recording`` registers the session after the
        announcement. ``abandon_recording`` undoes this function.

        Raises ``RecordingError`` with a message for the person. The bot is
        disconnected before the error, so a failure leaves nothing.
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

        # py-cord 2.8 does not tell a sink its client. The line that did is a
        # comment in its reader. The opus decoder asserts on the client at the
        # first packet, and the router thread stops.
        sink.init(voice_client)

        # Without this, one bad frame stops the router thread and the
        # recording.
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
        """Register an announced recording, so a person can stop it."""
        self.sessions[session.guild_id] = session

    async def abandon_recording(self, session: RecordingSession) -> None:
        """Undo a recording that started and must not continue.

        The bot uses this when the announcement fails. A recording that nobody
        knows about must not continue.
        """
        with contextlib.suppress(Exception):
            session.voice_client.stop_recording()
        session.sink.cleanup()
        with contextlib.suppress(Exception):
            await session.voice_client.disconnect()

    async def on_voice_state_update(self, member: Any, before: Any, after: Any) -> None:
        """Keep the members of a recorded channel, and see when the bot leaves it."""
        session = self.sessions.get(getattr(member.guild, "id", 0))
        if session is None:
            return

        if self.is_self(member):
            await self.left_the_channel(session, after)
            return

        if getattr(after.channel, "id", None) == session.channel_id:
            session.remember(member)

    async def left_the_channel(self, session: RecordingSession, after: Any) -> None:
        """Handle a change to the voice state of the bot during a recording.

        A move to a different channel ends the recording immediately. The
        transcript has the name of the first channel, and audio from a second
        channel must not go into it. A reconnect joins the same channel again,
        so a different channel is always a real move.

        When the bot leaves the channel fully, the recording does not end
        immediately. A py-cord reconnect removes the bot from the channel first,
        and that looks the same as a kick. Thus this starts the disconnect clock,
        and the grace decides. A kicked recording waits for the grace, and a
        reconnect keeps its recording.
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

        # Remove the session from the register here. Discord sends a voice
        # state update more than one time, and each one would transcribe it.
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
    """Stop, transcribe, and write one recording.

    The stop command and each limit use this function. Thus each recording
    gives the same transcript and the same message.

    Returns the message, the attachment or None, and the result. The result
    is None when there is no result: the recording has no audio, the backend
    does not load, or the transcription fails.

    This function does not raise. The caller usually answers a deferred
    command, and an exception would leave that answer pending.
    """
    try:
        session.voice_client.stop_recording()
    except Exception as error:
        log.warning("Stopping the recording failed: %s", error)
    session.sink.cleanup()
    await bot.hide_recording(session)

    # Read this before the disconnect. The state goes away after it, and the
    # state tells why a recording has no audio.
    dave = dave_state(session.voice_client)
    with contextlib.suppress(Exception):
        await session.voice_client.disconnect()

    # Without this, a speaker that the cache does not know is "Unknown" in
    # the transcript.
    await name_the_unnamed(bot, session)

    # Check this before the backend loads. A recording with no audio must
    # not wait for a model.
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
        failed = f"{stopped}, but transcription failed: {error.__class__.__name__}: {error}"
        return failed, None, None

    # Log this before the send. The send can fail, and then only the log tells
    # where the transcript is.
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
    # Take the count and set it to zero. All recordings share the counter, so
    # the next recording must not report these frames.
    skipped = take_skipped_frames()

    # Log the count and do not send it. A recovered packet is audio that the
    # repair kept, and the person need not do anything.
    recovered = take_recovered_frames()
    if recovered:
        log.info(
            "Recovered %d packets a jitter buffer flush would have discarded.",
            recovered,
            extra={"event": "packets_recovered", "packets": recovered},
        )
    if skipped:
        # Tell the cause of a gap, so it does not look like a pause.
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

        # Defer before the connect. A join takes some seconds, and an
        # interaction token expires after three seconds.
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
            # A limit, a lost connection, or a shutdown stopped it after the
            # check above. That path sends its own message.
            await _reply(ctx.followup, "The recording had already stopped.", None)
            return
        message, attachment, _result = finished

        if not await _reply(ctx.followup, message, attachment):
            # A deferred interaction expires after fifteen minutes. One hour
            # of call on a CPU backend takes longer to transcribe. The
            # transcript is on disk, so send the message to the channel where
            # the recording started.
            log.warning("The stop interaction expired, so the result went to the channel.")
            await _reply(session.text_channel, message, attachment)

    @group.command(name="status", description="Report the state of the current recording")
    async def record_status(ctx: discord.ApplicationContext) -> None:
        session = bot.sessions.get(getattr(ctx, "guild_id", 0))
        if session is None:
            await ctx.respond("No recording is in progress.", ephemeral=True)
            return

        # Show the encryption state only when no packet came yet. When audio
        # comes, the state is not necessary.
        note = ""
        if session.sink.packet_count == 0:
            dave = dave_state(session.voice_client)
            if not dave.receives_audio:
                note = f" No audio has arrived yet: {dave.summary}."

        # Show the audio in memory and the limit.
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


def _on_recording_finished(exception: BaseException | None = None) -> None:
    """Log an error from the receive loop.

    This is not a coroutine. py-cord calls it from the router thread and
    does not await it. A coroutine would never run, and the error would be
    lost.
    """
    if exception is not None:
        log.error("Recording ended with an error: %s", exception)


async def _reply(destination: Any, message: str, attachment: Any) -> bool:
    """Send a result. Return True if it arrived, and do not raise.

    Do not send ``file=None``. The Discord helper reads an attribute of the
    file, so None raises.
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


def build_bot(config: Config) -> StenosBot:
    """Construct a bot with the record commands registered."""
    bot = StenosBot(config)
    guild_ids = [config.guild_id] if config.guild_id is not None else None
    register_commands(bot, guild_ids)
    return bot


def _repaired(applied: bool) -> str:
    """Return the text for a repair that reports only if it was necessary."""
    return "applied" if applied else "not needed"


def _limit(value: float, unit: str) -> str:
    """Return the text for a limit, or "none" when the limit is zero."""
    return f"{value:g}{unit}" if value > 0 else "none"


def open_storage(config: Config, channel_name: str, started_at: datetime) -> SpillWriter | None:
    """Return the place where the audio of this recording spills to disk.

    The sink gets it at the start. Thus the manifest has the channel and the
    start of the call. Nothing goes on disk until audio spills.

    A limit of zero keeps the full call in memory, so this returns None.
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
    """Tell if Stenos can write a transcript to this directory.

    This function writes a test file, because the answer depends on the
    file system and on the user. Stenos writes the transcript one time, at
    the end of the call. A directory that refuses it loses the recording.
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


def interface_state() -> str:
    """Tell if this Python can open the window, and if not, why."""
    try:
        import tkinter  # noqa: F401  the import is the check
    except ImportError:
        return "unavailable (no tkinter in this Python)"
    return "available"


def describe_environment(config: Config) -> str:
    """Report the configuration and the state of each part, with no connection.

    The report applies each repair that it reports. The command stops
    immediately after the report.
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
        f"interface        {interface_state()}",
    ]
    return "\n".join(lines)


def recover_recording(found: SpilledRecording, config: Config) -> RecordingResult:
    """Transcribe a recording that its process did not finish.

    This function reads the audio into segments and sends them through the
    same pipeline as a live recording. Thus the transcript has the same
    name and the same form. The manifest has the names of the speakers.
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
    """Transcribe audio files as one recording.

    Each file has the audio of one participant, in the form that
    ``KEEP_AUDIO`` writes. Each file has silence in the gaps, so a split on
    the silence puts each part of speech at its time. The files then merge
    into one transcript.

    A file whose name has no user ID becomes a speaker with the file name.
    """
    segments: list[Segment] = []
    names: dict[int, str] = {}
    for index, path in enumerate(paths):
        found = speaker_from_filename(path.stem)
        # A negative ID is never a Discord ID.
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


#: The message when tkinter is not installed. It is not in window.py, because
#: that module imports tkinter. It is not in interface.py, because that module
#: imports this module.
MISSING_TOOLKIT = (
    "The interface needs tkinter, which this Python was built without. It ships "
    "with Python on Windows and macOS. On Linux it is a separate package: "
    "apt install python3-tk, or the equivalent for your distribution."
)


def open_interface(config: Config) -> int:
    """Open the window, or tell why it cannot open.

    The import is here and not at the top, because it imports tkinter. On
    Linux, tkinter is often a separate package. When it is missing, the log
    names the package, and the other commands continue to operate.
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
    """Transcribe each recording that a process did not finish.

    Each directory reports its own failure. One bad manifest does not stop
    the other recordings.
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

    # Do this before the connect. py-cord 2.8.1 loses received audio, both
    # with encryption and without it. The repair applies only when the
    # installed version has the fault.
    apply_receive_repair()

    # Do this before the tolerance below. The tolerance wraps the method that
    # this replaces.
    recover_decoded_audio()

    # At the first sequence gap, py-cord drops all buffered packets but one.
    recover_flushed_packets()

    # After the repair, the py-cord warnings about reception are not true.
    quieten_stale_receive_warning()
    quieten_rtcp_reports()
    tolerate_double_stop()

    # Do this before the connect. Without a certificate list on this machine,
    # the TLS handshake fails with an error that does not tell the cause.
    certificate_bundle()


def build_parser() -> argparse.ArgumentParser:
    """The command line of stenos. docs/contract.md lists each option."""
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the stenos command."""
    parser = build_parser()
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
        # Nothing else tells the operator about these recordings.
        log.warning(
            "%d recording(s) in %s were never finished. Transcribe them with stenos --recover.",
            len(waiting),
            config.output_dir,
        )

    prepare_voice()
    build_bot(config).run(config.discord_token)
    return 0
