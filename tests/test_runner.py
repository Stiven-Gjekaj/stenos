"""Tests for the thread that runs the bot beside the window."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from stenos.runner import BotRunner, RunnerError


class FakeBot:
    """Starts, waits until a close, and reports the thread that ran it."""

    def __init__(self, *, fail_with: BaseException | None = None) -> None:
        self.token: str | None = None
        self.closed = False
        self.fail_with = fail_with
        self.loop_thread: str | None = None
        self._stop: asyncio.Event | None = None

    def is_ready(self) -> bool:
        return self._stop is not None and not self.closed

    async def start(self, token: str) -> None:
        self.token = token
        self.loop_thread = threading.current_thread().name
        if self.fail_with is not None:
            raise self.fail_with
        self._stop = asyncio.Event()
        await self._stop.wait()

    async def close(self) -> None:
        self.closed = True
        if self._stop is not None:
            self._stop.set()

    async def name_of_this_thread(self) -> str:
        return threading.current_thread().name


def wait_until(condition: Any, timeout: float = 2.0) -> None:
    done = threading.Event()
    for _ in range(int(timeout / 0.01)):
        if condition():
            return
        done.wait(0.01)
    raise AssertionError("the condition did not become true")


def test_the_bot_runs_on_its_own_thread_with_the_token() -> None:
    bot = FakeBot()
    runner = BotRunner(lambda: bot, "secret")

    runner.start()
    wait_until(lambda: runner.ready)

    assert runner.running
    assert bot.token == "secret"
    assert bot.loop_thread == "stenos-bot"
    runner.stop(timeout=2)


def test_work_runs_on_the_loop_of_the_bot() -> None:
    runner = BotRunner(FakeBot, "secret")
    runner.start()
    wait_until(lambda: runner.ready)

    future = runner.submit(lambda bot: bot.name_of_this_thread())

    assert future.result(timeout=2) == "stenos-bot"
    runner.stop(timeout=2)


def test_stop_closes_the_bot_and_ends_the_thread() -> None:
    bot = FakeBot()
    runner = BotRunner(lambda: bot, "secret")
    runner.start()
    wait_until(lambda: runner.ready)

    runner.stop(timeout=2)

    assert bot.closed
    assert not runner.running


def test_work_for_a_bot_that_is_not_running_is_refused() -> None:
    runner = BotRunner(FakeBot, "secret")

    with pytest.raises(RunnerError):
        runner.submit(lambda bot: bot.name_of_this_thread())


def test_an_error_at_login_is_kept_for_the_window() -> None:
    runner = BotRunner(lambda: FakeBot(fail_with=RuntimeError("Improper token")), "wrong")

    runner.start()
    wait_until(lambda: not runner.running)

    assert isinstance(runner.error, RuntimeError)
    assert not runner.ready


def test_an_error_while_the_bot_is_made_is_kept() -> None:
    def broken() -> FakeBot:
        raise ValueError("no intents")

    runner = BotRunner(broken, "secret")
    runner.start()
    wait_until(lambda: not runner.running)

    assert isinstance(runner.error, ValueError)


def test_a_second_start_while_running_does_nothing() -> None:
    made: list[FakeBot] = []

    def factory() -> FakeBot:
        made.append(FakeBot())
        return made[-1]

    runner = BotRunner(factory, "secret")
    runner.start()
    wait_until(lambda: runner.ready)
    runner.start()

    assert len(made) == 1
    runner.stop(timeout=2)
