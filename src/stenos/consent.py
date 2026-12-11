"""The people who do not want Stenos to record them.

A person runs ``/record optout`` one time. After that, Stenos keeps no audio
of that person and writes no line for that person, in each recording on each
server, until the person runs ``/record optin``.

The list is a small JSON file in ``OUTPUT_DIR``. It holds user IDs only.
The sink asks it on each packet, from the receive thread, so each read and
each write holds a lock.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

__all__ = ["OPT_OUT_FILE", "OptOuts"]

log = logging.getLogger("stenos")

#: The name of the file in OUTPUT_DIR. The dot keeps it out of the library.
OPT_OUT_FILE = ".stenos-optout.json"


class OptOuts:
    """A set of user IDs, kept in a file so that it outlives a restart."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._ids = self._read()

    def _read(self) -> set[int]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return set()
        except (OSError, ValueError):
            # A damaged file must not record a person who opted out. The
            # caller cannot know who that was, so the log says so loudly.
            log.error("Could not read %s. Fix or remove it.", self.path, exc_info=True)
            return set()
        ids = payload.get("user_ids", []) if isinstance(payload, dict) else []
        return {int(item) for item in ids if str(item).isdigit()}

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps({"version": 1, "user_ids": sorted(self._ids)}, indent=2)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(body + "\n", encoding="utf-8", newline="\n")
        temporary.replace(self.path)

    def __contains__(self, user_id: object) -> bool:
        with self._lock:
            return user_id in self._ids

    def __len__(self) -> int:
        with self._lock:
            return len(self._ids)

    def add(self, user_id: int) -> bool:
        """Opt a person out. Returns False if the person was out already."""
        with self._lock:
            if user_id in self._ids:
                return False
            self._ids.add(user_id)
            self._write()
            return True

    def remove(self, user_id: int) -> bool:
        """Opt a person back in. Returns False if the person was not out."""
        with self._lock:
            if user_id not in self._ids:
                return False
            self._ids.discard(user_id)
            self._write()
            return True
