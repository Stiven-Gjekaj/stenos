# The contract

This page lists each part of Stenos that a person or a program can depend on.
From version 1.0.0, a minor release or a patch release does not remove or
change an item on this page.
A minor release can add an item.
Only a major release can remove or change an item.
[releasing.md](releasing.md) describes the versions.

`tests/test_contract.py` compares each table on this page with the code.
If the code changes an item, that test fails.

## Command line

| Option | Does |
| --- | --- |
| `--version` | Writes the version and stops. |
| `--check` | Writes the settings and the state of each part, with no connection. |
| `--interface` | Opens the window. |
| `--transcribe` | Transcribes audio files, one file for each speaker. |
| `--recover` | Transcribes the recordings that a crash left. |
| `--log-level` | `DEBUG`, `INFO`, `WARNING`, or `ERROR`. |
| `--log-format` | `text` or `json`. |

| Exit code | Meaning |
| --- | --- |
| `0` | The command did its work. |
| `1` | The command could not do all of its work. For example, Stenos could not recover one recording. |
| `2` | A setting or an argument is wrong, or a file is missing. |

## Slash commands

| Command |
| --- |
| `/record start` |
| `/record stop` |
| `/record status` |
| `/record optout` |
| `/record optin` |

## Settings

| Setting | Default |
| --- | --- |
| `DISCORD_TOKEN` | none, required to connect |
| `GUILD_ID` | not set |
| `WHISPER_BACKEND` | `auto` |
| `WHISPER_MODEL` | `small` |
| `LANGUAGE` | `auto` |
| `SEGMENT_GAP` | `0.4` |
| `MIN_SEGMENT` | `0.3` |
| `MAX_SEGMENT` | `30` |
| `MAX_BUFFER_MB` | `1024` |
| `MAX_DISK_MB` | `4096` |
| `DISCONNECT_GRACE` | `60` |
| `MAX_OUTAGE` | `900` |
| `EMPTY_TIMEOUT` | `300` |
| `OUTPUT_DIR` | `transcripts` |
| `KEEP_AUDIO` | `false` |
| `OUTPUT_FORMATS` | empty |
| `OPUS_LIBRARY_PATH` | not set |

A default can change in a minor release when the old default was wrong.
The changelog then says so.

## Files

All files go in `OUTPUT_DIR`.
`<stem>` is `stenos-<channel>-<time>`.
`<channel>` is the channel name, safe for all platforms.
`<time>` is the start of the recording in UTC, as `YYYYMMDDTHHMMSSZ`.
If the name is in use, the stem gets `-2`, `-3`, and so on.

| File | Contents |
| --- | --- |
| `<stem>.txt` | The transcript. One line for each segment: `[HH:MM:SS] Speaker: text`. UTF-8, line feeds. |
| `<stem>.json` | The sidecar. |
| `<stem>.srt` | SubRip subtitles, if `OUTPUT_FORMATS` has `srt`. |
| `<stem>.vtt` | WebVTT subtitles, if `OUTPUT_FORMATS` has `vtt`. |
| `<stem>.md` | Markdown, if `OUTPUT_FORMATS` has `md`. |
| `<stem>.zip` | The transcript in a zip file, when it is too large to attach. |
| `<stem>-<speaker>-<user id>.wav` | The audio of one speaker, if `KEEP_AUDIO` is on. 16 kHz mono. |
| `<stem>.partial/` | A recording that is on disk and is not transcribed yet. |
| `.stenos-optout.json` | The user IDs of the people who opted out. |

## The sidecar

The sidecar is a JSON object.
Its `version` is `1`.
A new key can come in a minor release.
A reader must ignore a key that it does not know.

| Key | Type | Contents |
| --- | --- | --- |
| `version` | number | The version of this format, `1`. |
| `channel` | text | The name of the channel. |
| `recorded_at` | text | The start of the recording, in ISO 8601. |
| `duration` | number | The length of the recording, in seconds. |
| `backend` | text | The transcription backend. |
| `model` | text | The Whisper model. |
| `speakers` | object | The name of each speaker, by user ID as text. |
| `segments` | list | One object for each segment, in the order of the call. |

Each segment has these keys:

| Key | Type | Contents |
| --- | --- | --- |
| `user_id` | number | The Discord user ID of the speaker. |
| `speaker` | text | The name of the speaker. |
| `start` | number | Seconds from the start of the recording. |
| `duration` | number | The length of the segment, in seconds. |
| `text` | text | What the model heard. |
| `suppressed` | text | Only when Stenos kept the text out of the transcript: the reason. |
| `no_speech` | number | Only when the backend gives it: the chance that the segment has no speech. |
| `logprob` | number | Only when the backend gives it: the average log probability of the text. |
