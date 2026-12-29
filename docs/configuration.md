# Configuration

This page describes each setting that Stenos reads, what it does, and when to
change it.
Copy `.env.example` to `.env` in the working directory and edit it.
You can also set the variables in the environment.

Stenos checks each value when it starts.
If a value is not correct, Stenos stops and names the setting.

---

## Discord

### `DISCORD_TOKEN`

**Required.** The token of the bot, from the Discord developer portal.

There is no default.
`stenos --help`, `stenos --version`, `stenos --interface`,
`stenos --transcribe`, and `stenos --recover` work without a token.
The bot and `stenos --check` need it.

### `GUILD_ID`

*Default: not set.*

When you set it, the slash commands register on that one server and appear
immediately.
When you do not set it, they register on all servers.
That can take up to one hour.
Set it while you develop.

---

## Transcription

### `WHISPER_BACKEND`

*Default: `auto`.*

One of `mlx`, `faster-whisper`, or `auto`.
`auto` selects `mlx` on Apple Silicon and `faster-whisper` on all other
platforms.
A standalone executable selects the backend that it contains.

If the backend is not installed, Stenos tells you how to install it.
Check before a call:

```sh
stenos --check
```

Stenos accepts underscores and capital letters, so `faster_whisper` and `MLX`
both work.

### `WHISPER_MODEL`

*Default: `small`.*

One of `tiny`, `base`, `small`, `medium`, `large-v3`, or the `.en` form of the
first three.
You can also give the path of a Hugging Face repository.
Stenos gives the path to the backend with no change.
Use this for a quantised model from the community.

`small` is the default.
After `small`, the accuracy on conversation increases slowly.
[performance.md](performance.md) gives the time for each size.

### `LANGUAGE`

*Default: `auto`.*

An ISO 639-1 code such as `en` or `sq`.
With `auto`, the model finds the language of each segment.

If you know the language, set it.
Then the transcription is faster and more accurate, because a short segment
gives the detection little to work with.

Some Linux desktops set `LANGUAGE` in the environment to a value such as
`en_US:en`, for the language of menus and messages.
Stenos ignores a value of that shape in the environment and uses the value in
`.env`, or `auto` if `.env` has none.
A value of that shape in `.env` itself stops Stenos at the start, with an
error that names `LANGUAGE`.

---

## Segmentation

### `SEGMENT_GAP`

*Default: `0.4` seconds.*

When a speaker stops for longer than this, the current segment closes.
The next packet starts a new segment.

Discord sends audio only while a person speaks, so this gap separates the
phrases.
A larger value joins sentences with a short pause into one segment.
A smaller value cuts one sentence into many segments.
The default is correct for conversation.

A gap of exactly `SEGMENT_GAP` stays in the current segment.

### `MIN_SEGMENT`

*Default: `0.3` seconds.*

Stenos discards a segment that is shorter than this, before transcription.

Whisper invents text from near-silence, for example "Thank you." from the
sound of a breath.
Make this value smaller only if Stenos loses real answers of one word.
Then expect some invented lines.

### `MAX_SEGMENT`

*Default: `30` seconds.*

At this length, a segment closes, also when the speaker does not stop.

There are two reasons:

- A speaker who never stops for longer than `SEGMENT_GAP` keeps all of the
  call in one segment.
  Then nothing limits the memory for that segment.
- A Whisper encoder reads 30 seconds at a time.
  The backend cuts a longer segment anyway, at a point that you do not choose,
  with no time for each part.
  When Stenos cuts the segment, each part gets its own time.

A cut can occur in the middle of a sentence.
The cut in the backend has the same problem.

### `MAX_BUFFER_MB`

*Default: `1024` megabytes. `0` removes the limit.*

When the audio in memory gets to this size, the recording continues on disk.

One second of speech uses about 32,000 bytes, for all speakers together.
Thus the default is about nine hours.
Below the limit, Stenos writes nothing until the call ends.
Above the limit, Stenos moves each segment to `OUTPUT_DIR` when the segment
closes, and releases the memory.
The call continues.

