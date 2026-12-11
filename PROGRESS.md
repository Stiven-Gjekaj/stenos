# Progress

This file is the plan to version 1.0.0.
It records what is done, what is next, and the evidence for each item.
The choices of the owner are in [docs/decisions.md](docs/decisions.md).

A box with an `x` is done.
A box without an `x` is not done.
An item that needs a person, a secret, or a real Discord call says so.

## Evidence

On 2026-12-11, on macOS arm64 with Python 3.13:

- `uv run pytest`: 743 passed. Coverage: 87 percent.
- `uv run pytest -m compat tests/compat`: 86 passed.
- `uv run ruff check .`, `uv run ruff format --check .`, and
  `uv run mypy src`: no problems.
- `actionlint`: no new problems. Three older shellcheck notes stay in
  `release.yml`.
- The window: a script opened it with a fake bot, connected, started a
  recording, showed it in the table, stopped it, opened a transcript, and
  saved the settings to `.env`. Nobody looked at the window on a screen.
- Not tested here: a real Discord call, a real Whisper model, the container
  image, the signing steps, the PyPI workflow, and the manifests on winget
  and Homebrew. CI tests the container image and the executables.

## Phase 0: The repository

- [x] Add `AGENTS.md`.
- [x] Add `.github/CODEOWNERS`.
- [x] Add `docs/decisions.md`.
- [x] Add this file.
- [x] Use semantic versions. A pushed tag starts a release.
      `.github/release-version` and the `tag` workflow are gone.
- [x] Add `docs/releasing.md`.
- [x] Use conventional commit subjects with no version number.
- [x] Move the versioning, the project structure, and the release steps out of
      the README.
- [x] Give the README the layout of the other projects.
- [x] Add `docs/INSTALL.md` and a banner in `docs/assets/`.
- [x] Write the documentation in Simplified Technical English.
      `TERMS.md` and `CODE_OF_CONDUCT.md` stay as they are: one is legal text,
      and the other is the Contributor Covenant.

## Phase 1: Version 0.3.0, the window

- [x] Run the bot on a second thread, and the window on the main thread.
- [x] Start and stop a recording from the window.
- [x] Show the live recording: channel, time, speakers, memory, connection.
- [x] Open a transcript from the library.
- [x] Transcribe audio files from the window.
- [x] Edit the settings in the window, with the same checks as `load_config`.
- [x] `finish_recording` gives the `RecordingResult` to the window.
- [x] The executables have tkinter. Before, `--interface` opened nothing in a
      downloaded executable.

## Phase 2: Version 0.4.0, many speakers

- [ ] #4: Record a real call with two or more people who speak.
      This needs people on a real Discord call.
      [docs/live-test.md](docs/live-test.md) gives the steps.
- [x] #13: Look up a speaker that the cache does not have.
- [x] #16: Stop a recording when the channel stays empty (`EMPTY_TIMEOUT`).
- [x] #7: Send a large transcript as a zip file, or give its path.
- [x] Show in the nickname of the bot that it records.
- [x] Add `/record optout` and `/record optin`.
- [x] Write SRT, WebVTT, and Markdown (`OUTPUT_FORMATS`).

## Phase 3: Version 0.5.0, a host with nobody at it

- [x] #15: Write the log as JSON lines with `--log-format json`.
- [x] A container image and a Compose file. CI builds and checks the image.
- [x] #12: `python -m stenos.benchmark` measures each model on the same
      audio.
- [ ] #12: Replace the estimates in `docs/performance.md` with measurements.
      This needs a person to run the benchmark on real hardware.
- [x] Split `bot.py`. The pipeline, the progress reports, and the messages
      are in their own modules.

## Phase 4: Version 0.6.0, distribution

- [x] Sign and notarize the macOS executable when the secrets exist.
- [ ] Add the Apple secrets. This needs an Apple developer account.
- [x] Sign the Windows executable when the secrets exist.
- [ ] Add the Windows secrets. This needs a code signing certificate.
- [x] Write the winget manifests and the Homebrew formula for each release.
- [x] The formula of 1.0.0 is in the tap `Stiven-Gjekaj/homebrew-tap`.
- [ ] The winget manifests of 1.0.0 wait for review in
      microsoft/winget-pkgs#503856.
- [x] A workflow that publishes to PyPI when a person publishes a release.
- [x] The trusted publisher is on PyPI, `PUBLISH_PYPI` is set, and 1.0.0 is
      on PyPI.
- [x] #14: each action is pinned to a commit. The owner asked for this work,
      so it was not left for a first time contributor.

## Phase 5: Version 1.0.0

Each item has to be true. "Probably true" is not sufficient.

- [x] [docs/contract.md](docs/contract.md) lists the commands, the settings,
      the file names, and the sidecar format. `tests/test_contract.py` checks
      each one.
- [ ] Stenos records and transcribes a call of one hour or more with two or
      more speakers on macOS, on Windows, and on Linux.
- [ ] No open issue has the label `blocker`.
- [x] The newest release is the stable release: `v1.0.0`, published on
      2026-12-11. It went out before the live test of issue #4, on the
      decision of the owner.
- [ ] A person checks each workaround in `upstream.py` against the newest
      py-cord. On 2026-12-11, the newest py-cord was 2.8.1, and Stenos still
      needs each repair.

## After 1.0.0

- A summary of the call from a local language model.
- Search across all transcripts in the window.
