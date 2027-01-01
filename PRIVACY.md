# Privacy policy

Date: 2027-01-01

Stenos is a program that a person runs on their own machine. The Stenos
project operates no server. The project gets no audio, no transcript, no
account data, and no usage data from your copy.

In this page, "the operator" is the person who runs the bot.

## What Stenos reads

Stenos reads this data from Discord:

- The audio of each person in the voice channel, from `/record start` until
  the recording stops. Stenos keeps no audio of a person who ran
  `/record optout`.
- The user ID and the name of each speaker.
- The names of the server and the channel, and who is in the voice channel.

Stenos also reads the bot token that the operator writes in the settings. It
uses the token only to connect to Discord.

## What Stenos keeps

Stenos writes files only on the machine of the operator, in `OUTPUT_DIR`:

| File | Contents | When |
| --- | --- | --- |
| `.txt` transcript | The time, the name of the speaker, and the words | For each recording |
| `.json` sidecar | The same, with the channel and the user IDs | For each recording |
| `.srt`, `.vtt`, `.md` | The transcript in a different format | Only if `OUTPUT_FORMATS` names it |
| `.wav` audio | One file for each speaker | Only if `KEEP_AUDIO` is on |
| `.partial` directory | The audio of a long recording in progress | Until the transcript is ready. It stays after a crash, for `--recover` |
| `.stenos-optout.json` | The user IDs of the people who opted out | Until each person opts in |

Without `KEEP_AUDIO`, Stenos does not keep the audio after it writes the
transcript.
The files are not encrypted.
Stenos does not delete a transcript. The operator decides how long to keep
each file, and deletes it.

## What goes to other services

- **Discord.** The bot works through Discord. It posts its messages there,
  and it attaches the transcript to a message in the server. A large
  transcript goes as a zip file. Each person who can read that channel can
  read the transcript. The
  [privacy policy of Discord](https://discord.com/privacy) applies to that
  data.
- **Hugging Face.** Stenos downloads the speech model from Hugging Face. The
  request shows the IP address of the machine, as each download does. It holds
  no audio and no transcript. The
  [privacy policy of Hugging Face](https://huggingface.co/privacy) applies.

The transcription runs on the machine of the operator. Stenos sends no audio
to another service for it. Stenos has no telemetry, no analytics, and no
advertisements.

## Your choices

- You see when Stenos records. It posts a message at the start and at the
  end, and there is no silent mode.
- Run `/record optout` if you do not want to be recorded. If a recording is in
  progress, Stenos also removes the audio of you that it already has.
- To see or to delete a transcript, ask the operator of the bot. The Stenos
  project cannot do this, because it has no copy.

The operator is responsible for the recordings and for the law that applies
to them. See [TERMS.md](TERMS.md).

## Questions and changes

Ask a question in an
[issue](https://github.com/ZeroWarnings/stenos/issues). Do not put private
data in an issue.

The version of this page on the default branch is the current one. Its history
in Git shows each change.
