"""Tests for the JSON log format."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from stenos.logs import JsonFormatter


def record(message: str, *args: object, **extra: object) -> logging.LogRecord:
    item = logging.LogRecord("stenos", logging.INFO, __file__, 1, message, args, None)
    item.__dict__.update(extra)
    return item


def test_each_line_is_one_json_object_with_the_usual_fields() -> None:
    line = JsonFormatter().format(record("Wrote %s.", "a.txt"))

    payload = json.loads(line)
    assert "\n" not in line
    assert payload["level"] == "INFO"
    assert payload["logger"] == "stenos"
    assert payload["message"] == "Wrote a.txt."
    assert payload["time"].endswith("+00:00")


def test_the_extra_fields_of_a_call_are_in_the_object() -> None:
    line = JsonFormatter().format(
        record("Wrote it.", event="transcript_written", path=Path("out/a.txt"), lines=3)
    )

    payload = json.loads(line)
    assert payload["event"] == "transcript_written"
    assert payload["path"] == str(Path("out/a.txt"))
    assert payload["lines"] == 3


def test_an_exception_is_in_the_object() -> None:
    try:
        raise ValueError("bad frame")
    except ValueError:
        item = record("Failed.")
        item.exc_info = sys.exc_info()

    payload = json.loads(JsonFormatter().format(item))
    assert "ValueError: bad frame" in payload["exception"]


def test_the_command_line_writes_json_lines(tmp_path: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "stenos", "--log-format", "json", "--transcribe", "missing.wav"],
        cwd=tmp_path,
        env={**os.environ, "OUTPUT_DIR": str(tmp_path / "out")},
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 2
    lines = [json.loads(line) for line in completed.stderr.splitlines() if line.startswith("{")]
    assert any(
        line["level"] == "ERROR" and "missing.wav is not a file" in line["message"]
        for line in lines
    ), completed.stderr
