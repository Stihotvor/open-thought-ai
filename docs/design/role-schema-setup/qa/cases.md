# QA cases: role and schema setup per instance (issue #33)

### QA-001 Runtime role has DML on migrated tables
- Covers: Success Metric 1, T4
- Type: functional
- Given Postgres 16, device "kitchen" set up, and `migrate` run as the owner role
- When the app role runs SELECT, INSERT, UPDATE and DELETE on each migrated table
- Then all 4 statement kinds succeed on every table

### QA-002 Runtime role is denied DDL
- Covers: Success Metric 1, Business Goal 3
- Type: security
- Given Postgres 16, device "kitchen" set up and migrated
- When the app role runs CREATE TABLE t1 (id int), DROP TABLE on a migrated table, and ALTER TABLE on a migrated table
- Then 3 of 3 statements fail with permission denied

### QA-003 App role cannot create in public
- Covers: Success Metric 1, T4
- Type: security
- Given device "kitchen" set up
- When the app role runs CREATE TABLE public.x (id int)
- Then the statement is denied

### QA-004 Migrate cycle as owner without database CREATE
- Covers: Success Metric 2
- Type: functional
- Given owner role "ota_kitchen_owner" with no CREATE right on the database
- When migrate runs upgrade, then downgrade, then upgrade
- Then 3 of 3 runs exit 0

### QA-005 Cross-instance isolation by statement kind
- Covers: Success Metric 3, Edge Case two instances
- Type: security
- Given "kitchen" and "kids_room" set up on one database, each with a table "notes" holding 1 row
- When the kitchen app role runs SELECT, INSERT, UPDATE, DELETE and CREATE TABLE in schema ota_kids_room
- Then 5 of 5 statements fail with permission denied

### QA-006 Cross-instance isolation in reverse
- Covers: Success Metric 3
- Type: security
- Given the same two instances as QA-005
- When the kids_room app role runs SELECT, INSERT, UPDATE, DELETE and CREATE TABLE in schema ota_kitchen
- Then 5 of 5 statements fail with permission denied

### QA-007 Second run changes nothing
- Covers: Success Metric 4, Edge Case run twice
- Type: edge
- Given device "kitchen" already set up
- When the owner runs the setup command again with the same passwords
- Then exit code is 0 and the output reports "role exists" with no role created and no password change

### QA-008 Two parallel runs
- Covers: Success Metric 4, Edge Case two copies at once
- Type: edge
- Given a fresh database and device "kitchen" not set up
- When two copies of the setup command start at the same moment
- Then both exit 0 and exactly 1 owner role and 1 app role exist

### QA-009 Marker password absent from output
- Covers: Success Metric 5, Failure Mode password in log
- Type: security
- Given owner and app passwords set to the marker "MARKER-pw-7f3a"
- When setup runs on success and, in a second run, on a failure
- Then the marker is absent from all logs, exception text, and the repr and str of the settings

### QA-010 Coverage threshold
- Covers: Success Metric 6
- Type: performance
- Given the full unit test suite of the new setup module
- When the suite runs with coverage
- Then coverage of the module is at least 90%

### QA-011 Gate without Docker
- Covers: Success Metric 7, T3
- Type: functional
- Given a machine with no Docker and no OTA_TEST_DATABASE_URL
- When gate.sh runs
- Then it exits 0 and the integration tests show as skipped

### QA-012 Role exists, schema missing
- Covers: Edge Case role without schema
- Type: edge
- Given role "ota_kitchen_app" and "ota_kitchen_owner" exist and schema ota_kitchen does not
- When setup runs for "kitchen"
- Then schema ota_kitchen is created, owned by the owner role, and the exit code is 0

### QA-013 Schema exists, roles missing
- Covers: Edge Case schema without role
- Type: edge
- Given no roles exist and schema ota_kitchen is not present
- When setup runs for "kitchen" and the schema is then dropped by hand and setup runs again
- Then the second run recreates the schema and keeps the same roles, exit 0

### QA-014 Schema with a foreign owner
- Covers: Edge Case schema owned by another role
- Type: failure
- Given schema ota_kitchen exists and belongs to role "postgres"
- When setup runs for "kitchen"
- Then it exits non-zero with an error, and the owner of the schema and all grants are unchanged

### QA-015 Invalid DEVICE_ID values
- Covers: Edge Case invalid DEVICE_ID
- Type: failure
- Given DEVICE_ID values "" , a 41-character string, "Kitchen", and "kit'chen"
- When setup runs for each value
- Then each run exits non-zero and opens 0 connections

### QA-016 DEVICE_ID boundary at 40 characters
- Covers: Edge Case invalid DEVICE_ID
- Type: edge
- Given DEVICE_ID of exactly 40 characters "a" and a CREATEROLE admin
- When setup runs
- Then the input check passes and setup is attempted (name limits of Postgres give a clear error or success)
- Decided: the longest name is `ota_` + 40 + `_owner` = 50 bytes, under the 63-byte limit, so setup succeeds for a 40-character DEVICE_ID.

### QA-017 Awkward password stored exactly
- Covers: Edge Case password with quote, backslash, non-ASCII
- Type: edge
- Given app password `p'a\ss"é日本`
- When setup runs and then a client logs in as the app role with that exact password
- Then the login succeeds and no extra SQL ran

