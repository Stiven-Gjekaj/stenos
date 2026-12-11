# Known limitations

This page lists what Stenos cannot do, and the faults in py-cord that Stenos
repairs.

## Voice receive with Discord end-to-end encryption

Since 2 March 2026, Discord uses DAVE, its end-to-end encryption protocol, on
each voice call that is not a Stage.
py-cord 2.8.1 decrypts received audio through DAVE.
The library `davey` is a dependency of `py-cord[voice]`, and each executable
has it.
Thus Stenos can record an encrypted call.

py-cord does not report a failure.
It gives audio only after a DAVE session exists and its handshake is
complete.
Before that, it discards each packet.
After that, it replaces a packet that it cannot decrypt with an opus silence
frame.
It writes both events to the log below the default level.
The result is a recording of the correct length with no audio in it.
That looks the same as a call in which nobody spoke.

Stenos tells the two apart:

- `--check` tells whether the encryption library is present.
- `/record status` gives the state of the session while no audio has come.
- `/record stop` tells which of the two occurred.
  It does not post a transcript with no lines.

## Four faults in py-cord 2.8.1

Stenos repairs these faults when it starts.

1. **Audio with no encryption is lost.**
   `decrypt_rtp` decrypts the transport into a local variable.
   Then it returns a field that only the encryption branch sets.
   The caller gets nothing and drops the packet.
2. **Audio with encryption is lost.**
   py-cord removes the RTP header extension two times.
   The first removal uses a constant that is correct only for an extension of
   exactly two words.
   The second removal cuts the opus frame that the session already returned.
   No extension size keeps the audio.
3. **A recording stops when a person joins or leaves.**
   py-cord decrypts audio a second time after it decodes it, when the session
   calls the speaker "passthrough".
   This occurs after a downgrade, a reset, or a recovery.
   The error stops the router thread and the recording.
4. **Buffered packets are lost.**
   At the first gap in the sequence, py-cord flushes the jitter buffer.
   It returns the first packet and drops the others.
   They cannot arrive again.

Each repair changes as little as possible:

- The first repair applies only to a connection with no session, where no
  encryption can occur.
- The second repair changes which bytes py-cord removes, and when. It does not
  change whether decryption occurs.
- The third repair removes a step. It does not add a step.
- The fourth repair keeps the packets that already came.

Stenos runs the code of py-cord to decide whether a fault is present.
It does not compare version numbers.
Thus a py-cord that fixes a fault gets no repair for it.
Stenos tests the decryption with four extension sizes, because the size that
Discord sends is the one size that the faulty constant matches.

`--check` gives each decision on its own line.
When py-cord fixes a fault, a test fails and asks for the removal of the
repair.

## No live transcription

Stenos transcribes after the call, not during it.
Inference during a call makes a fanless machine too hot.
Then the machine slows down, and both the transcription and the voice
connection get worse.
