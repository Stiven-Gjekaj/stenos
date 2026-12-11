# Troubleshooting

Start here:

```sh
stenos --check
```

This command does not connect to Discord.
It shows the backend, whether the backend can load, and whether libopus
loaded.
Most problems on this page show in its output.

```
stenos 1.0.0 (installation)
python           3.12.8 on Darwin arm64
backend          auto resolves to mlx
backend usable   True (installed)
model            small
language         auto
segment gap      0.4s
minimum segment  0.3s
maximum segment  30.0s
buffer limit     1024MB
disk limit       4096MB
disconnect grace 60s
max outage       900s
empty timeout    300s
output directory transcripts
keep audio       False
output formats   txt, json
opus loaded      True
encryption       davey 0.1.6, protocol 1
receive          py-cord 2.8.1, sink contract adapted to its rewritten receive path
receive repair   applied (py-cord discarded unencrypted audio and mishandled the packet extension)
decode repair    applied
handoff repair   applied
certificates     .venv/lib/python3.12/site-packages/certifi/cacert.pem
interface        available
```

The five lines from `encryption` to `handoff repair` give the state of the
voice transport, and the py-cord repairs that this installation needs.
`not needed` means that the installed py-cord does not have that fault.
It does not mean that the repair failed.

---

## The bot joins the channel but the transcript is empty

`/record stop` says "no audio was received".
It does not write an empty file.
Thus you can tell this problem from a call with no speech.

### Check that opus loaded

```
opus loaded      False
```

Voice receive cannot decode audio without libopus.
py-cord has its own copy for Windows only.

- **macOS:** `brew install opus`. Stenos looks in `/opt/homebrew/lib` and
  `/usr/local/lib`.
- **Linux:** `sudo apt install -y libopus0 libsodium23`, or the same packages
  for your distribution.
- **Other locations:** set `OPUS_LIBRARY_PATH` to the full path of the
  library, and check again.

A standalone executable has its own copy.
If it shows `False`, the download is damaged.
Compare it with `SHA256SUMS`.

### Then check the repairs

On 2 March 2026, Discord started to use DAVE, its end-to-end encryption, on
voice calls.
py-cord 2.8.1 loses received audio in four ways.
Stenos repairs each fault when it starts, if the installed py-cord has that
fault.
[limitations.md](limitations.md) describes the four faults.
`--check` shows the result:

```
encryption       davey 0.1.6, protocol 1
receive repair   applied (py-cord discarded unencrypted audio and mishandled the packet extension)
decode repair    applied
handoff repair   applied
```

If the encryption line says `unavailable (davey is not installed)`, Stenos
cannot decode encrypted audio.
Install the `voice` extra of py-cord.
`applied` and `not needed` are both correct.

A recording that captured nothing tells which of the two reasons applies.
The message in the channel is usually more specific than this page.

---

## Transcription fails or the backend is missing

```
backend usable   False (The mlx backend requires mlx-whisper, which is not installed...)
```

The message gives the command that fixes the problem.

| Backend | Install | Runs on |
| --- | --- | --- |
| `mlx` | `uv sync --extra mlx` | Apple Silicon only |
| `faster-whisper` | `uv sync --extra cuda` | All platforms, on the CPU when there is no GPU |

`mlx` does not work on a machine that is not Apple Silicon.
Set `WHISPER_BACKEND=auto`, or set `faster-whisper`.

`/record stop` reports a backend failure in the text channel.

---

## The first recording is much slower than the performance table

Stenos downloads the model weights on first use and keeps them in a cache.
Only the first call with a model waits for the download.

To download before a call, start a recording, stop it immediately, and let
the short transcription get the weights.

---

## The recording stopped by itself

Stenos tells the reason in the message that it posts.

**The voice connection was lost.**
The host lost its network, or a person removed the bot from the channel.
Stenos transcribes the audio that it has.
In both cases, Stenos first waits for `DISCONNECT_GRACE`.
At the time of the event, a reconnection looks the same as these two faults.

