<div align="center">

<img src="docs/assets/banner.svg" alt="Stenos" width="100%">

### A Discord bot that records each voice in a call and transcribes the call on your machine

_One transcript, with a time and a speaker on each line. No audio leaves the machine._

[![Downloads](https://img.shields.io/github/downloads/ZeroWarnings/stenos/total?style=for-the-badge&label=downloads&labelColor=14151f&color=4f5bea&logo=github&logoColor=f4f5fa)](https://github.com/ZeroWarnings/stenos/releases)
![Python 3.11 to 3.13](https://img.shields.io/badge/python_3.11_to_3.13-4f5bea?style=for-the-badge&logo=python&logoColor=f4f5fa)
![macOS, Linux, Windows](https://img.shields.io/badge/macos_%C2%B7_linux_%C2%B7_windows-4f5bea?style=for-the-badge&logoColor=f4f5fa)
![Whisper on your machine](https://img.shields.io/badge/whisper_on_your_machine-22b8f5?style=for-the-badge&logoColor=14151f)
[![GPL-3.0 licence](https://img.shields.io/badge/gpl--3.0_licence-14151f?style=for-the-badge&logoColor=f4f5fa)](LICENSE)

<p align="center">
  <a href="https://github.com/ZeroWarnings/stenos/releases/latest"><img src="https://img.shields.io/github/v/release/ZeroWarnings/stenos?style=for-the-badge&color=7b6cf6&labelColor=14151f&label=release" alt="Download the newest release"/></a>
  <a href="https://github.com/ZeroWarnings/stenos/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/ZeroWarnings/stenos/ci.yml?branch=main&style=for-the-badge&label=ci&labelColor=14151f&color=4f5bea" alt="CI"/></a>
  <a href="https://github.com/ZeroWarnings/stenos/actions/workflows/compat.yml"><img src="https://img.shields.io/github/actions/workflow/status/ZeroWarnings/stenos/compat.yml?branch=main&style=for-the-badge&label=platforms&labelColor=14151f&color=4f5bea" alt="Platform checks"/></a>
</p>

<p align="center">
  <a href="#overview"><b>Overview</b></a> |
  <a href="#features"><b>Features</b></a> |
  <a href="#install"><b>Install</b></a> |
  <a href="#commands"><b>Commands</b></a> |
  <a href="#build"><b>Build</b></a> |
  <a href="PROGRESS.md"><b>Roadmap</b></a> |
  <a href="docs/decisions.md"><b>Decisions</b></a>
</p>

</div>

---

## Overview

Stenos joins a Discord voice channel and records each person on a separate
stream.
When the call ends, it transcribes each stream on your machine with Whisper.
Then it merges the streams into one transcript, in the order of the call.

```
[00:00:04] Alpha: right, so about the asset pipeline
[00:00:09] Bravo: which part broke
[00:00:12] Alpha: the exporter, it stopped writing normals on anything with a mirror modifier
[00:00:21] Bravo: since when
[00:01:02] Charlie: i can reproduce it on my machine if you want a second data point
[00:01:09] Alpha: please, and check whether it also drops tangents
```

A `.json` sidecar has each segment, its time and length, and the user ID of
the speaker.

**The speaker and the time are correct.**
Discord sends one stream for each speaker, so Stenos knows who spoke each line.
The sink that comes with py-cord joins the packets of one person into one
buffer, and loses the time of each line.
Stenos puts each packet on the media clock that the packet carries.
Thus a person who joins late, or who stays quiet for ten minutes, is at the
correct time in the transcript.

**The inference stays on your machine.**
Stenos uploads nothing and needs no API key.

**Apple Silicon is the main target.**
On an M-series Mac, Stenos uses `mlx-whisper` on the GPU.
Stenos transcribes after the call, because a fanless laptop gets too hot
during a long inference.

## Features

<table>
<tr>
<td width="50%" valign="top">

### Recording

- One stream for each person, so no guess about the speaker
- Each segment on the clock of its packets, so delays do not move it
- Segments cut at gaps in transmission, with no voice activity detector
- Names kept when people join, so a person who leaves early keeps a name
- Each start and stop announced in the text channel
- The nickname of the bot shows that it records
- `/record optout` for each person who does not want to be recorded
- A recording stops when the channel stays empty
- A recording that captured nothing tells you why
- A recording that grows too large moves to disk, and stops at a limit
- A lost connection ends the recording, and keeps what it captured
- A recording in progress finishes when the process stops
- Five faults in py-cord that lose audio, repaired

</td>
<td width="50%" valign="top">

### Transcription and output

- `mlx-whisper` on Apple Silicon, `faster-whisper` on CUDA and CPU
- The model loads one time for all segments
- Resampling with an anti-aliasing filter, in the same process
- Silence removed before the model can invent a line from it
- A `.txt` transcript and a `.json` sidecar with a version number
- SRT and WebVTT subtitles and Markdown, if you ask for them
- A large transcript sent as a zip file
- The audio kept if you ask, one WAV file for each speaker
- A window to see recordings, transcripts, and settings
- Transcription of audio files with no Discord connection
- UTF-8, line feeds, and safe file names on all platforms

</td>
</tr>
</table>

## Install

On macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/ZeroWarnings/stenos/main/scripts/install.sh | sh
```

On Windows, in PowerShell:

```powershell
irm https://raw.githubusercontent.com/ZeroWarnings/stenos/main/scripts/install.ps1 | iex
```

Or install from PyPI or Homebrew:

```sh
uv tool install "stenos[mlx]"            # Apple Silicon; use [cuda] on other platforms
brew install zerowarnings/tap/stenos    # Apple Silicon and Linux
```

The script compares the download with the published checksum.
There are executables for Linux on x86-64 and arm64, macOS on Apple Silicon,
and Windows on x86-64.

On Apple Silicon, install from source to use the `mlx` backend.
[docs/INSTALL.md](docs/INSTALL.md) tells how, and how to make the Discord bot.

Then:

```sh
cp .env.example .env      # set DISCORD_TOKEN
stenos --check            # show the settings, the backend, and libopus
stenos                    # start the bot
```

| Command line | Does |
| --- | --- |
| `stenos` | Starts the bot. |
| `stenos --check` | Shows the settings and the state of each part, with no connection. |
| `stenos --interface` | Opens the window. |
| `stenos --transcribe FILE...` | Transcribes audio files, one file for each speaker. Needs no Discord token. |
| `stenos --recover` | Transcribes a recording that a crash left. |

## Commands

| Command | Does |
| --- | --- |
| `/record start` | Joins your voice channel, starts to record, and tells the text channel. |
| `/record status` | Gives the time, the number of speakers, and the memory in use. |
| `/record stop` | Stops, transcribes, and posts the transcript. |
| `/record optout` | Stenos keeps no audio of you and writes no line for you, on each server, until you opt in. |
| `/record optin` | Stenos records you again. |

Stenos writes `stenos-<channel>-<time>.txt` in `OUTPUT_DIR`, which is
`transcripts/` by default.
It attaches the file to the message.
A file that is larger than the upload limit of the server goes as a zip file.
Set `OUTPUT_FORMATS` to also write SRT and WebVTT subtitles, or Markdown.
[docs/configuration.md](docs/configuration.md) describes each setting.

## Consent

The law about recording is different in each country.
Some laws need the consent of each person.
You must know which law applies to you.

Stenos always tells the channel when it records.
`/record start` and `/record stop` post messages that all people can see, and
Discord shows the bot in the voice channel.
If the bot cannot post the start message, it leaves the channel and does not
record.
While it records, its nickname ends with `[recording]`.
Each person can run `/record optout`.
Then Stenos keeps no audio of that person and writes no line for that person.
There is no silent recording mode, and there will be none.

## Build

```sh
uv sync --extra mlx       # or --extra cuda
uv run pytest
uv run ruff check .
uv run mypy src
```

No test opens a gateway, a voice connection, or a model.
[CONTRIBUTING.md](CONTRIBUTING.md) tells how to contribute, and
[docs/releasing.md](docs/releasing.md) tells how to make a release.

## Documentation

| Page | Contents |
| --- | --- |
| [Install](docs/INSTALL.md) | Platforms, the executable, a source install, the Discord bot, a host that stays awake |
| [Container](docs/docker.md) | The image, Compose, and the files of a container |
| [Configuration](docs/configuration.md) | Each setting and when to change it |
| [Architecture](docs/architecture.md) | How a call becomes a transcript |
| [Interface](docs/interface.md) | The design of the window |
| [Troubleshooting](docs/troubleshooting.md) | What to do when it does not work |
| [Known limitations](docs/limitations.md) | Encryption, and the faults in py-cord that Stenos repairs |
| [Performance](docs/performance.md) | The time to transcribe a call |
| [Live test](docs/live-test.md) | How to test a real call with many speakers |
| [Releasing](docs/releasing.md) | Versions and releases |
| [Changelog](CHANGELOG.md) | The changes in each version |

## Licence

Stenos is under the GPL-3.0-or-later licence.
Each copy and each fork must keep this licence and publish its source.
[LICENSE](LICENSE) has the full text, and [TERMS.md](TERMS.md) has the terms
of the project.
[PRIVACY.md](PRIVACY.md) tells what data Stenos reads, keeps, and sends.

<div align="center">
<sub>The name comes from the Greek <i>stenos</i>, the root of stenography: a word-for-word record of a meeting, with a speaker on each line.</sub>
</div>
