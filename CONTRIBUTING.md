# Contributing to Stenos

Read the [rules of the ZeroWarnings organization](https://github.com/ZeroWarnings/.github/blob/main/CONTRIBUTING.md) first.
They apply to this repository too.

Thank you for your interest in Stenos.
Stenos is a Discord bot that records each person in a voice call on a
separate stream and transcribes the call on the same machine.
All contributions are welcome: bug reports, documentation, platform support,
and features.

## Ways to contribute

- Open an issue to report a bug or to ask for a feature.
- Improve the documentation in `docs/` or the README.
- Add a transcription backend.
  The end of [docs/architecture.md](docs/architecture.md) tells how.
- Add platform checks in `tests/compat/`.
- Record a real call with two or more people, and report the result in
  [issue #4](https://github.com/ZeroWarnings/stenos/issues/4).
  [docs/live-test.md](docs/live-test.md) gives the steps.

Before you start a large change, open an issue.
Then we agree on the approach before you write the code.

## Development setup

You need [uv](https://docs.astral.sh/uv/) and Python 3.11 or later.
Voice receive needs libopus.

    git clone https://github.com/ZeroWarnings/stenos
    cd stenos
    sudo apt install -y libopus0 libsodium23   # or: brew install opus
    uv sync

A plain `uv sync` installs no transcription backend.
This is intentional: CI must not download model weights.
To run a real transcription, add `--extra mlx` on Apple Silicon or
`--extra cuda` on other platforms.

Check the result:

    uv run stenos --check

## Before you open a pull request

Run these commands. CI runs the same commands.

    uv run ruff check .
    uv run ruff format --check .
    uv run mypy src/
    uv run pytest
    uv run pytest tests/compat -m compat

Install the hooks, so that the first two commands run before each commit:

    uvx pre-commit install

- `pytest` runs the unit tests. The coverage must stay above 70 percent.
- `pytest tests/compat -m compat` runs the platform checks.
  The default run does not include them, because they check the host, for
  example whether libopus is installed.
- A test must not open a gateway, a voice connection, or a model.
  Use `MockBackend` in place of a real backend.
  The package includes it for this purpose.

If you change how Stenos cuts, converts, or merges audio, add tests that fix
the behaviour.
The sink takes a clock as an argument.
Thus a test gives it exact times and does not sleep.
`tests/test_sink.py` shows the pattern.

## Workflows

| Workflow | Trigger | Purpose |
| --- | --- | --- |
| `ci` | push, pull request | Lint, type check, and test on Python 3.11 to 3.13, with a coverage floor of 70 percent |
| `platforms` | push to `main`, pull request, weekly | Build the wheel, install it, and run the tests on five combinations of platform and Python |
| `compat` | push to `main`, pull request, weekly | Run the offline pipeline on Linux, macOS, and Windows |
| `release` | a tag that starts with `v` | Build an executable for each platform and make a draft release |
| `cleanup` | by hand | Remove a release, and its tag if you ask for it |

Set branch protection on `main` so that `lint`, `typecheck`, and `test` must
pass before a merge.

## Coding style

- Write code that looks like the code around it.
  Use small functions and clear names.
- Use type hints. `mypy` checks `src/` and refuses a function with no types.
- Add a dependency only when it is necessary.
  Stenos has four direct runtime dependencies, and both transcription backends
  are optional extras.
  A pull request that adds a dependency must give the reason.
- Write the documentation, the comments, and the commit messages in ASD-STE100
  Simplified Technical English. [AGENTS.md](AGENTS.md) gives the rules.
- Do not use an em-dash or an emoji.
- Do not use the names of real people in examples.
  Use Alpha, Bravo, Charlie, and Delta.

## Commits

- Each commit has one change.
- Put the code and its tests in the same commit.
- Put the documentation in a different commit.
- Start the subject with a type: `feat`, `fix`, `docs`, `test`, `ci`, `build`,
  `refactor`, or `chore`.
- Write the subject in the present tense, with no full stop at the end, in 72
  characters or fewer.
- Do not put a version number in the subject.
  A commit does not change the version.
  [docs/releasing.md](docs/releasing.md) tells when the version changes.
- Do not add co-author lines or a line that names a tool.

An example:

    feat: stop a recording when the channel stays empty

    The bot recorded silence until a person ran /record stop. EMPTY_TIMEOUT
    now ends the recording after the last person leaves.

Add an entry to [CHANGELOG.md](CHANGELOG.md) for each change that a user can
see.
The release notes come from that file.

## Report a security problem

Do not open a public issue for a security problem.
[SECURITY.md](SECURITY.md) tells how to report it privately.

## Code of conduct

When you take part in this project, you agree to obey the
[Code of Conduct](CODE_OF_CONDUCT.md).
