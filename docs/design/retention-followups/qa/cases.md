# QA cases: retention follow-ups (issue #95)

Database for all database cases: Postgres 16 given by `OTA_TEST_DATABASE_URL`.

### QA-001 Backlog above the audit limit goes in one run
- Covers: Success Metric 1; Edge Case 1; Constraint 2; T1 (A)
- Type: functional
- Given 2100 expired conversations and batch size 10 (210 batches)
- When the retention job runs once
- Then it reports 2100 deleted and 0 expired conversations remain

### QA-002 Each catch-up transaction holds at most 500 rows
- Covers: Constraint 2 (transaction size)
- Type: performance
- Given 1201 expired conversations and batch size 500
- When the retention job runs once
- Then three committed delete transactions remove 500, 500 and 201 rows

### QA-003 A failed run keeps its committed batches
- Covers: Constraint 2 (`failed` run)
- Type: failure
- Given 30 expired conversations, batch size 10, and a database error injected on the second delete batch
- When the retention job runs once
- Then the run ends `failed`, 10 conversations are deleted and 20 remain

### QA-004 The next run finishes the rest of a failed run
- Covers: Constraint 2 (rest goes to the next run)
- Type: failure
- Given the 20 expired conversations left by QA-003 and no injected error
- When the retention job runs again
- Then it ends `ok` with 20 deleted and 0 remain

### QA-005 A busy run leaves the backlog
- Covers: Constraint 2 (`busy` run)
- Type: edge
- Given 30 expired conversations while another retention run is still active
- When a second run starts
- Then the second run ends `busy` and deletes 0 conversations

### QA-006 Repeated run on an empty backlog
- Covers: Constraint 2 (negative, repeated action)
- Type: edge
- Given 0 expired conversations and 3 conversations that are not expired
- When the retention job runs twice
- Then each run ends `ok` with 0 deleted and the 3 conversations remain

### QA-007 Turn insert after the delete fails with 23503
- Covers: Success Metric 2; Edge Case 2; T1 (B)
- Type: failure
- Given 1 expired conversation and a retention run paused before it commits the delete of that row
- When a second connection inserts a turn into that conversation and the run then commits
- Then the insert raises exactly one `ForeignKeyViolation` (SQLSTATE 23503), the run ends `ok`, and 0 orphan turns exist

### QA-008 The blocked insert is proven and cannot hang
- Covers: Failure Mode 2
- Type: failure
- Given the paused run of QA-007 and a wait deadline below the 10 s statement timeout
- When the turn insert starts on the second connection
- Then `pg_blocking_pids` shows the retention connection blocks it before the deadline, else the test fails

### QA-009 Uncommitted turn insert makes the job skip the row
- Covers: Success Metric 3; Edge Case 3; T1 (C)
- Type: edge
- Given 2 expired conversations, one with an uncommitted turn insert on another connection, and batch size 10
- When the retention job runs once
- Then it ends `ok` with 1 deleted and the conversation with the insert remains

### QA-010 The skipped conversation goes in the next run with its turns
- Covers: Success Metric 3; Edge Case 3; Failure Mode 1
- Type: functional
- Given the state after QA-009 and the turn insert now committed
- When the retention job runs again
- Then it ends `ok` with 1 deleted, raises no 23503, and 0 turns remain

### QA-011 Delete of conversations with turns raises no 23503
- Covers: Failure Mode 1
- Type: functional
- Given 1 expired conversation with 3 committed turns
- When the retention job runs once
- Then it ends `ok` with 1 deleted, raises no error, and 0 turns remain

### QA-012 Data model doc states the rules
- Covers: Business Goal 1; Constraint 3; T1 docs
- Type: functional
- Given `docs/data-model.md`, section "Retention and deletion"
- When the owner reads it
- Then it states: no batch limit for conversations, a locked row goes in a later batch or run, 23503 occurs only on the turn insert side, and the future turn writer must handle it

### QA-013 Setup guide warns the owner to back up
- Covers: Business Goal 1; T1 docs
- Type: functional
- Given `docs/guides/db-setup.md`, section "Retention job"
- When the owner reads it
- Then it states the first run starts 60 s after server start, has no batch limit, and `pg_dump` must run before server start after a long backlog

### QA-014 Gate and Postgres tests pass
- Covers: Success Metric 4; Constraint 5; Business Goal 2; T1 done_when
- Type: functional
- Given `OTA_TEST_DATABASE_URL` points to Postgres 16
- When `server/scripts/gate.sh` and the new retention race tests run
- Then the gate exits 0 and the tests report 3 passed, 0 skipped

### QA-015 A batch limit breaks the catch-up test
- Covers: Business Goal 2
- Type: failure
- Given a temporary local edit that limits the conversation phase to 200 batches
- When the catch-up test (2100 rows, batch size 10) runs
- Then it fails with 2000 deleted instead of 2100 (restore the edit afterwards)

### QA-016 Waiting on locked rows breaks the insert-first test
- Covers: Business Goal 2
- Type: failure
- Given a temporary local edit that removes `SKIP LOCKED` from the delete
- When the insert-first test runs
- Then it fails within its deadline instead of passing or hanging (restore the edit afterwards)

### QA-017 The change holds tests and docs only
- Covers: Constraint 1; Constraint 4
- Type: security
- Given the finished branch compared with `origin/main` at e7e9cfa
- When the list of changed files is read
- Then 0 production code files changed, including hub and reconnect code, and no Qdrant code or new dependency was added
