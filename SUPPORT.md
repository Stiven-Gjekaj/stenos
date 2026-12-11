# Get help

## Check first

```sh
stenos --check
```

This command does not connect to Discord.
It shows the backend, whether the backend can load, and whether libopus
loaded.
Most problems show in its output.
Put its output in each issue.

## Read

- [docs/troubleshooting.md](docs/troubleshooting.md) gives the usual faults:
  an empty transcript, a missing backend, strange segments, and missing
  commands.
- [docs/configuration.md](docs/configuration.md) describes each setting.
- [docs/INSTALL.md](docs/INSTALL.md) gives the platforms and the power
  settings for a host with nobody at it.
- [docs/limitations.md](docs/limitations.md) gives what Stenos cannot do.
- [docs/architecture.md](docs/architecture.md) tells how a call becomes a
  transcript.

## Ask a question or report a problem

- First, search the
  [issues](https://github.com/Stiven-Gjekaj/stenos/issues).
  Maybe a person asked the same question.
- To report a bug, open a bug report with the output of `stenos --check`.
- To ask for a feature, open a feature request.

Do not use the issues for a security problem.
[SECURITY.md](SECURITY.md) tells how to report it privately.

## Before you report an empty transcript

`/record stop` tells why a recording captured nothing.
Read that message first.
[docs/limitations.md](docs/limitations.md) describes the two reasons.

## Contribute

[CONTRIBUTING.md](CONTRIBUTING.md) tells how to help.
