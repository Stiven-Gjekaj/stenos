"""The window, which draws what ``interface.py`` calculates.

This file is thin on purpose. ``interface.py`` makes each decision about what
to show, and the tests check those decisions without a display. This file
arranges the widgets and refreshes them. A fault here is a fault of layout,
not a wrong answer.

Only this module imports tkinter, so ``import stenos`` never needs it.
Tkinter comes with Python on Windows and macOS. On Linux it is often a
separate package, and the caller reports that instead of a crash.

The bot runs on its own thread with ``BotRunner``. Tk runs on the main thread.
Tk is not safe to call from another thread, so work that ends on another
thread puts a message in a queue, and the refresh on the main thread reads it.
"""

from __future__ import annotations

import concurrent.futures
import os
import platform
import queue
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import __version__
from .config import Config, ConfigError, update_env_file
from .interface import (
    SETTING_FIELDS,
    ChannelChoice,
    Library,
    check_settings,
    find_channel,
    library,
    live_recordings,
    open_command,
    setting_values,
    voice_channels,
)
from .runner import BotRunner, RunnerError

__all__ = ["Window", "run"]

#: How often the window reads the bot and the output directory again, in
#: milliseconds. A person does not watch for a change to the second.
REFRESH_MS = 1000


class Window:
    """The main window, with one tab for each thing that it shows."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.runner: BotRunner | None = None
        self.root = tk.Tk()
        self.root.title(f"Stenos {__version__}")
        self.root.minsize(760, 460)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        # Messages from work on other threads. Only the refresh reads them.
        self._finished: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._choices: list[ChannelChoice] = []
        self._closing = False

        self._bot_bar()
        tabs = ttk.Notebook(self.root)
        tabs.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._record_tab(tabs)
        self._transcripts_tab(tabs)
        self.unfinished_rows = self._table(tabs, "Unfinished", ("Recording", "Held"))
        self._settings_tab(tabs)

        self.status = ttk.Label(self.root, text="", anchor="w")
        self.status.pack(fill="x", padx=8, pady=(0, 8))

        self.recover_button = ttk.Button(
            self.root, text="Transcribe unfinished recordings", command=self.recover
        )
        self.recover_button.pack(padx=8, pady=(0, 8))

        self.refresh()

    # The bot.

    def _bot_bar(self) -> None:
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", padx=8, pady=8)
        self.bot_state = ttk.Label(bar, text="", anchor="w")
        self.bot_state.pack(side="left", fill="x", expand=True)
        self.connect_button = ttk.Button(bar, text="Connect", command=self.toggle_bot)
        self.connect_button.pack(side="right")

    def toggle_bot(self) -> None:
        """Connect the bot, or disconnect it."""
        if self.runner is not None and self.runner.running:
            self._stop_bot()
            return
        if not self.config.discord_token:
            self._say("Set the Discord token in the Settings tab, then connect.")
            return

        from .bot import build_bot, prepare_voice

        prepare_voice()
        config = self.config
        self.runner = BotRunner(lambda: build_bot(config), config.discord_token)
        try:
            self.runner.start()
        except RunnerError as error:
            self._say(str(error))

    def _stop_bot(self) -> None:
        """Disconnect on a worker thread, because it finishes each recording."""
        runner = self.runner
        if runner is None:
            return
        self.connect_button.state(["disabled"])
        self._say("Disconnecting. Each recording is transcribed first.")

        def stop() -> None:
            runner.stop()
            self._finished.put("Disconnected.")

        threading.Thread(target=stop, name="stenos-disconnect", daemon=True).start()

    def _bot_text(self) -> str:
        runner = self.runner
        if runner is None or (not runner.running and runner.error is None):
            return "Bot: not connected"
        if runner.error is not None and not runner.running:
            error = runner.error
            return f"Bot: stopped ({error.__class__.__name__}: {error})"
        if not runner.ready:
            return "Bot: connecting..."
        return f"Bot: connected as {runner.bot.user}"

    # The Record tab.

    def _record_tab(self, tabs: ttk.Notebook) -> None:
        frame = ttk.Frame(tabs)
        tabs.add(frame, text="Record")

        pick = ttk.Frame(frame)
        pick.pack(fill="x", pady=(8, 4))
        ttk.Label(pick, text="Voice channel").pack(side="left", padx=(6, 6))
        self.channel_box = ttk.Combobox(pick, state="readonly", width=60)
        self.channel_box.pack(side="left", fill="x", expand=True)
        self.start_button = ttk.Button(pick, text="Start recording", command=self.start_recording)
        self.start_button.pack(side="left", padx=6)

        columns = ("Channel", "State", "Time", "Speakers", "Memory")
        self.live_rows = ttk.Treeview(frame, columns=columns, show="headings", height=6)
        for column in columns:
            self.live_rows.heading(column, text=column)
            self.live_rows.column(column, anchor="w", width=140)
        self.live_rows.pack(fill="both", expand=True, pady=4)

        self.stop_button = ttk.Button(
            frame, text="Stop the selected recording", command=self.stop_recording
        )
        self.stop_button.pack(pady=(0, 6))

    def start_recording(self) -> None:
        runner = self.runner
        index = self.channel_box.current()
        if runner is None or not runner.ready or index < 0 or index >= len(self._choices):
            self._say("Connect the bot and select a voice channel first.")
            return
        choice = self._choices[index]
        channel = find_channel(runner.bot, choice)
        if channel is None:
            self._say(f"{choice.channel} is not available any more.")
            return

        # The voice channel has its own text chat, and the announcement goes
        # there, where the people in the call can see it.
        guild = getattr(channel, "guild", None)
        self._run_on_bot(
            lambda bot: bot.start_announced(channel, text_channel=channel, guild=guild),
            started=f"Joining {choice.channel}...",
            done=lambda _session: f"Recording {choice.channel}.",
        )

    def stop_recording(self) -> None:
        selected = self.live_rows.selection()
        if self.runner is None or not selected:
            self._say("Select a recording to stop.")
            return
        guild_id = int(selected[0])
        self._run_on_bot(
            lambda bot: bot.stop_and_report(guild_id),
            started="Stopping and transcribing. This can take some minutes...",
            done=lambda finished: finished[0] if finished else "Nothing was recording.",
        )

    def _run_on_bot(self, work: Any, *, started: str, done: Any) -> None:
        """Run work on the loop of the bot, and show the result when it ends."""
        runner = self.runner
        if runner is None:
            return
        try:
            future = runner.submit(work)
        except RunnerError as error:
            self._say(str(error))
            return
        self._say(started)

        def report(result: concurrent.futures.Future[Any]) -> None:
            try:
                self._finished.put(str(done(result.result())))
            except Exception as error:
                self._finished.put(str(error) or error.__class__.__name__)

        future.add_done_callback(report)

    # The tables.

    def _table(self, tabs: ttk.Notebook, title: str, columns: tuple[str, ...]) -> ttk.Treeview:
        frame = ttk.Frame(tabs)
        tabs.add(frame, text=title)
        table = ttk.Treeview(frame, columns=columns, show="headings")
        for column in columns:
            table.heading(column, text=column)
            table.column(column, anchor="w", width=240)
        table.pack(fill="both", expand=True)
        return table

    def _transcripts_tab(self, tabs: ttk.Notebook) -> None:
        frame = ttk.Frame(tabs)
        tabs.add(frame, text="Transcripts")
        columns = ("Recording", "Length", "Speakers")
        self.library_rows = ttk.Treeview(frame, columns=columns, show="headings")
        for column in columns:
            self.library_rows.heading(column, text=column)
            self.library_rows.column(column, anchor="w", width=240)
        self.library_rows.pack(fill="both", expand=True)
        self.library_rows.bind("<Double-1>", lambda _event: self.open_transcript())

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=6)
        ttk.Button(buttons, text="Open", command=self.open_transcript).pack(side="left", padx=6)
        ttk.Button(buttons, text="Open the folder", command=self.open_folder).pack(side="left")
        ttk.Button(buttons, text="Transcribe audio files...", command=self.transcribe_files).pack(
            side="right", padx=6
        )

    def open_transcript(self) -> None:
        selected = self.library_rows.selection()
        if not selected:
            self._say("Select a transcript to open.")
            return
        self._open(Path(selected[0]))

    def open_folder(self) -> None:
        self.config.output_dir.mkdir(parents=True, exist_ok=True)
        self._open(self.config.output_dir)

    def _open(self, path: Path) -> None:
        command = open_command(path, platform.system())
        try:
            if command is None:
                os.startfile(path)  # type: ignore[attr-defined]  # only on Windows
            else:
                subprocess.Popen(command)
        except OSError as error:
            self._say(f"Could not open {path}: {error}")

    def transcribe_files(self) -> None:
        """Ask for audio files, and transcribe them on a worker thread."""
        names = filedialog.askopenfilenames(
            title="Audio files, one for each speaker",
            filetypes=[("WAV audio", "*.wav"), ("All files", "*")],
        )
        if not names:
            return
        paths = [Path(name) for name in names]
        self._say(f"Transcribing {len(paths)} file(s). This can take some minutes...")

        def work() -> None:
            from .bot import transcribe_files

            try:
                result = transcribe_files(paths, self.config)
            except Exception as error:
                self._finished.put(f"Could not transcribe: {error.__class__.__name__}: {error}")
                return
            self._finished.put(f"Wrote {result.transcript_path}.")

        threading.Thread(target=work, name="stenos-transcribe", daemon=True).start()

    def _settings_tab(self, tabs: ttk.Notebook) -> None:
        """A field for each setting, and a button that saves them to .env."""
        frame = ttk.Frame(tabs)
        tabs.add(frame, text="Settings")
        values = setting_values(self.config)
        self.setting_fields: dict[str, tk.StringVar] = {}
        for row, (key, label) in enumerate(SETTING_FIELDS):
            ttk.Label(frame, text=label, anchor="w").grid(row=row, column=0, sticky="w", padx=6)
            field = tk.StringVar(value=values[key])
            entry = ttk.Entry(frame, textvariable=field, width=56)
            if key == "DISCORD_TOKEN":
                entry.configure(show="*")
            entry.grid(row=row, column=1, sticky="we", padx=6, pady=1)
            self.setting_fields[key] = field
        frame.columnconfigure(1, weight=1)
        ttk.Button(frame, text="Save to .env", command=self.save_settings).grid(
            row=len(SETTING_FIELDS), column=1, sticky="e", padx=6, pady=8
        )

    def save_settings(self) -> None:
        """Check the fields, then write them to the .env file of this folder.

        A wrong value is refused before anything is written, with the same
        message that Stenos gives at start.
        """
        values = {key: field.get().strip() for key, field in self.setting_fields.items()}
        try:
            config = check_settings(values)
        except ConfigError as error:
            self._say(f"Not saved: {error}")
            return
        target = Path.cwd() / ".env"
        try:
            update_env_file(target, values)
        except OSError as error:
            self._say(f"Could not write {target}: {error}")
            return
        self.config = config
        connected = self.runner is not None and self.runner.running
        self._say(
            f"Saved to {target}."
            + (" Disconnect and connect again to use the new settings." if connected else "")
        )

    # The refresh.

    def refresh(self) -> None:
        """Read the bot and the output directory again, and draw the result."""
        if self._closing:
            return
        self._drain()
        self.bot_state.configure(text=self._bot_text())
        running = self.runner is not None and self.runner.running
        self.connect_button.configure(text="Disconnect" if running else "Connect")
        if not running:
            self.connect_button.state(["!disabled"])
        self._refresh_channels()
        self._refresh_live()

        found = library(self.config.output_dir)
        self._fill(
            self.library_rows,
            _library_rows(found),
            ids=[str(item.transcript) for item in found.transcripts],
        )
        self._fill(self.unfinished_rows, _unfinished_rows(found))
        self.recover_button.state(["!disabled"] if found.unfinished else ["disabled"])
        self.root.after(REFRESH_MS, self.refresh)

    def _refresh_channels(self) -> None:
        runner = self.runner
        choices = voice_channels(runner.bot) if runner is not None and runner.ready else []
        if choices == self._choices:
            return
        current = self.channel_box.get()
        self._choices = choices
        labels = [choice.label for choice in choices]
        self.channel_box.configure(values=labels)
        if current not in labels:
            self.channel_box.set(labels[0] if labels else "")

    def _refresh_live(self) -> None:
        runner = self.runner
        live = live_recordings(runner.bot) if runner is not None and runner.ready else []
        selected = self.live_rows.selection()
        self.live_rows.delete(*self.live_rows.get_children())
        for item in live:
            state = "recording" if item.connected else "connection down"
            if item.spilling:
                state += ", on disk"
            self.live_rows.insert(
                "",
                "end",
                iid=str(item.guild_id),
                values=(item.channel, state, item.running_for, item.speakers, item.held),
            )
        keep = [iid for iid in selected if self.live_rows.exists(iid)]
        if keep:
            self.live_rows.selection_set(keep)

    def _drain(self) -> None:
        """Show each message that work on another thread finished with."""
        while True:
            try:
                message = self._finished.get_nowait()
            except queue.Empty:
                return
            self._say(message)

    def _say(self, message: str) -> None:
        self.status.configure(text=message)

    def _fill(
        self, table: ttk.Treeview, rows: list[tuple[str, ...]], ids: list[str] | None = None
    ) -> None:
        selected = table.selection()
        table.delete(*table.get_children())
        for index, row in enumerate(rows):
            if ids is None:
                table.insert("", "end", values=row)
            else:
                table.insert("", "end", iid=ids[index], values=row)
        keep = [iid for iid in selected if table.exists(iid)]
        if keep:
            table.selection_set(keep)

    # Recovery.

    def recover(self) -> None:
        """Transcribe each unfinished recording, on a worker thread.

        Transcription takes minutes. On the drawing thread it would freeze the
        window for all of that time, and a frozen window looks like a crash.
        """
        self.recover_button.state(["disabled"])
        self._say("Transcribing unfinished recordings...")
        threading.Thread(target=self._recover, name="stenos-recover", daemon=True).start()

    def _recover(self) -> None:
        from .bot import recover

        try:
            code = recover(self.config)
        except Exception as error:
            self._finished.put(f"Recovery failed: {error.__class__.__name__}: {error}")
            return
        self._finished.put(
            "Recovered what could be read." if code == 0 else "Some recordings could not be read."
        )

    # Closing.

    def close(self) -> None:
        """Close the window. Finish each recording first, if there are any."""
        runner = self.runner
        if runner is None or not runner.running:
            self.root.destroy()
            return
        busy = runner.ready and bool(live_recordings(runner.bot))
        question = "Recordings are in progress. Stop them, transcribe them, and close?"
        if busy and not messagebox.askokcancel("Stenos", question):
            return
        self._closing = True
        self._say("Closing. Each recording is transcribed first.")

        def stop() -> None:
            runner.stop()
            self.root.after(0, self.root.destroy)

        threading.Thread(target=stop, name="stenos-close", daemon=True).start()

    def run(self) -> int:
        self.root.mainloop()
        return 0


def _library_rows(found: Library) -> list[tuple[str, ...]]:
    return [
        (item.title, _length(item.duration), ", ".join(item.speakers) or "nobody named")
        for item in found.transcripts
    ]


def _unfinished_rows(found: Library) -> list[tuple[str, ...]]:
    return [(item.summary, str(item.directory.name)) for item in found.unfinished]


def _length(duration: float) -> str:
    from .bot import format_duration

    return format_duration(duration)


def run(config: Config) -> int:
    """Open the window and stay in it until a person closes it."""
    return Window(config).run()
