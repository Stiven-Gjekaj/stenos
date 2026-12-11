# Architecture

This page tells how a call becomes a transcript, and why each stage works as
it does.

```
Discord voice  ->  sink.py  ->  audio.py  ->  transcribe.py  ->  transcript.py
   packets        segments      16 kHz mono      text            merged file
                     |______________|         |
                   the conversion runs        spill.py, only when a call
                   when the packets come,     holds more than it can keep
                   not after                  in memory
```

Each stage after the sink takes values and returns values.
It uses no network, and the tests run it offline.
Only `sink.py` and the command handlers in `bot.py` know about Discord.

---

## Files

| Stage | File | Purpose |
| --- | --- | --- |
| Receive | `sink.py` | Puts each packet on the media clock that it carries, and cuts segments at silence. Loads libopus. |
| Transport | `voice.py` | Reads the encryption state of a voice connection. |
| Transport | `upstream.py` | Repairs the faults in py-cord 2.8.1 that lose audio or stop a recording, when they are present. |
| Convert | `audio.py` | Converts audio to 16 kHz mono, and discards segments that are too short to hold speech. |
| Verify | `integrity.py` | Tells a recording that captured nothing from a call in which nobody spoke. |
| Transcribe | `transcribe.py` | The backend protocol, the mlx and faster-whisper backends, and the segment loop. |
| Output | `transcript.py` | Merges, sorts, and writes the transcript and its sidecar. |
| Output | `spill.py` | Keeps a large recording on disk, and reads back a recording that a crash left. |
| Interface | `interface.py` | Calculates what the window shows. It draws nothing. |
| Interface | `window.py` | Draws the window. Only this file imports tkinter. |
| Interface | `runner.py` | Runs the bot on its own thread and event loop, beside the window. |
| Commands | `bot.py` | The bot, the slash commands, the session state, and the command line. |
| Commands | `pipeline.py` | The offline pipeline: convert, transcribe, merge, and write one recording. |
| Commands | `progress.py` | The reports of transcription progress, to the log and to the channel. |
| Commands | `messages.py` | The text that Stenos posts, and the file that it attaches. |
| Consent | `consent.py` | The people who opted out, kept in a file. |
| Operations | `logs.py` | The JSON log format. |
| Operations | `benchmark.py` | Times each model on the same audio. |
| Settings | `config.py` | Reads and checks the settings, and selects the backend for the platform. |

```
src/stenos/      the program
tests/           unit tests
tests/compat/    platform checks
docs/            documentation
packaging/       the file that freezes a standalone executable
scripts/         installers that check the checksum
```

---

## 1. Receive, `sink.py`

Discord sends one stream for each person and decodes it to 48 kHz stereo
16-bit audio.
Thus the speaker of a packet is known: it is the person of the stream.
The time of the packet in the call is not known.

`TimestampedSink` is a subclass of the py-cord sink and replaces `write`.
It decides where each packet goes on the timeline.
The time of arrival is the wrong answer.
py-cord empties a jitter buffer into the sink and makes packets to fill gaps.
Thus a burst gives some seconds of audio in a fraction of a second.

Each packet carries the correct answer.
The RTP timestamp counts samples, so it moves with the audio and not with the
delivery.
Stenos uses it when it is present, from the first packet of each person,
because the count of each person starts at a different number.
The time of arrival still gives the start of each stream in the recording,
because it is the only clock that all streams share.
It also decides when the two clocks disagree by more than
`MAX_CLOCK_DISAGREEMENT`, because then the stream started again.

A segment closes when the media clock shows a gap longer than `SEGMENT_GAP`.
It also closes at `MAX_SEGMENT`.
Without that limit, one speaker who never stops keeps all of the call in one
segment.

- **No voice activity detector.**
  A Discord client sends audio only while a person speaks.
  Thus the gaps between packets are the silence.
- **A person who joins late is at the correct time.**
  The sink of py-cord joins the packets of one person into one buffer, and
  loses the time of each phrase.
  Stenos puts each packet on its own clock, so the merge is correct.

A worker thread reduces each closed segment.
To reduce thirty seconds of audio takes about seventy milliseconds, and a
packet comes every twenty.
On the router thread of py-cord, this would stop the receive each time a
person stops to speak.

The clock is an argument of the constructor.
The tests give it exact times and do not sleep.

---

## 2. Convert, `audio.py`

