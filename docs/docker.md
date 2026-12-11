# Run in a container

The image runs the bot with the `faster-whisper` backend on the CPU.
Use it on a server with nobody at it.
On Apple Silicon, use a source install for the `mlx` backend.

## Build

```sh
docker build --tag stenos:local .
```

## Run with Compose

1. Copy `.env.example` to `.env` and set `DISCORD_TOKEN`.
2. Start the bot:

   ```sh
   docker compose up -d
   ```

3. Read the log:

   ```sh
   docker compose logs -f
   ```

The container writes the log as JSON lines.
[configuration.md](configuration.md) describes each setting.

## Files

The container keeps all of its files in `/data`.
`compose.yaml` mounts `./data` there.

| Path in the container | Contents |
| --- | --- |
| `/data/transcripts` | The transcripts, the sidecars, the opt-out list, and the `.partial` directories |
| `/data/models` | The Whisper models, after the first download |

## Stop

A stop signal makes Stenos finish each recording before it stops.
The transcription can take minutes.
`compose.yaml` gives the container 30 minutes.
With `docker stop`, give the time yourself:

```sh
docker stop --time 1800 <container>
```

## Recover

If the container stopped during a recording, transcribe what it left:

```sh
docker compose run --rm stenos --recover
```

## A GPU

The image does not have CUDA.
For a GPU, start from an NVIDIA CUDA image and install the same packages.
The `faster-whisper` documentation lists the CUDA libraries that it needs.
