# Requirements: abort and barge-in timing (issue 38)

## Business Goals
- The owner knows if a button press stops the reply in 300 ms or less, and which part of that claim is proven.
- Each timing number has a named source: a server test, a calculation from the code, or a measurement on the board.
- A press starts a new turn without a wait for the answer of a slow model provider.

## Technical Constraints
- Python, pytest, `server/tests` and Markdown docs. The branch starts at origin/main `c6a9bfb`, which holds the #39 tests.
- The metric in `docs/protocol.md` is "button press to I2S silent, 300 ms or less, measured on the device". The device stops the sound without the server, so no server test can prove it.
- No wall-clock assertion in the default test run (decision of issue #93). Real-time benchmarks use the `perf` marker.
- No real model call, no database, no Docker and no new dependency in the new tests.
- No report file goes to the remote. The design files and the guide are not report files.
- Do not repeat the #39 tests (`test_reconnect.py`, `test_server_restart.py`): they cover a lost connection, not an abort.
- Out of scope: 24 h soak, heap target, reconnect, a firmware change.

## Edge Cases
- Abort while the server waits for STT, for the chat model, for a device tool, or for TTS.
- Abort while a worker thread decodes TTS audio. Python cannot cancel a thread.
- Abort while the server sends audio.
- Abort before `listen.stop`: the device already shows THINKING, but the server has no open reply.
- `listen.start` follows the abort at once (barge-in).
- `listen.start` arrives during a reply without an abort.
- An abort with an old turn id.

## Failure Modes
- The abort waits for a provider that does not answer. The gateway reads messages in order, so `turn.start` is late too.
- Audio of the old turn goes out after `reply.end`.
- The device gets two end messages for one open reply, or none.
- A product timeout ends the blocked step, and the test passes for the wrong reason.
- A reader takes a server test number as proof of the 300 ms device metric.
- A test hangs. Every wait must have a deadline.

## Success Metrics
- Default run: STT, chat, TTS call and TTS decode each have a test that fails if the abort waits for the blocked step. The hang limit is 1 s, below every product timeout of these steps. There is no other wall-clock assertion.
- Default run, abort of an open reply and then `listen.start`: exactly 1 `reply.end` with reason `abort`, then `turn.start` with the next turn id, and 0 audio frames of the old turn after that `reply.end`, also after turn 2 is complete.
- Default run, abort with an old turn id during an open reply: the reply ends with `done`, and there is no `reply.end` with reason `abort`.
- Default run, abort before `listen.stop`: 0 `reply.end`, then `turn.start` with the next turn id.
- `pytest -m perf`: 50 aborts per blocked step, each abort to `turn.start` in 100 ms or less in process. 100 ms is the length of one server audio frame. The run prints the median and the maximum.
- 20 runs in sequence of the default tests give 0 failures. One run takes 10 s or less.
- The guide labels 100 % of its measured or derived times with a source. It marks each other number as a target or a setting.
- On the board (owner, not Claude): 10 barge-ins while the speaker plays, each logged value from 70 to 260 ms. A value below 70 ms is an audio gap: repeat it. With a 40 ms debounce allowance, 260 ms is 300 ms from the button release. The event queue wait is not measured. OPEN: this needs a real device. It does not block the merge.
