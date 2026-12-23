# QA cases: abort and barge-in timing (issue 38)

The hang limit is 1 s. "Turn 1" and "turn 2" are the turn ids in `turn.start`.

### QA-001 Abort while STT, chat or TTS call does not answer
- Covers: T1; Metric "default run, 1 s hang limit"; Edge "waits for STT, chat model, TTS"; Failure "provider does not answer", "product timeout ends the step"
- Type: failure
- Given turn 1 with language `pl` is blocked, in turn, in the STT, chat and TTS call, and the provider does not answer
- When the device sends `abort` with turn 1 and then `listen.start`
- Then within 1 s per message the server sends one `reply.end` (turn 1, `abort`) on the `abort` alone, then `turn.start` (turn 2), while the provider call is still unanswered and has been cancelled; the run fails if the abort waits for the provider

### QA-002 Abort while TTS audio is decoded
- Covers: T1; Metric "TTS decode"; Edge "worker thread decodes TTS audio"
- Type: edge
- Given the audio decode of turn 1 is blocked and cannot be cancelled
- When the device sends `abort` with turn 1 and then `listen.start`
- Then `turn.start` (turn 2) arrives within 1 s before the decode ends, and after the decode ends and turn 2 completes there are 0 audio frames of turn 1 after its `reply.end`

### QA-003 Abort while a device tool is pending
- Covers: Edge "waits for a device tool"; decision "Limits" (existing test)
- Type: edge
- Given turn 1 sent `tool.call` id 1 `get_status` and the device sends no `tool.result` (limit 2 s)
- When the device sends `abort` with turn 1
- Then within 1 s the server sends exactly one `reply.end` (turn 1, `abort`)

### QA-004 Barge-in while the server sends audio
- Covers: T1; Metric "abort of an open reply"; Edge "while the server sends audio", "`listen.start` follows at once"; Failure "audio after `reply.end`", "two end messages or none"
- Type: functional
- Given turn 1 has a 2.0 s reply and the server sent its start credit (48 000 bytes) and waits for more
- When the device sends `abort` with turn 1, `listen.start` at once, and after `turn.start` an `audio.credit` of 48 000 bytes
- Then there is exactly 1 `reply.end` (turn 1, `abort`), the next message is `turn.start` (turn 2), and there are 0 audio frames of turn 1 after that `reply.end`, also after turn 2 ends

### QA-005 New turn during a reply without an abort
- Covers: T1; Edge "`listen.start` during a reply without an abort"
- Type: edge
- Given turn 1 sends a 2.0 s reply and at least 1 audio frame is out
- When the device sends `listen.start` with no `abort`
- Then turn 1 gets exactly 1 `reply.end` with reason `abort`, then `turn.start` (turn 2), and no later audio frame of turn 1

### QA-006 Abort with an old turn id
- Covers: T1; Metric "old turn id"; Edge "old turn id"
- Type: failure
- Given turn 1 is complete and the reply of turn 2 is open with its STT call blocked
- When the device sends `abort` with turn 1 and the STT call then answers
- Then turn 2 ends with `reply.end` reason `done`, and 0 `reply.end` messages have reason `abort`

### QA-007 Abort before the button release is reported
- Covers: T1; Metric "abort before `listen.stop`"; Edge "abort before `listen.stop`"
- Type: edge
- Given turn 1 listens and the server got no `listen.stop`
- When the device sends `abort` with turn 1 and then `listen.start`
- Then the server sends 0 `reply.end` and then `turn.start` (turn 2)

### QA-008 Default run is stable and bounded
- Covers: T1; Metric "20 runs, 0 failures, 10 s or less"; Failure "a test hangs"; constraint "no wall-clock assertion, no real model, database or Docker"
- Type: performance
- Given a synced project with no API key, no database and no Docker
- When the abort timing tests of the default run are started 20 times in sequence, each with an outer limit of 10 s
- Then all 20 runs pass with 0 failures, the benchmark is not run, and a step that never answers ends as a failed test, not a hang

### QA-009 Benchmark of abort to turn.start
- Covers: T1; Metric "`pytest -m perf`"
- Type: performance
- Given the same machine and project
- When `uv run --directory server pytest -m perf -s tests/test_abort_timing.py` runs
- Then it passes and prints a median and a maximum for each of STT, chat, TTS call and TTS decode over 50 aborts each, with every abort to `turn.start` at 100 ms or less

### QA-010 Guide gives a source for each number
- Covers: T2; Metric "100 % of measured or derived times"; Failure "server number taken as proof of 300 ms"
- Type: functional
- Given `docs/guides/abort-timing.md`
- When a reader checks all of its times
- Then 100 % of measured or derived times have one label (test, calculated, board 2026-11-16, needs a device); 300, 260, 70, 100, 40 and 500 ms and 6 turns per minute are marked target or setting; 4 server rows show median, maximum, machine and date; and the guide says they are not the 300 ms device metric

### QA-011 Protocol and owner test lists are correct
- Covers: T2; Business Goal "which part of the claim is proven"; decision doc corrections
- Type: functional
- Given the edited `docs/protocol.md`, `docs/guides/user-guide.md` and `docs/delivery-plan.md`
- When a reader checks "Abort and barge-in" and the two manual test lists
- Then the protocol says the DMA is not flushed (about 90 ms still play), counts from button release and names the M6 abort goal instead of "Metric M5", and both lists link to `abort-timing.md`

### QA-012 Owner: 10 barge-ins on the board (does not block the merge)
- Covers: T2; Metric "on the board"; Business Goal "300 ms or less"
- Type: performance
- Given OWNER CASE, needs a real device: current firmware, `OTA_PIPELINE=voice`, serial monitor open, a long reply audible, at most 1 turn per 10 s
- When the owner presses briefly while sound plays, 10 times
- Then each `barge-in: press to silence N ms` value is 70 to 260 ms (below 70 ms: discard and repeat) and no `still playing after 500 ms` line appears. OPEN: needs a real device; the event queue wait is not in N, so this does not fully prove 300 ms. Does not block the merge.
