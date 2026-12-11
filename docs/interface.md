# The window

This page gives the design of the window, and the state of it in 0.3.0.
It answers [issue #10](https://github.com/Stiven-Gjekaj/stenos/issues/10).

---

## Tkinter, from the standard library

Stenos has four direct runtime dependencies.
Its executable already carries libopus and a Whisper backend.
A toolkit for the window would be the largest dependency, and the freezer
would need to know about its data files.

Tkinter adds no dependency.
It is in the standard library, PyInstaller packages it with no extra work, and
it runs on the three platforms of the release.

**Tkinter is not always present.**
Python has it only when Python was built with Tk.
On Linux, it is often a separate package.
Thus only `window.py` imports tkinter, and Stenos imports `window.py` only for
`--interface`.
Without tkinter, `--interface` gives the name of the package to install.
`--check` tells whether the window can open.
The executables have tkinter, and the release build checks this.

Tkinter looks old, and a library of transcripts takes more work than in a
browser.
That is the cost, and the owner accepts it.

## Only on this machine, with no port

Nothing leaves the machine.
That is the reason for the project.

A local web page was the obvious alternative, and it is refused.
A web page needs a port.
Other programs on the host can reach a port, and with a wrong setting, so can
the network.
Tkinter draws on the screen and opens no socket.

## The window starts the bot

The window runs the bot in its own process.
It does not attach to a bot that already runs.

To attach needs a control channel between two processes: a socket, a named
pipe, or a file that a process reads again and again.
A socket is the port that this design refuses.
A pipe with no authentication and a file that two processes share are worse.

When the window owns the bot, the live view reads the sessions directly.
Thus it cannot show a recording that the bot does not have.

A bot that a terminal started cannot attach to the window later.
That is acceptable: a server runs `stenos` under a service manager, and a
laptop runs the window.

## What it uses

The window is a view.
Each thing that it does is a function that takes values and returns values:

- `run_pipeline` transcribes and knows nothing about Discord.
- `transcribe_files` transcribes audio files.
- `recover` transcribes a recording that a crash left.
- `start_announced` joins a channel, announces the recording, and keeps it.
  `/record start` uses the same function.
- `stop_and_report` stops a recording and posts the result.
- `check_settings` and `update_env_file` check and save the settings.

`interface.py` calculates what the window shows, and draws nothing:

- `live_recordings` reads the sessions of the bot.
- `library` reads `OUTPUT_DIR` as a person reads that folder, with the
  `.partial` directories that a crash left.
- `voice_channels` lists the channels that the bot can see.

Thus the tests check each decision with no display.
A damaged sidecar gives a row with less information, not an error.
A `.partial` directory that this version cannot read still shows, because a
person must know about it.

## The window in 0.3.0

`stenos --interface` opens the window. It has a bar and five tabs.

- **The bar** shows the state of the bot and has a Connect button.
  `runner.py` runs the bot on its own thread with its own event loop. Tk stays
  on the main thread, as macOS requires. The window gives work to the bot
  with `BotRunner.submit`, and reads the result from a queue on the next
  refresh.
- **Record** lists each voice channel that the bot can see, from
  `voice_channels`. Start joins the channel with `start_announced`, the same
  path as `/record start`. The announcement goes to the text chat of the
  voice channel. The table shows each live recording, and Stop calls
  `stop_and_report`.
- **Transcripts** lists the library. A double click opens a transcript in the
  usual application of the platform. "Transcribe audio files" calls
  `transcribe_files` on a worker thread.
- **Unfinished** lists the recordings that a crash left, and the button below
  the tabs transcribes them.
- **Settings** has a field for each setting. Save checks the values with
  `check_settings`, which uses the same rules as `load_config`, and writes
  them to `.env` in the working directory with `update_env_file`. The
  comments in the file stay.

The window opens without a Discord token, so a person can enter the token in
the Settings tab. When a person closes the window during a recording, the
window asks first, then finishes each recording before it closes.

## What this design refuses

- A port of any kind, also on loopback.
- Control of a bot on a different machine.
  That needs a port, and Stenos has no authentication for it.
- A window that is the only way to do a task.
  The command line stays complete, because a server has no display.
