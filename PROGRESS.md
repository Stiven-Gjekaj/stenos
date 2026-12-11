# Progress

This file is the plan to version 1.0.0.
It records what is done, what is next, and the evidence for each item.
The choices of the owner are in [docs/decisions.md](docs/decisions.md).

A box with an `x` is done.
A box without an `x` is not done.
An item that needs a person, a secret, or a real Discord call says so.

## Phase 0: The repository

The goal: the repository has the same structure as the other projects of the
owner.
No behaviour changes in this phase.

- [x] Add `AGENTS.md`.
- [x] Add `.github/CODEOWNERS`.
- [x] Add `docs/decisions.md`.
- [x] Add this file.
- [ ] Use semantic versions. A pushed tag starts a release.
      Remove `.github/release-version` and the `tag` workflow.
- [ ] Add `docs/releasing.md`.
- [ ] Use conventional commit subjects with no version number.
- [ ] Move the versioning, the project structure, and the release steps out of
      the README.
- [ ] Give the README the layout of the other projects: a banner, badges, a
      row of links, and the sections Overview, Features, Install, Build.
- [ ] Add `docs/INSTALL.md` and a banner in `docs/assets/`.
- [ ] Write the documentation in Simplified Technical English.

## Phase 1: Version 0.3.0, the interface

The goal: a person on a laptop can do all of the work in a window.
[docs/interface.md](docs/interface.md) is the design.

- [ ] Run the bot on a second thread, and the window on the main thread.
- [ ] Start and stop a recording from the window.
- [ ] Show the live recording: channel, time, speakers, memory, connection.
- [ ] Open a transcript from the library.
- [ ] Transcribe audio files from the window.
- [ ] Edit the settings in the window, with the same checks as `load_config`.
- [ ] `finish_recording` gives the `RecordingResult` to the window.
- [ ] Release 0.3.0 as a normal release, not a pre-release.
      This needs a person: push the tag, then publish the draft.

## Phase 2: Version 0.4.0, many speakers

The goal: the main claim of the project is true on a real call.

- [ ] #4: Record a real call with two or more people who speak.
      This needs people on a real Discord call.
      [docs/live-test.md](docs/live-test.md) gives the steps.
- [ ] #13: Name a person who was in the channel before the bot joined.
- [ ] #16: Stop a recording when the channel stays empty for a set time.
- [ ] #7: Send a transcript that is larger than the upload limit as a zip
      file. If the zip is also too large, say where the file is.
- [ ] Show in the nickname of the bot that it records.
- [ ] Add `/record optout` and `/record optin`.
- [ ] Write SRT, WebVTT, and Markdown as well as the text file.

## Phase 3: Version 0.5.0, a host with nobody at it

The goal: a server can run Stenos for months with no person at it.

- [ ] #15: Write the log as JSON lines when the operator asks for it.
- [ ] A container image and a Compose file.
- [ ] #12: A script that measures each model on the same audio.
      The table in the README needs a person to run the script on real
      hardware.
- [ ] Split `bot.py` into smaller modules.
      Do not change what the code does in those commits.

## Phase 4: Version 0.6.0, distribution

The goal: a person installs Stenos with the tool that their system uses.

- [ ] Sign and notarize the macOS executable when the secrets are present.
      This needs an Apple developer account.
- [ ] Sign the Windows executable when the secrets are present.
      This needs a code signing certificate.
- [ ] A winget manifest in `packaging/winget/`.
      The pull request to `microsoft/winget-pkgs` needs a person.
- [ ] A Homebrew formula in `packaging/homebrew/`.
      The tap repository needs a person.
- [ ] Publish the wheel to PyPI with trusted publishing.
      This needs a person to set up the PyPI project.
- [ ] #14 stays open for a first time contributor.

## Phase 5: Version 1.0.0

Each item has to be true. "Probably true" is not sufficient.

- [ ] [docs/contract.md](docs/contract.md) lists the commands, the settings,
      the file names, and the sidecar format. A test checks each one.
- [ ] Stenos records and transcribes a call of one hour or more with two or
      more speakers on macOS, on Windows, and on Linux.
- [ ] No open issue has the label `blocker`.
- [ ] The newest release is the stable release.
- [ ] A person checks each workaround in `upstream.py` against the newest
      py-cord.

## After 1.0.0

- A summary of the call from a local language model.
- Search across all transcripts in the window.