**The bot moved to a different channel.**
This ends the recording immediately.
A reconnection always goes back to the same channel.
If the recording continued, the speech of this call would be in a file with
the name of the other channel.

**The disk limit was reached.**
The recording held `MAX_DISK_MB` of audio, on disk and in memory together.
If the output directory has space, make the limit larger.
`MAX_BUFFER_MB` does not stop a recording.
It moves the audio to disk, and the call continues.

**Nobody was in the channel.**
The channel had no people in it for `EMPTY_TIMEOUT` seconds.
Bots do not count.
Set `EMPTY_TIMEOUT` to `0` to record an empty channel.

**The process received a stop signal.**
For example, a restart, `systemctl stop`, or Ctrl+C.
Stenos finishes the recording before it stops.
It transcribes, writes, and reports, and then the process stops.
This can take minutes.
A service manager that kills the process before this loses the recording.
Give it time:

```
TimeoutStopSec=1800
```

**The process died.**
Something killed the process, or the host lost power.
In this case there is no message.
A missing stop message is the sign.
The usual cause is a host that went to sleep.
[INSTALL.md](INSTALL.md#keep-the-host-awake) gives the power settings for
each platform.

---

## A recording was interrupted

A recording that grows larger than `MAX_BUFFER_MB` continues on disk, in a
`.partial` directory next to the transcripts.
Stenos removes the directory after it writes the transcript.
If the directory stays, the process stopped before the end.

You can still use the audio.
Transcribe it:

```sh
stenos --recover
```

This reads each `.partial` directory in `OUTPUT_DIR`.
It writes the same file that the call would write, with the same name and the
same speaker names.
It removes each directory after it writes the transcript.
Thus a second run does not transcribe the same recording again.

If it cannot read a directory, it reports the directory and leaves it.
Then the command exits with a code that is not zero.
One damaged recording does not stop the others.

Only a recording that moved to disk leaves a directory.
A recording that stayed in memory has nothing to recover.
A smaller `MAX_BUFFER_MB` gives more protection, but Stenos then writes to
disk during the call.

---

## The lines of a speaker are joined or cut in a strange way

`SEGMENT_GAP` (default 0.4 seconds) decides where a segment ends.

- **Many sentences on one long line:** make `SEGMENT_GAP` smaller.
- **One sentence on many lines:** make it larger.

This does not change the speaker of a line.
The speaker comes from the stream of the packet.

---

## Short replies are missing

`MIN_SEGMENT` (default 0.3 seconds) discards shorter segments before the
model.
Whisper invents lines from the sound of breath and keys.

If Stenos loses real answers of one word, make the value smaller.
Then expect some invented lines.
A value of `0` gives invented lines.

---

## A speaker has the name "Unknown"

Stenos keeps the name of each person who joins the channel during a
recording.
Before it transcribes, it looks up each speaker with no name: first in the
cache of the server, then with a request to Discord.
When all of these fail, it writes `Unknown (<user id>)`.

The user ID is in the `.json` sidecar.
You can find the person from it.

---

## The slash commands do not appear

Commands for all servers can take one hour to appear.
Set `GUILD_ID` to the ID of your server.
Then the commands appear immediately on that server.

Make sure that the invitation had the `bot` scope and the
`applications.commands` scope.
Without the second scope, there are no slash commands.
To add it later, invite the bot again.

---

## The transcript is not attached to the message

Stenos attaches the transcript when it is smaller than the upload limit of
the server.
The limit is 10 MiB on a server with no boost.
A larger transcript goes as a zip file.
If the zip file is also too large, the message gives the path of the
transcript on the host.

Stenos always writes the file to `OUTPUT_DIR`.

---

## Report a different problem

Open an issue with the output of `stenos --check`, the platform, and what you
expected.
See [SUPPORT.md](../SUPPORT.md).
