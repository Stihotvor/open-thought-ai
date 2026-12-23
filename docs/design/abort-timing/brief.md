# Brief: abort and barge-in timing

## Overview
Prove that an abort does not wait for the result of a blocked step. Measure the server part. State which numbers only the board can give.

## Analysis
What happens on a press while the device thinks or speaks (`firmware/main/main.c`, `on_press`):
1. The device drops its jitter buffer. The audio in the output DMA (about 90 ms) still plays. The sound stops without the server.
2. The device sends `abort`, then `listen.start`.
3. The server cancels the reply task, sends `reply.end {reason: abort}`, then handles `listen.start` and sends `turn.start`.

So there are two different times:
- **Press to silence.** Device only. This is the 300 ms metric. The firmware already logs it: `barge-in: press to silence N ms (+ debounce)`.
- **Abort to `turn.start`.** Server only. A slow cancel makes the new turn late. No metric exists for it.

Facts about press to silence:
- The board measured 95–98 ms from the press event on 2026-11-16, plus 30–40 ms debounce (`docs/delivery-plan.md`). This was in echo mode, and the firmware changed after that.
- The code agrees. The output DMA holds 90 ms (driver default, `docs/protocol.md`). One 20 ms chunk can be on its way into the DMA.
- `button.c` fires the press event at the **release** of a short press. The clock starts when the app task handles the event. The time that the finger holds the button and the queue wait are not in the number.
- The log is only valid while sound is audible. A press in THINKING, or in an audio gap, logs a small value that looks valid.

What the tests cover today:
- Abort while a fake source blocks, and abort during audio (`test_gateway.py`, `test_session.py`).
- Abort while a device tool waits, then a new turn (`test_device_tools_e2e.py`).
- Abort in the confirm wait, and an abort with an old turn id (`test_qa_confirm_session.py`).
- Abort in the real pipeline while `notify` waits (`test_qa_vad_transcript.py`).

What no test covers:
- Abort while the STT, chat or TTS call of the real `VoicePipeline` blocks.
- Abort while a thread decodes TTS audio.
- The order `reply.end`, `turn.start`, and no old audio after it.
- Abort with an old turn id while a reply is open.
- Any time value for the server part.

Known limits of the server:
- The reply task closes the provider response before it ends, and this close has no time limit (`session.py`, `providers.py`). A slow close delays `turn.start`. No evidence shows that this happens.
- A blocked WebSocket send has no time limit.

## Goals vs. Non-Goals
Goals: close the test gaps, add one opt-in benchmark, write one guide with a source for each number and a board procedure.
Non-goals: a firmware change, a change of the metric, a claim that 300 ms is proven.

## Alternatives Weighed
| Option | Mechanism | Trade-off | Fails when |
|---|---|---|---|
| A. Tests, benchmark, guide (chosen) | Block each step for ever and abort. The order of messages proves that the abort does not wait. A `perf` test measures ms. | No product code. The default run gives no ms value. | A real provider or socket is slow to close. A fake endpoint does not show that. |
| B. A plus a server log line `turn.abort` with the cancel time | `DeviceSession` logs the ms of each abort. | Real numbers from each real run, also in the soak. New log format to test and document. | The owner reads it as the 300 ms metric, which it is not. |
| C. Wall-clock limit in the default run | Assert the abort time in CI. | One simple number in each CI run. | The runner is busy. Issue #93 moved such a benchmark out of the default run for this reason. |

## Key Decisions
- Option A. Option B is a small follow-up if the board run shows slow new turns.
- Prove behaviour with blocked steps, not with a clock. The hang limit is below the product timeouts.
- One small `perf` benchmark stays. Without it, no timing number comes from a test.
- The 300 ms count from the button release. The hold time belongs to the user. `docs/protocol.md` will say this.
- If a test finds a fault, stop and report it before a product change.
- The board run belongs to the owner. The guide gives the steps and the pass limit.
