# Decision: abort and barge-in timing (issue 38)

## Overview
A press during a reply has two times. **Press to silence** is the 300 ms metric. It depends on the device only, so only the board can prove it. **Abort to `turn.start`** is the server part, and tests can measure it.
We add the missing server tests, one opt-in benchmark, and a short guide that names the source of each number. No product code changes.

## Goals and Non-Goals
Goals:
- Prove that an abort does not wait for the result of a blocked STT, chat, TTS or decode step.
- Prove the message order of a barge-in, and that no old audio follows.
- Measure the server part on demand.
- Give the owner a board procedure with a pass limit.

Non-Goals:
- A claim that a test proves 300 ms.
- A firmware change, a new log line, a time limit for the cleanup of a provider response.
- The 24 h soak, the heap target and the reconnect tests (#39).

## Technical Plan
1. Tests run `DeviceSession` with the real `VoicePipeline`, a fake endpoint and a list socket. No network and no real model.
2. One step blocks. The test waits until the step has started, sends `abort` and then `listen.start`, and checks the messages.
3. The step stays blocked until `turn.start` is there. The hang limit is 1 s, so no product timeout can end the step first.
4. Turn 2 then runs to its end. This gives late audio of turn 1 the time to appear.
5. A `perf` test repeats the abort 50 times per blocked step, prints the median and the maximum, and fails above 100 ms.
6. The guide marks each other number as a target or setting. It lists each measured or derived time with one label: **test**, **calculated**, **board, 2026-11-16** or **needs a device**.

### Sources of the timing numbers
| Number | Value | Source |
|---|---|---|
| Abort to `turn.start`, server in process | measured in the build | test (`pytest -m perf`). Not the 300 ms metric. |
| Audio left in the DMA after a press | about 90 ms, plus at most one 20 ms chunk | calculated from the firmware |
| Button debounce | 20 to 30 ms after a clean release, plus contact bounce. The pass limit allows 40 ms. | calculated from the firmware |
| Press event to silence | 95 to 98 ms | board, 2026-11-16, echo mode. Old firmware: run it again. |
| Release to silence, 300 ms or less, with the current firmware and a real reply | none yet | needs a device |
| Finger down to silence | none yet, the hold time is not in the log | needs a device and a sound recorder |
| Press to `turn.start` over Wi-Fi | none yet | needs a device and a new firmware log line. The current logs cannot give it. |

## Alternatives Considered
- **A. Tests, benchmark and guide (chosen).** It gives up a server number from real runs.
- **B. A plus a `turn.abort` log line.** It shows slow aborts in real runs and in the soak. It adds a log format to keep. Propose it later if the board run shows late new turns.
- **C. A wall-clock limit in the default run.** Issue #93 moved such a benchmark out, because a busy runner made it fail. Rejected.

Override points for G1:
- The 300 ms count from the button **release**, because the firmware reacts to the release. If they must count from finger down, the firmware must react to the press down. That is a separate issue, because a long hold opens the setup mode.
- The board run does not block the merge. It joins the manual test list of the owner.

## Detailed Implementation
- `server/tests/test_abort_timing.py` (new). It reuses `fakes.py` and `fake_endpoint.py`.
  - One parametrised test for the blocked steps: STT call, chat call, TTS call, TTS decode. The endpoint handler blocks on an `asyncio.Event`. The decode blocks its thread on a `threading.Event`. The test releases it after `turn.start` and also in `finally`, because `asyncio.run` waits for the thread at exit.
  - Expected messages for turn 1: exactly one `reply.end` with reason `abort`, then directly `turn.start` with turn 2. After turn 2 is complete: 0 audio frames of turn 1 after its `reply.end`.
  - After `abort` and before `listen.start`: the last message is that `reply.end`, and the saved reply task is done. So the test fails if the server ignores `abort`.
  - One test for an abort during audio, with the same checks. Turn 1 has audio longer than the 1.5 s start credit. The abort follows its first frame. Turn 2 has short audio, so it needs no new credit.
  - The same test without the `abort` message: `listen.start` alone also ends the reply with reason `abort`.
  - After `turn.start`, the abort-during-audio test sends a real `audio.credit` message. It wakes a leaked turn 1, so the check for old audio can fail.
  - One test for an abort with an old turn id during an open reply: that reply goes on and ends with `done`.
  - One test for an abort before `listen.stop`: no `reply.end`, then `turn.start` with the next turn id.
  - One `perf` test for the four blocked steps. Each repeat uses a new session, a new pipeline and a new block. So no turn limit and no provider rate limit applies. The clock starts after the step reports that it is blocked. The step is released after `turn.start`, so no thread stays in the pool.
- `docs/guides/abort-timing.md` (new). The table above with the measured server value, the machine and the date. The board procedure:
  - One cycle: (1) press, (2) ask for a long answer, (3) press, (4) wait for the sound, (5) press briefly while sound is audible. Step 5 is the barge-in, and it starts the next turn. So the next cycle starts at step 2.
  - Do 10 barge-ins. Start at most one turn per 10 s, because the server allows 6 turns per minute (`OTA_TURNS_PER_MINUTE`).
  - Read `barge-in: press to silence N ms (+ debounce)` on the serial monitor. Pass: each N is 260 ms or less. A `still playing after 500 ms` line is a failure.
  - Discard and repeat each N below 70 ms. The full DMA holds 90 ms, so a smaller N means that the press hit an audio gap. The firmware logs no gap warning after a barge-in. The value 70 ms is calculated: 90 ms minus one 20 ms chunk. Confirm it on the board.
  - An N near 260 ms does not prove 300 ms, because the event queue wait is not in N.
  - Optional: a sound recorder near the board gives the time from the click of the button.
- `docs/protocol.md` (modify, section "Abort and barge-in"). The DMA is not flushed: about 90 ms still play. The metric counts from the release of the button. "Metric M5" becomes the M6 abort goal.
- `docs/guides/user-guide.md` and `docs/delivery-plan.md` (modify). Add the abort timing run to the manual tests of the owner, with a link to the guide.

### Limits
- The abort during a device tool wait has a test already: `test_abort_during_the_wait` in `test_device_tools_e2e.py`. QA added one with the 1 s hang limit.
- Abort during audio means an abort while turn 1 waits for credit. The tests do not cover an abort during the pacing sleep.
- Each provider step blocks before its response starts. The tests do not cover an abort in the middle of a response body.
- A fake endpoint closes at once. The tests do not show a provider that is slow to close, or a blocked WebSocket send.
- If a test finds a product fault, stop and report it. Do not change product code without approval.
