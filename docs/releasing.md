# Releasing

A person decides to make a release.
The `release` workflow does the rest.
It does nothing until a person pushes a tag.

## Versions

Stenos uses semantic versions, `MAJOR.MINOR.PATCH`.

| Change | Example | When |
| --- | --- | --- |
| Patch | `1.0.0` to `1.0.1` | A fix. No new feature, no change to the contract. |
| Minor | `1.0.1` to `1.1.0` | A new feature. Old commands, settings, and files still work. |
| Major | `1.1.0` to `2.0.0` | A change that breaks the [contract](contract.md). |
| Pre-release | `1.0.0-rc.1` | A test build of the next version. |

Before 1.0.0, a minor release can break the contract.
The changelog then says what changed.

The version in `pyproject.toml` uses the Python form of the same version.

| Tag | Version in `pyproject.toml` |
| --- | --- |
| `v0.3.0` | `0.3.0` |
| `v1.0.0-rc.1` | `1.0.0rc1` |
| `v1.0.0-beta.2` | `1.0.0b2` |
| `v1.0.0-alpha.3` | `1.0.0a3` |

## Commits

- A commit does not change the version.
- A commit subject does not hold a version number.
- A commit subject starts with a type: `feat`, `fix`, `docs`, `test`, `ci`,
  `build`, `refactor`, or `chore`.

## Before a release

Each item must be true.

- CI, `compat`, and `platforms` are green on the commit that the tag will name.
- `version` in `pyproject.toml` is the version of the release.
- [CHANGELOG.md](../CHANGELOG.md) has a section for the version, such as
  `## 0.3.0 (2026-12-20)`. The workflow makes the release notes from it.
  A pre-release such as `1.0.0-rc.1` uses the section `## 1.0.0`.

## Make a release

1. Set `version` in `pyproject.toml`.
   Put the date in the heading of the changelog section.
   Commit with the subject `chore: set the version for the next release`.
2. Push, and wait until CI is green on that commit.
3. Tag the commit and push the tag:

       git tag -a v0.3.0 -m "Stenos 0.3.0"
       git push origin v0.3.0

4. The `release` workflow builds an executable for each platform.
   It checks that each executable starts, loads libopus, and loads its
   transcription backend.
5. The workflow makes a draft release with the executables, the installers,
   and one `SHA256SUMS` file.
6. Read the draft on the Releases page.
   Publish it when it is correct.

A tag with a pre-release part, such as `v1.0.0-rc.1`, makes a pre-release on
GitHub.
The installers skip a pre-release unless the person asks for one with
`--pre`.

## Test the workflow without a release

Start the `release` workflow from the Actions tab and leave the tag empty.
It builds and checks each executable, writes the checksums, and reads the
notes.
It does not make a release.
The archives stay as workflow artifacts.

## Remove a release

Start the `cleanup` workflow from the Actions tab.
Type the tag two times.
It deletes the release, and the tag if you ask for it.

## After a release

- Set the date of the release in `PROGRESS.md`, if the release closes a phase.
- Open a new changelog section for the next version, with `(unreleased)` in
  the heading.
