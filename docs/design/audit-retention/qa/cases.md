# QA cases: audit-retention (issue #97)

### QA-001 Old rows are deleted
- Covers: Success Metric 1 (0 old rows, 100% newer rows intact)
- Type: functional
- Given setting 365 days, 40 rows aged 400 days and 60 rows aged 10 days
- When the retention run executes on Postgres 16
- Then 0 rows older than 365 days remain and all 60 newer rows remain

### QA-002 Batch cap of 500 on 1500 rows
- Covers: Success Metric 2 (batch size), Edge Case 1500 rows
- Type: performance
- Given 1500 rows aged 400 days and setting 365
- When the retention run executes
- Then 3 batches of 500 rows delete 1500 rows in total, one empty batch follows, and no batch exceeds 500

### QA-003 Second run deletes nothing
- Covers: Success Metric 3
- Type: functional
- Given QA-001 finished
- When the retention run executes again at once
- Then 0 rows are deleted and the status is ok

### QA-004 Direct statements refused
- Covers: Success Metric 4, Constraint 2
- Type: security
- Given the migration is applied and the app role is connected
- When the app role runs DELETE, UPDATE and TRUNCATE on the audit table, one after the other
- Then 3 of 3 statements fail with permission denied

### QA-005 Floor of 30 days
- Covers: Success Metric 5, Constraint 9
- Type: security
- Given setting 30 and 20 rows aged 29 days
- When the retention run executes
- Then 100% of the 20 rows stay

### QA-006 Empty table
- Covers: Edge Case empty table
- Type: edge
- Given an empty audit table and setting 365
- When the retention run executes
- Then 0 rows are deleted and the status is ok

### QA-007 Exactly 500 old rows
- Covers: Edge Case 500 rows
- Type: edge
- Given 500 rows aged 400 days and setting 365
- When the retention run executes
- Then 500 rows are deleted and 0 old rows remain

### QA-008 501 old rows
- Covers: Edge Case 501 rows
- Type: edge
- Given 501 rows aged 400 days and setting 365
- When the retention run executes
- Then 501 rows are deleted over 2 batches

### QA-009 Row at the cutoff stays
- Covers: Edge Case strict cutoff
- Type: edge
- Given setting 365 and one row whose age is exactly 365 days at the cutoff time
- When the retention run executes
- Then that row stays

### QA-010 Setting changed between runs
- Covers: Edge Case setting change
- Type: edge
- Given 10 rows aged 100 days, setting 365, and a first run that deleted 0 rows
- When the setting is changed to 90 and the run executes again
- Then the 10 rows are deleted

### QA-011 Settings row missing
- Covers: Edge Case missing settings row
- Type: failure
- Given the settings row is removed and 10 rows aged 400 days exist
- When the retention run executes
- Then the status is skipped, a warning is logged, and 10 rows stay

### QA-012 Order by time, not by id
- Covers: Edge Case id order differs from ts order
- Type: edge
- Given row id 1 aged 5 days and row id 2 aged 400 days, setting 365
- When the retention run executes
- Then row id 2 is deleted and row id 1 stays

### QA-013 Two runs at the same time
- Covers: Edge Case concurrent runs
- Type: edge
- Given 1500 rows aged 400 days
- When 2 runs start at the same moment
- Then the total deleted is 1500, no row is deleted twice, and neither run reports an error

### QA-014 Insert during a run
- Covers: Edge Case concurrent INSERT
- Type: edge
- Given a run in progress on 1500 old rows
- When the web UI adds 1 login_failed row
- Then the insert completes without waiting and the new row exists after the run

### QA-015 Crafted argument
- Covers: Edge Case crafted argument
- Type: security
- Given setting 365 and 5 rows aged 100 days
- When the app role calls the delete path with batch 0, -5 and 100000
- Then 0 rows aged 100 days are deleted, and each call deletes at most 500 rows

### QA-016 Conversation retention unchanged
- Covers: Edge Case conversation retention
- Type: functional
- Given 30 conversations older than their limit and 30 old audit rows
- When the retention run executes
- Then the conversation result shows 30 deleted, the same as before this feature

### QA-017 Batch fails
- Covers: Failure Mode batch failure or timeout
- Type: failure
- Given 1500 old rows and batch 2 hits the 10 s statement timeout
- When the run executes
- Then batch 1 stays committed, batch 2 rolls back, only the error class name is logged, and the next run deletes the rest

### QA-018 Postgres down
- Covers: Failure Mode Postgres down
- Type: failure
- Given Postgres is stopped
- When the daily loop runs
- Then the failure is logged, the server keeps running, and the next run works after Postgres returns

### QA-019 Setup, migrate, setup
- Covers: Failure Mode second setup re-grants
- Type: security
- Given setup ran, then migrate, then setup again
- When the app role runs DELETE, UPDATE and TRUNCATE on the audit table
- Then 3 of 3 statements are refused

### QA-020 Migration without app role
- Covers: Failure Mode no app role
- Type: failure
- Given a database with no app role
- When the migration runs
- Then it ends with no error and no grant or revoke is made

### QA-021 Function missing
- Covers: Failure Mode function missing
- Type: failure
- Given 20 old conversations and a schema with the function removed
- When the retention run executes
- Then the audit step logs a failure by class name, and the conversation result still shows 20 deleted

### QA-022 Attacker lowers the setting
- Covers: Failure Mode attacker with app credentials
- Type: security
- Given the app role sets the setting to 30, with 5 rows aged 40 days and 5 rows aged 20 days
- When the app role calls the delete path
- Then the 5 rows aged 40 days go and the 5 rows aged 20 days stay

### QA-023 Setting out of range
- Covers: Business Goal setting range 30..3650
- Type: failure
- Given the settings row exists
- When the setting is set to 29, then 3651, then 30, then 3650
- Then 29 and 3651 are refused and 30 and 3650 are accepted

### QA-024 Default value
- Covers: Business Goal default 365
- Type: functional
- Given a schema upgraded from the old revision
- When the setting is read
- Then it is 365

### QA-025 Dry run
- Covers: Technical Plan dry run
- Type: functional
- Given 40 rows aged 400 days and setting 365
- When ota-retention runs with --dry-run
- Then the audit line shows 40 and all 40 rows stay

### QA-026 Logs hold counts only
- Covers: Constraint 7
- Type: security
- Given old rows with IP 203.0.113.9 and detail "user=alice"
- When the run executes and the logs are read
- Then the logs show counts and contain neither the IP nor "alice"

### QA-027 Conversation phase fails, audit runs
- Covers: Technical Plan wiring, exit code
- Type: failure
- Given the conversation phase fails and 10 old audit rows exist
- When ota-retention runs
- Then the audit rows are deleted, 2 lines print, and the exit code is 1

### QA-028 Cap of 200 batches
- Covers: Technical Plan cap
- Type: performance
- Given 150000 rows aged 400 days
- When one run executes
- Then 100000 rows are deleted, the status is ok, and the log says capped

### QA-029 Downgrade then upgrade
- Covers: Technical Plan downgrade
- Type: functional
- Given the migration is applied
- When downgrade then upgrade run
- Then both end with no error and the setting is 365 after upgrade

### QA-030 No EXECUTE grant
- Covers: Failure Mode function grant missing
- Type: failure
- Given the app role has no EXECUTE right on the function
- When the run executes
- Then a distinct class-name-only message is logged and the next daily run tries again

### QA-031 PUBLIC cannot execute
- Covers: Risks SECURITY DEFINER hijack
- Type: security
- Given a role other than the app role
- When it calls the delete path
- Then the call is refused with permission denied