### QA-018 SQL injection in password
- Covers: Edge Case password with quote
- Type: security
- Given app password `x'; DROP ROLE postgres; --`
- When setup runs
- Then login works with that password and role "postgres" still exists

### QA-019 Missing password env var
- Covers: Edge Case missing password
- Type: failure
- Given the owner password env var is unset
- When setup runs for "kitchen"
- Then it exits non-zero with 0 connections made

### QA-020 Missing app password env var
- Covers: Edge Case missing password
- Type: failure
- Given the app password env var is an unset and the owner one is set
- When setup runs for "kitchen"
- Then it exits non-zero with 0 connections made

### QA-021 Missing admin URL
- Covers: Technical Constraint 7
- Type: failure
- Given OTA_ADMIN_DATABASE_URL is unset
- When setup runs
- Then it exits non-zero with a clear message that holds no secret

### QA-022 Admin without CREATEROLE
- Covers: Edge Case admin lacks CREATEROLE
- Type: failure
- Given an admin role "limited" without CREATEROLE and not superuser
- When setup runs for "kitchen"
- Then it exits non-zero with a message that names the missing right, and no role is created

### QA-023 Superuser admin works
- Covers: T4, Technical Constraint 3
- Type: functional
- Given an admin that is a superuser on Postgres 16
- When setup runs for "kitchen"
- Then it exits 0 and both roles and the schema exist

### QA-024 Failure rolls back everything
- Covers: Failure Mode statement fails
- Type: failure
- Given a fresh database and a forced failure in the grant step
- When setup runs for "kitchen"
- Then exit code is not 0 and neither role nor schema exists

### QA-025 Postgres unreachable
- Covers: Failure Mode unreachable
- Type: failure
- Given OTA_ADMIN_DATABASE_URL points to host "db.invalid" with password "S3cretPw"
- When setup runs
- Then it exits non-zero and the log has no URL and no "S3cretPw"

### QA-026 Wrong admin password
- Covers: Failure Mode wrong admin password
- Type: security
- Given an admin URL with a wrong password "WrongPw99"
- When setup runs
- Then it exits non-zero and neither the URL nor "WrongPw99" shows in output or exception text

### QA-027 One line per step
- Covers: Failure Mode step output
- Type: functional
- Given a fresh database
- When setup runs for "kitchen" and then again
- Then the first run prints "role created", "schema created" and "grants applied" lines, the second prints "role exists", and no line has a secret

### QA-028 Password change needs the flag
- Covers: Technical Constraint 8
- Type: functional
- Given "kitchen" set up with app password "oldPw1"
- When setup runs with a new app password "newPw2" and no flag, then again with --rotate-passwords
- Then login with "oldPw1" still works after the first run, and after the second only "newPw2" works

### QA-029 Rotate flag repeated
- Covers: Technical Constraint 8
- Type: edge
- Given "kitchen" set up and --rotate-passwords used once with "newPw2"
- When the same command runs a second time
- Then it exits 0 and login with "newPw2" works

### QA-030 Role timeouts
- Covers: Technical Constraint 5
- Type: functional
- Given "kitchen" set up
- When a session logs in as the app role and reads its settings
- Then statement timeout is 10s, idle in transaction timeout is 30s and search path is ota_kitchen

### QA-031 Statement timeout enforced
- Covers: Technical Constraint 5
- Type: performance
- Given a session as the app role
- When it runs a 15-second sleep query
- Then the query is cancelled after about 10 seconds

### QA-032 Default privileges on new tables
- Covers: Technical Constraint 6
- Type: functional
- Given "kitchen" set up and the owner creates a new table "later" and a sequence with no GRANT line
- When the app role runs INSERT into "later" and uses the sequence
- Then both succeed

### QA-033 Owner search path
- Covers: Technical Constraint 5
- Type: functional
- Given "kitchen" set up
- When a session logs in as the owner role and reads its search path
- Then the search path is ota_kitchen

### QA-034 Public hardening is not run
- Covers: Technical Constraint 4
- Type: functional
- Given a database where PUBLIC still has CREATE on schema public
- When setup runs
- Then the rights of PUBLIC on schema public are unchanged

### QA-035 No destructive command
- Covers: Technical Constraint 9
- Type: security
- Given "kitchen" set up with 1 row in a table
- When setup runs again with --rotate-passwords
- Then no role, schema or table is dropped and the row is still there

### QA-036 Role with other flags
- Covers: T2 role flag check
- Type: failure
- Given role "ota_kitchen_app" exists with SUPERUSER
- When setup runs for "kitchen"
- Then it exits non-zero and nothing is changed

### QA-037 App role cannot log in as another instance
- Covers: Success Metric 3
- Type: security
- Given "kitchen" and "kids_room" set up with different passwords
- When a client connects to the database as the kitchen app role with the kids_room password
- Then the login is refused

### QA-038 Help command
- Covers: T3
- Type: functional
- Given the package is installed
- When the owner runs the setup command with --help
- Then it exits 0 and shows usage

### QA-039 Secrets not accepted on the command line
- Covers: Technical Constraint 7
- Type: security
- Given a password given as a command-line argument `--password hunter2`
- When setup runs
- Then it exits non-zero with an unknown-option error and does not use the value
