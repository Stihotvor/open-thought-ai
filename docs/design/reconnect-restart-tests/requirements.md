# Requirements: reconnect tests and server restart test (issue 39)

## Business Goals
- The owner gets automated proof that a device can reconnect and that a server restart does not stop the device for good.
- This is the M6 hardening item in `docs/delivery-plan.md`. It comes before the manual reconnect and restart tests.

## Technical Constraints
- Python, pytest, `server/tests` only. Add only the tests that are missing.
- Do not change retention or database purge code (issue 95 runs in parallel).
- No new dependency. No database and no Docker for the new tests.
- The tests run in the existing gate (`server/scripts/gate.sh`) and in CI.
- Out of scope: firmware reconnect (`firmware/main/link.c`), the 24 h soak, the abort timing and the heap target.

## Edge Cases
- The socket drops while the server listens (audio sent, no `listen.stop`).
- The socket drops while the server speaks.
- A new connection replaces a session in the middle of a reply.
- The old session ends after the new one took the slot.
- The server stops while a device is in the middle of a reply.

## Failure Modes
- The old reply task or reply source keeps running after the disconnect.
- Audio or history from the old connection appears in the new one.
- The old session releases the slot of the new session.
- The shutdown sends a close code that stops the device (4000, 4401, 4426).
- The server does not exit, or the new process cannot use the same port.
- A test hangs. Every wait must have a deadline.

## Success Metrics
- Each edge case above has at least one test that fails if the behaviour breaks.
- The server process exits in 10 s or less after SIGTERM with a live device.
- The new test files run in 30 s or less in total.
- 10 runs in sequence of the new files give 0 failures.
