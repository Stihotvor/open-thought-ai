# QA cases: retention job (issue #37)

### QA-001 Cleanup leaves no old conversation
- Covers: Success Metric 1
- Type: functional
- Given retention_days 90, 40 conversations started 120 days ago and 10 started 5 days ago, each with 4 turns
- When the retention run finishes
- Then 0 conversations older than 90 days remain, the 10 new conversations keep all 40 turns, and 0 turns point to a missing conversation

### QA-002 Batches never exceed 500 rows
- Covers: Success Metric 2, Edge Case 2
- Type: performance
- Given 1500 conversations started 200 days ago and retention_days 90
- When the retention run finishes
- Then 1500 are deleted in exactly 3 batches of 500 rows each

### QA-003 Second run deletes nothing
- Covers: Success Metric 3
- Type: functional
- Given the run in QA-002 just finished
- When the retention run starts again
- Then it reports status ok with 0 deleted

### QA-004 Coverage of the new module
- Covers: Success Metric 4
- Type: functional
- Given the unit tests for the retention module
- When the test suite runs with coverage
- Then coverage of the retention module is at least 90%

### QA-005 Gate and integration suites
- Covers: Success Metric 5
- Type: functional
- Given a machine with no Docker and no OTA_TEST_DATABASE_URL
- When gate.sh runs
- Then it passes and the Postgres integration tests show as skipped

### QA-006 Integration suite on Postgres 16
- Covers: Success Metric 5
- Type: functional
- Given OTA_TEST_DATABASE_URL points to a throw-away Postgres 16 container
- When the integration tests run
- Then all pass

### QA-007 Empty database
- Covers: Edge Case 1
- Type: edge
- Given 0 conversations and retention_days 90
- When the retention run starts
- Then status is ok, deleted is 0, and the CLI exits 0

### QA-008 Exactly 500 old rows
- Covers: Edge Case 2
- Type: edge
- Given 500 conversations started 200 days ago and retention_days 90
- When the retention run finishes
- Then 500 are deleted and 0 old conversations remain

### QA-009 Exactly 501 old rows
- Covers: Edge Case 2
- Type: edge
- Given 501 conversations started 200 days ago and retention_days 90
- When the retention run finishes
- Then 501 are deleted over 2 batches (500 and 1)

### QA-010 Conversation exactly at the cutoff stays
- Covers: Edge Case 3
- Type: edge
- Given retention_days 30 and one conversation whose time equals the run cutoff exactly, plus one conversation 1 second older
- When the retention run finishes
- Then the older one is deleted and the one at the cutoff stays

### QA-011 retention_days changed between runs
- Covers: Edge Case 4
- Type: functional
- Given retention_days 90 and one conversation started 60 days ago, with a first run done and the conversation kept
- When the owner sets retention_days to 30 and the job runs again with no server restart
- Then that conversation is deleted

### QA-012 ended_at set is used
- Covers: Edge Case 5
- Type: edge
- Given retention_days 30 and a conversation started 100 days ago and ended 10 days ago
- When the retention run finishes
- Then the conversation stays

### QA-013 ended_at null uses started_at
- Covers: Edge Case 5
- Type: edge
- Given retention_days 30 and a conversation started 100 days ago with ended_at empty
- When the retention run finishes
- Then the conversation is deleted

### QA-014 Old conversation locked by a turn insert
- Covers: Edge Case 6
- Type: edge
- Given an old conversation with 3 turns and another open transaction that holds its row while it adds a turn
- When the retention run starts
- Then the run does not fail, the locked conversation is skipped, and no orphan turn exists

### QA-015 Settings row missing
- Covers: Edge Case 7
- Type: failure
- Given the settings table has 0 rows and 20 old conversations exist
- When the retention run starts
- Then status is skipped, 0 are deleted, a warning is logged, and the CLI exits 0

### QA-016 Batch fails midway
- Covers: Failure Mode 1
- Type: failure
- Given 1500 old conversations and the database rejects the 3rd batch with a non-timeout error
- When the retention run starts
- Then status is failed, 1000 stay deleted, the 3rd batch is rolled back, only the error class name is logged, and the CLI exits 1

### QA-017 Next run continues after failure
- Covers: Failure Mode 1
- Type: failure
- Given the state after QA-016 with the database healthy again
- When the retention run starts
- Then the remaining 500 are deleted and status is ok

### QA-018 Statement timeout halves the batch
- Covers: Failure Mode 1
- Type: failure
- Given a batch of 500 hits the statement timeout
- When the job retries
- Then it retries with 250, then smaller sizes down to a floor of 10, and statement_timeout is never raised

### QA-019 Timeout at the floor
- Covers: Failure Mode 1
- Type: failure
- Given a batch of 10 also hits the statement timeout
- When the job retries
- Then status is failed, earlier committed batches stay, and the log holds the class name only

### QA-020 Postgres is down
- Covers: Failure Mode 2
- Type: failure
- Given the server runs with OTA_DATABASE_URL set and Postgres is stopped
- When the daily run fires
- Then the failure is logged with the class name, the server keeps answering requests, and the next run is scheduled in 24 h

### QA-021 Two runs at the same time
- Covers: Failure Mode 3
- Type: failure
- Given 1500 old conversations and two runs start together
- When both finish
- Then the total deleted across both is 1500, no error is raised, and one run may report busy

