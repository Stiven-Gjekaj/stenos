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
   one `SHA256SUMS` file, the winget manifests, and the Homebrew formula.
6. Read the draft on the Releases page.
   Publish it when it is correct.

A tag with a pre-release part, such as `v1.0.0-rc.1`, makes a pre-release on
GitHub.
The installers skip a pre-release unless the person asks for one with
`--pre`.

## Signing

The release workflow signs the executables when these repository secrets
exist.
Without them, it makes executables that are not signed.

| Secret | Contents |
| --- | --- |
| `APPLE_CERTIFICATE_P12_BASE64` | A Developer ID Application certificate and its key, as a `.p12` file in base64 |
| `APPLE_CERTIFICATE_PASSWORD` | The password of the `.p12` file |
| `APPLE_SIGNING_IDENTITY` | The name of the certificate, such as `Developer ID Application: Name (TEAMID)` |
| `APPLE_ID` | The Apple ID that sends the executable to notarization |
| `APPLE_TEAM_ID` | The team ID of the Apple developer account |
| `APPLE_APP_PASSWORD` | An app-specific password of that Apple ID |
| `WINDOWS_CERTIFICATE_PFX_BASE64` | A code signing certificate as a `.pfx` file in base64 |
| `WINDOWS_CERTIFICATE_PASSWORD` | The password of the `.pfx` file |

Apple notarizes the macOS executable.
A bare executable cannot hold the ticket, so macOS gets the ticket online the
first time that a person runs it.

## PyPI

The `pypi` workflow publishes the wheel when a person publishes a release.
Set it up one time:

1. On PyPI, add a trusted publisher for the project `stenos`: the owner
   `Stiven-Gjekaj`, the repository `stenos`, the workflow `pypi.yml`, and the
   environment `pypi`.
2. On GitHub, make an environment with the name `pypi`.
3. Set the repository variable `PUBLISH_PYPI` to `true`.

An upload to PyPI cannot be undone.
A version that is on PyPI cannot be uploaded again, also after a deletion.

## winget and Homebrew

The draft release has four extra files.
After you publish the release, submit them:

- **winget.** Fork `microsoft/winget-pkgs`.
  Put the three `Stiven-Gjekaj.Stenos*.yaml` files in
  `manifests/s/Stiven-Gjekaj/Stenos/<version>/`, and open a pull request.
  Check them first with `winget validate` on Windows.
- **Homebrew.** Make the repository `Stiven-Gjekaj/homebrew-tap` one time.
  Put `stenos.rb` in its `Formula/` directory and push.
  Then a person installs with `brew install stiven-gjekaj/tap/stenos`.

Do not submit a pre-release to winget or Homebrew.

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
