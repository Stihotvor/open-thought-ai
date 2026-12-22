# Decision: reconnect and server restart tests

## Overview
Two new test files close the gaps that `brief.md` lists. No product code changes.

## Goals and Non-Goals
Goals: prove the reconnect and restart behaviour that `docs/protocol.md` and `docs/security.md` describe.
Non-goals: firmware, soak, timing, heap, retention, database code.

## Technical Plan
1. Reconnect tests run in process, with `TestClient` and a fake reply source.
2. The restart test runs a real uvicorn process in echo mode, without a database.
3. Every wait has a deadline. The process is killed in a `finally` block.

## Alternatives Considered
- A. In process only: it cannot see the real shutdown. Rejected.
- C. Compose restart: too slow and needs Docker. Rejected.
- Chosen: B for the restart. It does not prove behaviour with PostgreSQL. The manual test of the owner covers that.

## Detailed Implementation

### Rules for both files
- Each wait has a deadline. A broken server must fail the test, not hang the gate. `WebSocketTestSession.receive` has no timeout, so the test reads through a bounded helper (a thread with a time limit). The helper also wraps `connect`, `speak`, `reply_messages` and `close_code`.
- The turn limit (burst 3) stays across reconnects. The audio and history test needs 4 turns, so it sets `gateway.slot.turns` to a bucket with burst 4. The other tests use at most 3 turns.
- A reply that must be "in the middle" uses an endless or stalled source. A source close must happen in 2 s or less, well before the 10 s credit timeout.

### `server/tests/test_reconnect.py` (new)
It reuses the helpers of `test_gateway.py` (`client`, `env`, `connect`, `speak`, `reply_messages`).

| Test | Proof |
|---|---|
| Disconnect or replacement while the server speaks (parametrized) | The endless source closes in 2 s or less. For a replacement, the test reads the old socket until close code 4000, then closes it (the device's close reply), because `TestClient` delivers no disconnect before that. The test then sets the source to echo, and a new connection runs a full turn. |
| Old session ends after the replacement | The test closes the first socket and waits (spy on `DeviceSession.close`) until the old session has ended. Then a third connection closes the second with 4000. |
| Audio and history after a reconnect | A recording source yields text. Turn 2 of the old connection has a non-empty history. The old connection then drops while the server listens. The new connection gets an empty history, and its audio equals only the new bytes, which differ from the old bytes. |

### `server/tests/test_server_restart.py` (new)
It starts `uvicorn ota_server.main:create_app --factory` with `command()` and `child_env()` from `test_qa_logging.py`. It does not reuse `server()`, which sends SIGINT and hides the process.
- The process runs with `cwd=tmp_path`, so it reads no `.env` file. The test removes each `OTA_*` variable and sets the device id and the real token hash.
- The client is `websockets` (already installed by `uvicorn[standard]`, no new dependency) with `proxy=None` and timeouts.
- The first start uses port 0. The second start uses the same port and its own stderr file. A `finally` block kills both processes.

One test function:
1. Send 2 s of audio and grant no credit. Wait for `reply.start` and one audio frame. The test fails if it reads a `reply.end` at any point on this connection.
2. Send SIGTERM. The device gets close code 1012. This is not a stop code (4000, 4401, 4426) of `link.c`.
3. The process exits in 5 s or less with return code `-SIGTERM`. Stderr has "Application shutdown complete" and no "Traceback".
4. Start again on the same port. The same token connects, and one echo turn with 0.5 s of audio completes with turn id 1.

### Limits
- `TestClient` cannot show a half-open socket that never answers the close.
- The restart test does not use PostgreSQL or a model provider.

### If a test fails
A failure shows a product fault. Stop and report it. Do not change product code without approval.
