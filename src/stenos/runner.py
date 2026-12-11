"""Run the bot on a second thread, so that the window can use the main thread.

Tk must run on the main thread on macOS, and its loop does not stop.
The bot needs an asyncio loop that also does not stop.
Thus the bot gets a thread and an event loop of its own.

The window never calls the bot directly.
It gives a coroutine to ``BotRunner.submit``, which runs the coroutine on the
loop of the bot and returns a ``concurrent.futures.Future``.
The window reads the result when the future is done.

Nothing here imports tkinter or discord, so the tests run with neither.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

__all__ = ["BotRunner", "RunnerError"]

log = logging.getLogger("stenos")

T = TypeVar("T")


class RunnerError(RuntimeError):
    """The bot is not running, so it cannot do the work."""


class BotRunner:
    """Owns one bot, its event loop, and the thread that runs them."""

    def __init__(self, factory: Callable[[], Any], token: str) -> None:
        self._factory = factory
        self._token = token
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started = threading.Event()
        self.bot: Any = None
        #: The exception that stopped the bot, or None.
        self.error: BaseException | None = None

    @property
    def running(self) -> bool:
        """Whether the thread of the bot is alive."""
        return self._thread is not None and self._thread.is_alive()

    @property
    def ready(self) -> bool:
        """Whether the bot is logged in and can join a channel."""
        probe = getattr(self.bot, "is_ready", None)
        return self.running and callable(probe) and bool(probe())

    def start(self, timeout: float = 10.0) -> None:
        """Start the thread, and wait until the bot and its loop exist."""
        if self.running:
            return
        self.error = None
        self._started.clear()
        self._thread = threading.Thread(target=self._run, name="stenos-bot", daemon=True)
        self._thread.start()
        if not self._started.wait(timeout):
            raise RunnerError("The bot did not start in time.")

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            self.bot = self._factory()
        except BaseException as error:
            self.error = error
            self._started.set()
            loop.close()
            return
        self._started.set()
        try:
            loop.run_until_complete(self.bot.start(self._token))
        except BaseException as error:
            # The window shows this. A wrong token is the usual cause.
            log.exception("The bot stopped with an error")
            self.error = error
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    def submit(self, work: Callable[[Any], Awaitable[T]]) -> concurrent.futures.Future[T]:
        """Run ``work(bot)`` on the loop of the bot, from any thread."""
        loop = self._loop
        if not self.running or loop is None or loop.is_closed():
            raise RunnerError("The bot is not running.")
        coroutine = work(self.bot)
        return asyncio.run_coroutine_threadsafe(_awaited(coroutine), loop)

    def stop(self, timeout: float = 1800.0) -> None:
        """Close the bot and wait for its thread.

        ``close`` finishes each recording before it disconnects, and the
        transcription can take minutes. Thus the default wait is long.
        """
        if not self.running:
            return
        try:
            self.submit(lambda bot: bot.close()).result(timeout)
        except (RunnerError, concurrent.futures.TimeoutError):
            log.warning("The bot did not close in time.")
        if self._thread is not None:
            self._thread.join(timeout)


async def _awaited(awaitable: Awaitable[T]) -> T:
    """Make a coroutine of any awaitable, as run_coroutine_threadsafe needs."""
    return await awaitable