Whisper reads 16 kHz mono float32.
The conversion is exactly 3:1.
numpy does it in the same process, because a call of one hour has some
hundred segments, and a new process for each segment would take most of the
time.

The conversion has two parts, and each part runs as early as possible.
At the rate of arrival, a call uses 192,000 bytes for each second of speech.
`downmix` removes one channel when each packet comes.
It reads the buffer as little-endian int16 on each host, and discards a
partial frame at the end.
`downsample` reduces the sample rate when a segment cannot grow.
Then a call uses 32,000 bytes for each second of speech, a sixth.

The removal of a channel for each packet is exact, because the average of two
samples needs nothing else.
The reduction of the rate is not exact at an edge, so it waits until the
segment is complete.
`to_float32` scales the audio to `[-1, 1)` when a model reads it.

`resample` uses a low-pass filter, a Hamming windowed sinc, before it removes
samples.
Without the filter, a 20 kHz sound would move to 4 kHz, in the middle of the
speech.
A test measures the filter: a 440 Hz tone keeps its level, and a 20 kHz tone
falls by about 63 dB.

`prepare_segments` discards each segment that is shorter than `MIN_SEGMENT`.
Whisper invents text from near-silence, such as "Thank you." from the sound
of a breath.
Thus Stenos removes short segments before the model sees them.

If scipy is installed, Stenos uses it.
It is not a dependency, and the numpy path is the usual path.

---

## 3. Transcribe, `transcribe.py`

`TranscriptionBackend` is a protocol with one method.
Three classes use it:

| Backend | Where it runs | Notes |
| --- | --- | --- |
| `MLXBackend` | Apple Silicon | mlx-whisper keeps the model by the path of its repository, so a stable path keeps the weights in memory |
| `FasterWhisperBackend` | CUDA and CPU | Makes the model one time and keeps it |
| `MockBackend` | All platforms | Gives fixed text. It is in the package, so the tests can run the pipeline with no weights |

The model loads one time for all segments.
A new process for each segment would spend most of the time to start and to
load the model.

Stenos maps each model to its repository by name in a table, because the
names of the repositories do not follow one rule:
`whisper-small-mlx`, but `whisper-medium-mlx-fp32`.

`backend_status` only tries the import.
It does not make the model, so a check never downloads weights.

A backend returns text, and can also tell how sure it is.
`recognise` asks for the full answer, and uses the text only if the backend
cannot give more.
faster-whisper gives a no-speech probability and a confidence.
mlx-whisper does not give them through this interface.

When the two numbers are present, they decide whether a line is invented.
Stenos uses the same limits as the decoder of Whisper: a no-speech
probability above 0.6 and an average log probability below -1.0.
Both must be true.
An unsure transcription of real speech is a person who mumbles.
A sure transcription of quiet speech is a person who speaks quietly.

---

## 4. Merge and write, `transcript.py`

Stenos puts the segments of all speakers in one list, sorts them by time, and
writes them:

```
[00:04:12] Alpha: so about the asset pipeline
[00:04:19] Bravo: which part broke
```

The names come from a cache that Stenos fills during the recording.
A person can leave before the call ends, and then the server cannot give the
name.
`name_the_unnamed` looks up each speaker that the cache does not have.

Three decisions make the files the same on each platform.
The compatibility tests check each one.

- Stenos makes each file name safe on **each** platform, not only on Windows.
  Thus a transcript from Linux can go to Windows with no change.
  A reserved device name gets a prefix, not a suffix, because Windows reads
  the device from the part before the first dot: `NUL.txt` is the NUL device.
- The time uses the ISO 8601 **basic** form.
  The extended form has colons, which Windows does not accept in file names.
- Stenos opens each file with an explicit encoding and `newline="\n"`.
  Without this, Windows writes its own code page and changes the line endings.

`render_srt`, `render_vtt`, and `render_markdown` write the other formats.
`write_extra_formats` in `pipeline.py` writes the ones that `OUTPUT_FORMATS`
asks for.

`KEEP_AUDIO` adds one WAV file for each speaker, through `write_speaker_wav`.
Each file is on the timeline of the call, with silence in the gaps, so the
times in the sidecar point into it.
The file takes the stem of the transcript, because a stem that is in use has a
counter.

