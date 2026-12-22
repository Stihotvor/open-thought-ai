# QA cases: reconnect and server restart (issue 39)

Audio is PCM, 16-bit, mono, 16 000 Hz: 1 s is 32 000 bytes.

### QA-001 Socket drops while the server listens
- Covers: T1, Edge 1, Failure "audio or history from the old connection appears in the new one"
- Type: failure
- Given device A has finished turn 1 ("my name is Ola"), then sent `listen.start` and 32 000 bytes of 0x11, with no `listen.stop`, and its socket dropped
- When device A reconnects with the same token and completes a turn with 16 000 bytes of 0x22
- Then the reply is built from an empty history and exactly the 16 000 bytes of 0x22

### QA-002 Socket drops while the server speaks
- Covers: T1, Edge 2, Failure "old reply task or reply source keeps running"
- Type: failure
- Given an endless reply is playing (`reply.start` and 1 audio frame received)
- When the device closes the socket without `abort`
- Then the reply source is closed in 2 s or less (the 10 s credit timeout is not what closes it), and a new connection then completes a full turn

### QA-003 New connection replaces a session in the middle of a reply
- Covers: T1, Edge 3, Failure "old reply task or reply source keeps running", Failure "audio or history from the old connection appears in the new one"
- Type: functional
- Given connection 1 is receiving an endless reply filled with byte 0x11
- When connection 2 connects with the same token and connection 1 answers the close
- Then connection 1 gets close code 4000, its reply source is closed in 2 s or less, and a turn on connection 2 (16 000 bytes of 0x22) returns no 0x11 byte

### QA-004 Old session ends after the new one took the slot
- Covers: T1, Edge 4, Failure "old session releases the slot of the new session"
- Type: edge
- Given connection 2 has replaced connection 1, and the session of connection 1 has fully ended only after that
- When connection 3 connects with the same token
- Then connection 2 gets close code 4000 (the server still held it as the live session)

### QA-005 SIGTERM with a live device in the middle of a reply
- Covers: T2, Edge 5, Failure "shutdown sends a stop code", Failure "server does not exit", Metric "exit in 10 s or less"
- Type: failure
- Given a real server process in echo mode. The device sent 64 000 bytes and `listen.stop`, got `reply.start` and 1 audio frame, grants no credit, and has no `reply.end`
- When the process gets SIGTERM
- Then the device gets close code 1012 (not 4000, 4401 or 4426) with no `reply.end`, and the process exits in 10 s or less with no traceback on stderr
- OPEN: the requirements allow 10 s, but `decision.md` and T2 require 5 s or less. Confirm which limit is the pass criterion.

### QA-006 Restart on the same port
- Covers: T2, Failure "new process cannot use the same port"
- Type: functional
- Given the server of QA-005 has exited after listening on a port, for example 50123
- When a new process starts on port 50123 and the device connects with the same token and sends 16 000 bytes
- Then one echo turn completes with turn id 1 and `reply.end {reason: done}`

### QA-007 Wrong token does not replace the live session
- Covers: T1, protocol "a new authenticated connection replaces the old session" (negative case, beyond the issue)
- Type: security
- Given device A is connected and idle
- When a second client connects 3 times with the token `wrong-token-0000000000000000000000000000`
- Then device A stays connected and completes a turn with 16 000 bytes, while each wrong attempt is refused (4401)

### QA-008 The new tests are fast, stable and cannot hang
- Covers: T1, T2, Metric "30 s or less in total", Metric "10 runs, 0 failures", Metric "each edge case has at least one test", Failure "a test hangs"
- Type: performance
- Given the two new test files (QA-001 to QA-006 behaviour), with no database, no Docker and a deadline on every wait
- When they run 10 times in sequence, each run limited to 30 s in total
- Then all 10 runs pass with 0 failures
