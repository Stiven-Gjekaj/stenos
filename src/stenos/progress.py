"""Reports of transcription progress, to the log and to the text channel."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from .transcribe import ProgressCallback

__all__ = ["PROGRESS_INTERVAL", "combine_progress", "discord_progress", "log_progress"]

log = logging.getLogger("stenos")


#: Shortest gap between two progress lines, in seconds.
PROGRESS_INTERVAL = 15.0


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