**A recording that fits in memory writes nothing while it runs.**
Stenos makes each file after the call ends.
The audio goes to disk one segment at a time, so one hour of audio is never in
memory two times.
A call that captured nothing writes nothing.
A call of one hour with four speakers writes about 220 KB in two files, or
461 MB in six files when Stenos keeps the audio.

---

## 5. Too large for memory, `spill.py`

A reduced segment uses 32,000 bytes for each second of speech, and stays in
memory until the transcription.
Thus a call holds about 115 MB for each hour of speech.
On a host with one gigabyte, that is too much.

After `MAX_BUFFER_MB`, each segment moves to disk when it closes, and Stenos
releases its memory.
Then only the open segments stay in memory, at most `MAX_SEGMENT` for each
speaker.
`MAX_DISK_MB` stops a recording, and it counts the memory and the disk
together.

- **Each reader goes through `Segment.snapshot`.**
  A segment on disk answers there too.
  Thus the transcription, the WAV writer, and the sidecar do not know where
  the audio is.
- **The reducer already visits each segment that cannot grow.**
  The move to disk occurs there, on the same worker thread, away from the
  router thread of py-cord.
- **Only closed segments move.**
  `extend` adds to the buffer that a move empties.
  A move of an open segment would lose the rest of the sentence.

A recording that starts to use the disk does not go back to memory.

### The files on disk

There is one file of samples for each speaker, and a manifest with one JSON
object on each line, in a `.partial` directory next to the transcripts.
Both choices are for a process that stops during the call:

- **The samples go to disk before the line that describes them.**
  A crash can leave only bytes that no line describes, and the recovery
  discards them.
- **One line for each record, not one document.**
  An addition to a JSON document writes all of it again.
  A torn last line costs one segment.

Stenos flushes each write and does not sync it.
A killed process loses nothing.
A host that loses power loses what the kernel did not write.
An fsync for each segment costs more than the limit that it removes.

Stenos removes the directory after it writes the transcript.
If the directory stays, `stenos --recover` reads it through the same pipeline
and writes the same files that the call would write.
For this, the manifest keeps the channel, the start time, and the names.

`build_sidecar` makes the sidecar, and `write_sidecar` writes it.
[contract.md](contract.md#the-sidecar) lists its keys.

---

## 6. Commands, `bot.py`

`run_pipeline`, in `pipeline.py`, is a function that takes a sink, a cache of
names, and the settings.
It is separate from the command handlers.
Thus the tests run all of it offline, and the bot runs it on a worker thread
with `asyncio.to_thread`.
A block of the event loop for minutes would stop the heartbeat of the gateway
and drop the connection.

`/record start` and `/record stop` post messages that all people can see.
There is no silent recording mode.
`start_announced` posts the announcement before it keeps the recording.
If the bot cannot post in a channel, it does not record that channel.
While it records, `show_recording` adds `[recording]` to the nickname of the
bot.
`/record optout` adds a person to `OptOuts`, and the sink keeps no audio of
that person.

A recording that received no packets says so.
It does not give an empty transcript.
A failed transcription says so too.

Five things end a recording, and only one of them is the stop command.
The others are the disk limit, a lost connection, an empty channel, and a
stop signal.
`finish_recording` does the same work for each of them.
Thus each one gives the same transcript and the same message.
Only the first sentence is different.
With no interaction to answer, the message goes to the channel where the
recording started.

A watchdog loop checks the limits every `BUFFER_CHECK_SECONDS`.

A lost connection is harder to find.
When the network is lost, the gateway is lost too, so no event comes.
When an event comes, it is not clear: py-cord removes the bot from the
channel before each reconnection, so a recovery and a kick look the same.
Thus the watchdog reads the state of the voice connection and waits for
`DISCONNECT_GRACE`.
`on_voice_state_update` only starts that clock earlier.

A move to a different channel ends the recording immediately.
A reconnection always goes back to the same channel, so a move is real.

---

## The window

[interface.md](interface.md) gives the design and the state of the window.
`runner.py` runs the bot on a second thread, so that Tk can have the main
thread.
The window uses the same functions as the commands.

---

## Add a backend

1. Write a class with `transcribe(audio, language) -> str` and a `name`
   attribute.
2. Add an import helper that raises `BackendUnavailableError` with an install
   instruction, as `_load_mlx_whisper` does.
3. Change `resolve_backend` in `config.py` if a platform must select it
   automatically.
4. Add the dependency as an optional extra in `pyproject.toml`, not as a core
   dependency.
   CI must not download model weights.
