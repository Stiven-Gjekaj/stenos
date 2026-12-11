# The container image of Stenos, for a host with nobody at it.
# docs/docker.md tells how to build and run it.
#
# The image has the faster-whisper backend on the CPU. Stenos reads .env and
# writes the transcripts in /data, so mount a volume there.

FROM python:3.12-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# The dependencies first, so that a change to the code does not install them
# again.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra cuda --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --extra cuda

FROM python:3.12-slim

# libopus decodes the voice. libsodium is for the voice encryption of py-cord.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libopus0 libsodium23 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 stenos
COPY --from=build --chown=stenos:stenos /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    OUTPUT_DIR=/data/transcripts \
    HF_HOME=/data/models

USER stenos
WORKDIR /data
VOLUME ["/data"]

# A stop signal finishes the recording before the process stops. Give the
# container time for that: docker stop --time 1800, or stop_grace_period in
# compose.yaml.
STOPSIGNAL SIGTERM
ENTRYPOINT ["stenos"]
CMD ["--log-format", "json"]
