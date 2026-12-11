# Decisions

This file records each choice that the owner makes for Stenos.
Add a new choice at the end.
Do not remove an old choice.
Mark it as replaced.
The plan to version 1.0.0 is in [PROGRESS.md](../PROGRESS.md).

## 2026-08-01: Scope

- Stenos is a Discord bot that records each person in a voice call on a
  separate stream.
- It transcribes the call on the same machine.
- It writes one transcript with a time and a speaker on each line.
- Reason: Discord gives one stream for each speaker, so Stenos knows the
  speaker of each line without a guess.

## 2026-08-01: Nothing leaves the machine

- The audio and the text stay on the machine that runs the bot.
- Stenos does not use a hosted transcription service.
- Reason: this is the main reason for the project.

## 2026-08-14: The interface uses Tkinter

- The window uses Tkinter from the Python standard library.
- It opens no network port, also not on loopback.
- It starts the bot in its own process. It does not attach to a bot that
  already runs.
- The command line stays complete. A server has no display.
- Reason: Tkinter adds no dependency, and the freezer packages it without
  extra work. [interface.md](interface.md) gives the full reasons.

## 2026-12-07: The licence is the GPL

- Stenos is under the GNU General Public License, version 3 or later.
- It was under the MIT licence before this date.

## 2026-12-11: Semantic versions, and a tag starts a release

- The version has three parts, `MAJOR.MINOR.PATCH`.
- This replaces the four part version `X.N.V.M`.
  The last release with four parts is `v0.2.4.12`.
- A commit does not change the version.
  A person changes the version in one commit before a release.
- A commit subject does not hold a version number.
- A person pushes a tag such as `v0.3.0`.
  The `release` workflow builds the executables and makes a draft release.
- A pre-release has a tag such as `v1.0.0-rc.1`.
  The package version for that tag is `1.0.0rc1`.
- Reason: the four part version changed on each commit, and the commit
  subjects held it. Both made the history hard to read. The other projects of
  the owner use semantic versions.

## 2026-12-11: The plan to 1.0.0

- Version 1.0.0 is a promise.
  After 1.0.0, a minor release does not break the commands, the settings, the
  file names, or the sidecar format.
- [contract.md](contract.md) lists each of these.
- The milestones are in [PROGRESS.md](../PROGRESS.md).

## 2026-12-11: Text in Simplified Technical English

- New text in the repository is in ASD-STE100 Simplified Technical English.
  This includes the documentation, the comments, and the commit messages.
- The old changelog sections stay as they are.
  They are a record.
- `TERMS.md` and `CODE_OF_CONDUCT.md` stay as they are.
  One is legal text, and a rewrite can change what it means.
  The other is the Contributor Covenant.

## 2026-12-11: Consent comes first

- The bot always announces a recording in the text channel.
  If the bot cannot announce a recording, the recording does not start.
- While it records, the bot shows that it records in its nickname.
- A person can opt out with `/record optout`.
  Stenos then keeps no audio and writes no line for that person.
- Reason: the law about recording is different in each country. Silent
  recording is never the intent.

## 2026-12-11: A summary is not in 1.0.0

- A summary from a local language model is a good feature.
  It comes after 1.0.0.
- Reason: it adds a large dependency and a new set of failures. Version 1.0.0
  is about recording and transcription that are reliable.
