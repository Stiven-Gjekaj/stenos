"""Tests for the list of people who opted out."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from stenos.consent import OPT_OUT_FILE, OptOuts


def test_an_opt_out_outlives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / OPT_OUT_FILE
    assert OptOuts(path).add(11) is True

    again = OptOuts(path)

    assert 11 in again
    assert 12 not in again
    assert json.loads(path.read_text(encoding="utf-8")) == {"version": 1, "user_ids": [11]}


def test_an_opt_in_removes_the_person(tmp_path: Path) -> None:
    path = tmp_path / OPT_OUT_FILE
    store = OptOuts(path)
    store.add(11)

    assert store.remove(11) is True
    assert 11 not in OptOuts(path)


def test_a_second_opt_out_or_opt_in_says_that_nothing_changed(tmp_path: Path) -> None:
    store = OptOuts(tmp_path / OPT_OUT_FILE)

    assert store.remove(11) is False
    store.add(11)
    assert store.add(11) is False
    assert len(store) == 1


def test_no_file_means_nobody_opted_out(tmp_path: Path) -> None:
    assert len(OptOuts(tmp_path / "missing" / OPT_OUT_FILE)) == 0


def test_a_damaged_file_is_reported(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / OPT_OUT_FILE
    path.write_text("{not json", encoding="utf-8")

    with caplog.at_level(logging.ERROR, logger="stenos"):
        store = OptOuts(path)

    assert len(store) == 0
    assert any("Fix or remove it" in message for message in caplog.messages)
