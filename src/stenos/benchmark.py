"""Measure the time that each model takes on the same audio.

Issue #12. The performance table in the documentation is an estimate. To
replace it, record one call with ``KEEP_AUDIO=true``, then run:

    python -m stenos.benchmark --model tiny --model small --model medium FILE...

Each model transcribes the same segments, so the rows differ by the model
only. The script loads each model one time before it starts the clock, so the
time of a download or a load is not in the result. It writes a Markdown table
to standard output.
"""

from __future__ import annotations

import argparse
import platform
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .audio import Segment, prepare_segments, read_speaker_wav, segments_from_audio
from .config import DEFAULT_MIN_SEGMENT, DEFAULT_SEGMENT_GAP, resolve_backend
from .transcribe import TranscriptionBackend, load_backend, transcribe_segments
from .transcript import speaker_from_filename

__all__ = ["Measurement", "main", "measure", "table"]


@dataclass(frozen=True, slots=True)
class Measurement:
    """The result of one model on the audio."""

    backend: str
    model: str
    seconds: float
    speech: float
    segments: int

    @property
    def speed(self) -> float:
        """Seconds of speech for each second of work. Larger is faster."""
        return self.speech / self.seconds if self.seconds > 0 else 0.0


def load_segments(paths: Sequence[Path], *, gap: float, min_segment: float) -> list[Segment]:
    """The segments of the audio files, as a recording would give them."""
    segments: list[Segment] = []
    for index, path in enumerate(paths):
        found = speaker_from_filename(path.stem)
        user_id = found[0] if found is not None else -(index + 1)
        pcm, rate = read_speaker_wav(path)
        segments.extend(segments_from_audio(pcm, user_id=user_id, sample_rate=rate, gap=gap))
    return prepare_segments(segments, min_segment=min_segment)


def measure(
    segments: Sequence[Segment],
    models: Sequence[str],
    *,
    loader: Callable[[str], TranscriptionBackend],
    language: str | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> list[Measurement]:
    """Transcribe the same segments with each model, and time each run."""
    speech = sum(segment.duration for segment in segments)
    results: list[Measurement] = []
    for model in models:
        backend = loader(model)
        # mlx-whisper loads the weights on the first call, not when the
        # backend is made. One untimed segment keeps the load out of the time.
        if segments:
            transcribe_segments(segments[:1], backend, language=language)
        started = clock()
        transcribe_segments(segments, backend, language=language)
        results.append(
            Measurement(
                backend=backend.name,
                model=model,
                seconds=clock() - started,
                speech=speech,
                segments=len(segments),
            )
        )
    return results


def table(results: Sequence[Measurement]) -> str:
    """The measurements as a Markdown table."""
    rows = [
        "| Backend | Model | Speech | Segments | Time | Speed |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    rows.extend(
        f"| {item.backend} | `{item.model}` | {item.speech / 60:.1f} min | {item.segments} "
        f"| {item.seconds / 60:.1f} min | {item.speed:.1f}x |"
        for item in results
    )
    return "\n".join(rows) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m stenos.benchmark",
        description="Time each Whisper model on the same audio files, one file for each speaker.",
    )
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE")
    parser.add_argument("--model", action="append", required=True, help="repeat for each model")
    parser.add_argument("--backend", default="auto", help="mlx, faster-whisper, or auto")
    parser.add_argument("--language", default=None, help="an ISO 639-1 code, or none to detect")
    args = parser.parse_args(argv)

    segments = load_segments(args.files, gap=DEFAULT_SEGMENT_GAP, min_segment=DEFAULT_MIN_SEGMENT)
    results = measure(
        segments,
        args.model,
        loader=lambda model: load_backend(args.backend, model),
        language=args.language,
    )
    resolved = resolve_backend(args.backend)
    host = f"{platform.system()} {platform.machine()}, {platform.processor()}, {resolved}"
    print(f"{host}\n")  # noqa: T201  the table is the output of this command
    print(table(results), end="")  # noqa: T201  the table is the output of this command
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