### QA-022 Busy lock returns at once
- Covers: Failure Mode 3
- Type: edge
- Given another session holds the retention lock
- When a run starts
- Then it returns status busy with 0 deleted without waiting, and the CLI exits 0

### QA-023 Migrate not blocked by retention
- Covers: Technical Constraint 4
- Type: edge
- Given a retention run holds its lock
- When migrate starts on the same schema
- Then migrate takes its own lock without waiting

### QA-024 Delete plan has no sort
- Covers: Technical Constraint 3
- Type: performance
- Given an instance with the conversation time index
- When the plan of the batch delete is read without running it
- Then the plan has no Sort node

### QA-025 500 conversations with 200 turns in 10 s
- Covers: Technical Constraint 3
- Type: performance
- Given the app role with statement_timeout 10s and 500 old conversations with 200 turns each
- When one batch of 500 runs
- Then it ends with no timeout and the elapsed time is recorded in the QA results (OPEN: no pass limit besides 10 s)

### QA-026 Dry run deletes nothing
- Covers: Self-answered 3
- Type: functional
- Given 120 old conversations
- When the owner runs ota-retention --dry-run
- Then the output shows a count of 120, 0 rows are deleted, and the exit code is 0

### QA-027 Dry run on empty database
- Covers: Self-answered 3
- Type: edge
- Given 0 conversations
- When the owner runs ota-retention --dry-run
- Then the count is 0 and the exit code is 0

### QA-028 CLI without database URL
- Covers: Decision refinement, Failure Mode 2
- Type: failure
- Given OTA_DATABASE_URL is not set
- When the owner runs ota-retention
- Then it prints a short message that names OTA_DATABASE_URL and exits 1

### QA-029 Unknown CLI option
- Covers: Decision rule 8
- Type: failure
- Given a normal setup
- When the owner runs ota-retention --force
- Then the CLI rejects the option, deletes nothing, and exits with a non-zero code

### QA-030 Server without database URL runs no loop
- Covers: Decision rule 9
- Type: edge
- Given OTA_DATABASE_URL is not set
- When the server starts and 25 h pass on a fake clock
- Then no retention run happens

### QA-031 Loop timing
- Covers: Decision rule 9
- Type: functional
- Given the server starts with OTA_DATABASE_URL set and a fake clock
- When the clock moves 60 s, then 24 h more
- Then the first run happens at 60 s and the second at 24 h after the first, and not before

### QA-032 Loop survives an exception
- Covers: Decision rule 9, Failure Mode 2
- Type: failure
- Given the first run raises a RuntimeError
- When 24 h pass
- Then the error class name is logged, the server is up, and the second run happens

### QA-033 Shutdown cancels the loop
- Covers: Decision rule 9
- Type: functional
- Given the loop waits for its next run
- When the server shuts down
- Then the loop task ends and no run starts afterwards

### QA-034 Logs hold counts only
- Covers: Technical Constraint 7
- Type: security
- Given a run that deletes 30 conversations whose text is "secret-token-xyz" and the database URL has password "pw123"
- When the run ends and the log is read
- Then the log has one line with status ok and deleted 30, and holds neither "secret-token-xyz" nor "pw123" nor the URL

### QA-035 Failure log hides URL
- Covers: Technical Constraint 7, Failure Mode 1
- Type: security
- Given a failed run with a wrong password "pw123" in the URL
- When the log is read
- Then it holds the error class name only, with no URL and no password

### QA-036 Other tables untouched
- Covers: Self-answered 4
- Type: functional
- Given 1 tool with seen_at 60 days old, 1 settings row, 1 old conversation
- When the retention run finishes
- Then the tool and settings rows are unchanged and only the conversation is deleted

### QA-037 Retention_days at the lower bound
- Covers: Business Goals
- Type: edge
- Given retention_days 1, one conversation 25 h old and one 23 h old
- When the retention run finishes
- Then the 25 h conversation is deleted and the 23 h one stays

### QA-038 Retention_days at the upper bound
- Covers: Business Goals
- Type: edge
- Given retention_days 3650 and a conversation 3651 days old and one 3649 days old
- When the retention run finishes
- Then only the 3651 day conversation is deleted

### QA-039 Invalid retention_days is rejected
- Covers: Business Goals
- Type: failure
- Given the owner tries to store retention_days 0, then 3651
- When each value is saved
- Then the database rejects both and the run never sees them

### QA-040 App role needs no extra privilege
- Covers: Technical Constraint 1
- Type: security
- Given the app role with DML only and no CREATE
- When the retention run starts
- Then it deletes old conversations with no permission error

### QA-041 Qdrant purge deferred
- Covers: Decision rule 12, Open design question 2
- Type: functional
- Given the docs after the change
- When the owner reads the data model retention section
- Then it states that the memory point purge is deferred and lists the job rules

### QA-042 Owner note in db guide
- Covers: Decision rule 12
- Type: functional
- Given the db setup guide after the change
- When the owner reads the retention note
- Then it covers --dry-run, optional cron, and taking pg_dump -n before a first run on a long backlog

### QA-043 Server restart catches up
- Covers: Decision Consequences
- Type: edge
- Given the server was stopped for 5 days and 200 conversations became old
- When the server starts and 60 s pass
- Then the first run deletes the 200 conversations

### QA-044 Deleted turn count after cascade
- Covers: Success Metric 1
- Type: edge
- Given 1 old conversation with 200 turns
- When the retention run finishes
- Then 0 turns for that conversation remain and the deleted count is 1
