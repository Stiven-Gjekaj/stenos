# Performance

This page gives the approximate time to transcribe a call of one hour with
five speakers.
It assumes about 40 minutes of speech after Stenos removes the silence.

| Model | mlx-whisper (M-series) | faster-whisper (CUDA) | faster-whisper (CPU, 8 cores) |
| --- | --- | --- | --- |
| `tiny` | about 1 min | less than 1 min | about 3 min |
| `base` | about 2 min | about 1 min | about 4 min |
| `small` | about 4 min | about 1 min | about 10 min |
| `medium` | about 8 min | about 2 min | about 25 min |
| `large-v3` | about 12 min | about 4 min | about 50 min |

**These values are estimates, not measurements.**
They come from the published speed of each runtime.
The real time changes with the chip, its temperature, the quantity of speech,
and the number of segments.
The order of the rows is reliable.
The values are not.
[Issue #12](https://github.com/Stiven-Gjekaj/stenos/issues/12) replaces them
with measurements.

`small` is the default.
After `small`, the accuracy on conversation increases slowly.

## Measure on your machine

1. Record one call with `KEEP_AUDIO=true`.
   Stenos writes one WAV file for each speaker.
2. Time each model on those files:

   ```sh
   python -m stenos.benchmark --model tiny --model small --model medium transcripts/*.wav
   ```

The script loads each model before it starts the clock, so a download is not
in the time.
It writes a Markdown table with the time and the speed of each model.
Add the table to issue #12, with the chip and the backend.
