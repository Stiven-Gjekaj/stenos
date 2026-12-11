# Install

This guide tells how to install Stenos, how to make the Discord bot, and how
to keep a host awake for a long call.

## Supported platforms

| Operating system | Architecture | Backend | Prerequisite | Executable |
| --- | --- | --- | --- | --- |
| macOS 14+ | arm64 (Apple Silicon) | `mlx-whisper` from source, `faster-whisper` in the executable | `opus` from Homebrew | Yes |
| macOS 13+ | x86_64 | `faster-whisper` (CPU) | `opus` from Homebrew | No |
| Linux | x86_64, aarch64 | `faster-whisper` (CUDA or CPU) | `libopus0`, `libsodium23` | Yes |
| Windows 10+ | x86_64 | `faster-whisper` (CUDA or CPU) | None | Yes |

Stenos runs on Python 3.11, 3.12, and 3.13.

There is no executable for Intel macOS.
GitHub has no Intel macOS runners, and the freezer cannot build for a
different architecture.
An install from source works on Intel macOS.

## The standalone executable

The executable needs no Python and no other tool.
The script downloads the newest stable release.
It compares the download with the published checksum.
If the two are different, it stops.

On macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/Stiven-Gjekaj/stenos/main/scripts/install.sh | sh
```

On Windows, in PowerShell:

```powershell
irm https://raw.githubusercontent.com/Stiven-Gjekaj/stenos/main/scripts/install.ps1 | iex
```

To install the newest pre-release:

```sh
curl -fsSL https://raw.githubusercontent.com/Stiven-Gjekaj/stenos/main/scripts/install.sh | sh -s -- --pre
```

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Stiven-Gjekaj/stenos/main/scripts/install.ps1))) -Pre
```

To install one version, give the tag, such as `v0.3.0`.
Run `install.sh --help` for all of the options.

Each executable has its own copy of libopus and of `faster-whisper`.
Stenos downloads the model weights on first use and keeps them in a cache.

## From PyPI or Homebrew

With [uv](https://docs.astral.sh/uv/), install the command and a backend:

```sh
uv tool install "stenos[mlx]"     # Apple Silicon
uv tool install "stenos[cuda]"    # other platforms, on CUDA or the CPU
```

With Homebrew, on Apple Silicon or Linux:

```sh
brew install stiven-gjekaj/tap/stenos
```

The Homebrew formula installs the standalone executable.
libopus is still necessary for an install from PyPI: see the table below.

## From source

Use a source install on Apple Silicon.
Only a source install can use the `mlx` backend.

1. Install [uv](https://docs.astral.sh/uv/).
2. Clone the repository.
3. Run the command for your platform:

| Platform | Command |
| --- | --- |
| macOS, Apple Silicon | `brew install opus && uv sync --extra mlx` |
| macOS, Intel | `brew install opus && uv sync --extra cuda` |
| Linux | `sudo apt install -y libopus0 libsodium23 && uv sync --extra cuda` |
| Windows | `uv sync --extra cuda` |

The `cuda` extra installs `faster-whisper`.
It uses the CPU when there is no compatible GPU.
A plain `uv sync` installs no backend.
This keeps model weights out of CI.

Stenos needs libopus to decode voice.
py-cord has its own copy for Windows only.
On macOS and Linux, Stenos looks for the system library, and also in
`/opt/homebrew/lib` and `/usr/local/lib`.
If libopus is in a different directory, set `OPUS_LIBRARY_PATH` to the file.

## Make the Discord bot

1. Open the [Discord developer portal](https://discord.com/developers/applications)
   and make an application.
2. Under **Bot**, make a bot and copy its token.
3. Select the scopes `bot` and `applications.commands`.
4. Select the permissions **View Channel**, **Connect**, **Send Messages**,
   **Attach Files**, and **Change Nickname**.
   The permissions integer is `68193280`.
   Without **Change Nickname**, the bot records, but its nickname does not
   show that it records.
5. Invite the bot with the URL that the portal makes.

Stenos needs no privileged intent.
It uses the voice state intent, which is on by default.
It does not read the text of messages.

## Configure and start

```sh
cp .env.example .env      # then set DISCORD_TOKEN
stenos --check            # show the settings, the backend, and libopus
stenos                    # start the bot
stenos --interface        # or open the window
```

Stenos reads `.env` from the working directory.
[configuration.md](configuration.md) describes each setting.

## Keep the host awake

Stenos transcribes the call after the call ends.
This can take some minutes.
The process must stay on and connected for all of the call and the
transcription.

**macOS.** Start Stenos with `caffeinate`, so that the system does not sleep:

```sh
caffeinate -is stenos
```

Keep the machine on mains power.
`caffeinate` does not stop sleep when you close the lid on battery.
Sleep disconnects the voice connection.
Keep the lid open, or attach an external display.

**Linux.** Systemd can suspend an idle desktop session.
On a host with nobody at it, stop this:

```sh
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
```

Run Stenos as a systemd user service with `Restart=on-failure`.
Set `HandleLidSwitch=ignore` in `/etc/systemd/logind.conf`.
Set `TimeoutStopSec` to 1800 or more.
A stop signal makes Stenos finish the recording before it stops, and the
transcription of one hour on a CPU takes minutes.
A service manager that kills the process before this loses the call.

**Windows.** Do not let the machine sleep on mains power.
Under Power Options, set the lid action to **Do nothing**.

```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```

**All platforms.** The usual fault is a host that loses its network during a
call.
When the connection is gone for `DISCONNECT_GRACE` seconds, the recording
stops.
Stenos transcribes the audio that it has and tells the channel.
Then only the part after the fault is lost.

If no stop message comes, the process stopped.
The power settings above prevent this.

## Run in a container

[docker.md](docker.md) tells how to run Stenos in a container.
