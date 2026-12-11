# Performance

This page gives the time to transcribe a call of one hour with five
speakers.
It assumes about 40 minutes of speech after Stenos removes the silence.

## Measured on an Apple M5

| Model | mlx-whisper (GPU) | faster-whisper (CPU, 10 cores) | faster-whisper (CUDA) |
| --- | --- | --- | --- |
| `tiny` | 0.3 min (145x) | 2.1 min (19x) | not measured |
| `base` | 0.5 min (88x) | 3.8 min (11x) | not measured |
| `small` | 1.2 min (33x) | 8.9 min (4.5x) | not measured |
| `medium` | 5.9 min (6.8x) | 23.5 min (1.7x) | not measured |
| `large-v3` | 7.3 min (5.5x) | 44.4 min (0.9x) | not measured |

The value in parentheses is the speed: seconds of speech for each second of
work.
The time for 40 minutes of speech is 40 minutes divided by the speed.

How the values were measured, on 2026-12-11:

- An Apple M5 with 10 cores and 16 GB of memory, macOS, Stenos 1.0.0,
  mlx 0.32.5.
- A test call of 4.7 minutes with three voices from the `say` command of
  macOS: 4.0 minutes of speech in 45 segments, in English, with
  `--language en`.
- `python -m stenos.benchmark`, with one untimed segment before the clock, so
  the time to load the model is not in the result.
- faster-whisper ran on the CPU in float32. ctranslate2 has no float16 on this
  CPU.

The voices of `say` are clearer than people on a real call.
A real call has more segments for the same speech, and noise.
Thus a real call can take longer.

The `medium` models of mlx are float32, so `medium` is almost as slow as
`large-v3` on mlx.
On Apple Silicon, select `small` or `large-v3`, not `medium`.

`small` is the default.
After `small`, the accuracy on conversation increases slowly.
There is no CUDA machine for a measurement yet.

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