Before 0.2.3, this limit stopped the recording.
Now [`MAX_DISK_MB`](#max_disk_mb) stops a recording, and this limit only
decides where the audio is.
If you used a small value to stop long calls, put that value in
`MAX_DISK_MB`.

Make the value smaller on a small host, such as a Raspberry Pi with one
gigabyte of memory.
Set it to `0` to keep all of the call in memory.

### `MAX_DISK_MB`

*Default: `4096` megabytes. `0` removes the limit.*

When the audio gets to this size, the recording stops.
Stenos transcribes the audio that it has and tells the text channel.
The size includes the audio on disk and the audio in memory.

The default is about 35 hours of speech.
It prevents a full disk on a small host.
It does not limit a usual call.

Set it to `0` only if a full disk is better for you than a call that stops.

Audio on disk is in a `.partial` directory next to the transcripts.
Stenos removes the directory after it writes the transcript.
If a `.partial` directory stays, the process stopped during the call.
See [`--recover`](troubleshooting.md#a-recording-was-interrupted).

### `DISCONNECT_GRACE`

*Default: `60` seconds. `0` waits forever.*

When the voice connection is lost for this time, the recording stops.
Stenos transcribes the audio that it has and tells the text channel.

When the network is lost, the gateway is lost too.
Thus no event tells Stenos about the disconnection.
Stenos reads the state of the voice connection.
py-cord tries to connect again, and the state is "disconnected" during the
attempt.
Its connect timeout is 30 seconds.
Thus this value must be longer than that.

A move to a different channel is not the same.
It ends the recording immediately.
A removal from the channel waits like a lost network, because py-cord removes
the bot from the channel before each reconnection.
Stenos cannot tell the two events apart.

If you set this to `0`, a recording also continues after a person removes the
bot.

### `MAX_OUTAGE`

*Default: `900` seconds. `0` removes the limit.*

The longest time that a recording waits while py-cord tries to connect again.

`DISCONNECT_GRACE` starts when py-cord stops its attempts.
`MAX_OUTAGE` starts when the connection goes down, and limits a reconnection
that never succeeds.
Without it, a host with no network keeps a recording open while py-cord tries
again and again.
Fifteen minutes is longer than the restart of a router.

Set it to `0` to wait while py-cord tries.

### `EMPTY_TIMEOUT`

*Default: `300` seconds. `0` waits forever.*

When nobody is in the channel for this time, the recording stops.
Stenos transcribes the audio that it has and tells the text channel.
Bots do not count as people.

A person can leave and come back.
Thus one empty check does not stop the recording.
Before 1.0.0, the bot recorded an empty channel until a person ran
`/record stop`.

---

## Output

### `OUTPUT_DIR`

*Default: `transcripts`.*

Stenos writes the `.txt` transcript and its `.json` sidecar here.
It makes the directory if the directory does not exist.

A relative path starts at the working directory.
Give an absolute path to a service.
Stenos expands a `~` at the start.

### `KEEP_AUDIO`

*Default: `false`.*

Stenos writes the audio to `OUTPUT_DIR` next to the transcript, one WAV file
for each speaker, with the name `<stem>-<speaker>-<user id>.wav`.

Each file is on the timeline of the call, with silence between the segments
of that speaker.
Thus a time in the transcript is the same time in the file.
You can check a line against its audio, compare two models on the same
recording, and listen to find a wrong speaker.

The audio is 16 kHz mono.
Each speaker uses about 115 MB for one hour of call.
Stenos writes the audio after the transcript.
If it cannot write the audio, the transcript stays.

Stenos accepts `true`, `1`, `yes`, `on`, and the opposites, with any case.

### `OUTPUT_FORMATS`

*Default: empty.*

Extra formats to write next to the `.txt` transcript and the `.json`
sidecar, separated by commas.
Stenos always writes `.txt` and `.json`.

| Format | File | Use |
| --- | --- | --- |
| `srt` | `.srt` | SubRip subtitles, for a video player or an editor |
| `vtt` | `.vtt` | WebVTT subtitles with a voice tag for each speaker, for a web page |
| `md` | `.md` | Markdown, for notes and wikis |

A subtitle starts at the time of the line and stays for the length of its
audio, at least one second.

---

## Runtime

### `OPUS_LIBRARY_PATH`

*Default: not set.*

The full path to libopus, when the usual search does not find it.

Stenos looks in the Homebrew directories on macOS, the usual system paths on
Linux, and its own files in a standalone executable.
Use this setting for a different location.
`stenos --check` tells whether libopus loaded.

---

## File names

Stenos writes `stenos-<channel>-<time>.txt` and a `.json` sidecar with the same
name, in `OUTPUT_DIR`.

Stenos makes the channel name safe on all platforms.
A channel with the name `voice: general <main>` gives
`stenos-voice-general-main-20260801T161443Z.txt`.
