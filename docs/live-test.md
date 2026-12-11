# Live test with many speakers

The main claim of Stenos is this: each person is on a separate stream, and
each line is at the correct time on one timeline.
The unit tests prove this with packets that a test makes.
Only a real call proves it with Discord.
[Issue #4](https://github.com/Stiven-Gjekaj/stenos/issues/4) asks for this
test.

## What you need

- Three people, Alpha, Bravo, and Charlie, each with their own Discord
  account.
- A server where the bot has the permissions in [INSTALL.md](INSTALL.md).
- A host that runs Stenos with `KEEP_AUDIO=true` and `--log-level DEBUG`.
- A clock that all three people can see, for example a shared screen.

## The script

Do the steps in this order.
Write down the clock time of each step.

1. Alpha and Bravo join the voice channel.
2. Alpha runs `/record start`.
3. Alpha counts from one to ten, slowly.
4. Bravo counts from one to ten, slowly.
5. Alpha and Bravo both say "Alpha and Bravo together" at the same time.
6. Charlie joins the channel and says "Charlie joined".
7. Wait 30 seconds in silence.
8. Bravo leaves the channel. Alpha says "Bravo left".
9. Bravo joins again and says "Bravo is back".
10. Charlie disconnects the network for 20 seconds, then connects again, and
    says "Charlie is back".
11. Alpha runs `/record status`.
12. Alpha runs `/record stop`.

## What to check

| Check | Pass when |
| --- | --- |
| Speakers | Each line has the name of the person who spoke it. No line says `Unknown`. |
| Order | The lines are in the order of the script. |
| Time | Each line is within two seconds of the clock time that you wrote down, from step 2. |
| Overlap | Step 5 gives one line for Alpha and one line for Bravo. |
| Late join | Charlie's first line is at the time of step 6, not at the start. |
| Silence | Step 7 gives no line. |
| Rejoin | Bravo's lines from step 9 have the same name as before. |
| Outage | The recording continues through step 10. |
| Status | `/record status` gives the correct number of speakers. |
| Unattributed | `/record status` and the log give zero unattributed packets, or a small number in the first second of a stream. |
| Audio | Each WAV file has the voice of one person only, at the correct times. |

## Report the result

Add a comment to issue #4 with:

- The operating system, the version of Stenos, and the output of
  `stenos --check`.
- The transcript, with the names replaced by Alpha, Bravo, and Charlie.
- The table above, with "pass" or "fail" for each check.
- For each failure, the lines of the log near the time of the failure.

Do not attach the audio.
It has the voices of real people.

Do this test on macOS, Windows, and Linux before version 1.0.0.
