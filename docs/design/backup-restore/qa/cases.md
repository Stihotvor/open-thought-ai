# QA cases: backup script and restore test (issue #34)

### QA-001 Postgres round trip, row counts equal
- Covers: Success Metric 1, T8
- Type: functional
- Given Postgres 16, device "kitchen" migrated, 5 tables holding 120 turn rows and rows in the other 4 tables
- When ota-backup runs as the app role and the dump is restored into a scratch database
- Then row counts of all 5 tables and alembic_version are equal (100%)

### QA-002 Restore keeps constraints, indexes and identity flag
- Covers: Success Metric 1, Rule 6
- Type: functional
- Given the restored scratch database from a "kitchen" backup
- When the restore check compares pg_constraint, pg_indexes and the identity flag with the source
- Then 0 definitions differ

### QA-003 Turn id continues after restore
- Covers: Rule 6
- Type: functional
- Given a source with maximum turn id 120 and a restored scratch database
- When one turn row is inserted into the scratch database
- Then its id is greater than 120

### QA-004 Qdrant round trip
- Covers: Success Metric 2, T8
- Type: functional
- Given a Qdrant collection "ota_kitchen_mem_m1" with 500 points of 4 dimensions
- When ota-backup snapshots it and the snapshot is restored into a scratch collection
- Then the scratch collection holds 500 points and the vector of point id 7 is equal

### QA-005 Restore refuses a non-scratch target
- Covers: Success Metric 3, Rule 10
- Type: security
- Given OTA_SCRATCH_ADMIN_URL points to a server at host "prod-db" with no marker database
- When ota-restore-check runs
- Then it exits non-zero with a refusal and creates no database

### QA-006 Restore refuses when marker database is missing
- Covers: Rule 10, T5
- Type: failure
- Given a throw-away Postgres with no database "ota_scratch_allowed"
- When ota-restore-check runs
- Then it exits non-zero and creates no database

### QA-007 Restore refuses an existing target
- Covers: Edge Case (restore target exists), Rule 7
- Type: edge
- Given the marker database exists and a database "ota_scratch_abc123" already exists with 3 rows of data
- When the restore is asked to use the name "ota_scratch_abc123"
- Then it refuses, and the 3 rows are unchanged

### QA-008 Restore refuses target without scratch prefix
- Covers: Rule 10
- Type: security
- Given the marker database exists
- When the restore is asked to use the target name "kitchen_prod"
- Then it refuses and creates nothing

### QA-009 Restore check needs the admin URL
- Covers: Rule 10
- Type: failure
- Given OTA_SCRATCH_ADMIN_URL is not set
- When ota-restore-check runs
- Then it exits non-zero with a message that names the missing variable, before any connection

### QA-010 Scratch database is created by the tool and dropped after
- Covers: Rule 7
- Type: functional
- Given the marker database exists
- When ota-restore-check finishes a passing run
- Then the database "ota_scratch_" plus a random suffix is dropped, and the marker database and other databases remain

### QA-011 Two runs use different scratch names
- Covers: T1
- Type: edge
- Given the same server
- When two restore checks run one after the other
- Then the two scratch database names differ and both start with "ota_scratch_"

### QA-012 Restore tool never uses production Qdrant URL
- Covers: Rule 13
- Type: security
- Given OTA_QDRANT_URL is "http://qdrant-prod:6333" and OTA_TEST_QDRANT_URL is not set
- When ota-restore-check runs
- Then no request goes to "qdrant-prod" and the Qdrant step is skipped or refused

### QA-013 Secret marker absent from all outputs
- Covers: Success Metric 4, Failure Mode (secret), Rule 19
- Type: security
- Given DB password "MARKER-pw-7f3a" and Qdrant key "MARKER-key-9c1d"
- When the backup runs and fails in 3 ways (bad URL, pg_dump exit 1, Qdrant 401)
- Then 0 of the log lines, exception texts, repr strings and child argv hold either marker

### QA-014 Secret marker absent in restore check
- Covers: Success Metric 4, T5
- Type: security
- Given the same markers in the admin URL and test Qdrant key
- When ota-restore-check runs and fails on a count mismatch
- Then 0 log lines, exceptions and repr strings hold a marker

### QA-015 Password is not in argv
- Covers: Rule 2, Constraint 5
- Type: security
- Given URL "postgresql://ota_kitchen_app:MARKER-pw-7f3a@db:5432/ota?sslmode=require"
- When pg_dump starts
- Then argv is "pg_dump -n ota_kitchen -Fc --no-owner --no-acl" and the password is only in the child env

### QA-016 sslmode is forwarded
- Covers: Rule 2
- Type: functional
- Given a URL with sslmode=verify-full
- When pg_dump starts
- Then the child env has PGSSLMODE=verify-full

### QA-017 Unknown URL option fails
- Covers: Rule 2
- Type: failure
- Given a URL with "?connect_timeout=5"
- When the backup starts
- Then it exits non-zero with a fixed message and runs no pg_dump

### QA-018 Dump command flags
- Covers: Rule 1
- Type: functional
- Given device "kitchen"
- When the nightly backup runs
- Then the command has -n ota_kitchen, -Fc, --no-owner and --no-acl, and the app role URL is used, never the admin URL

### QA-019 Role timeouts do not break the dump
- Covers: Rule 3
- Type: edge
- Given the app role has statement_timeout='1ms' and idle_in_transaction_session_timeout='1ms'
- When the nightly backup runs
- Then it exits 0 and the dump is complete

### QA-020 Slow dump over 1 second passes
- Covers: Rule 3
- Type: performance
- Given the app role timeouts set to 1ms and a schema where the dump takes at least 1 s (for example 200000 rows)
- When the nightly backup runs
- Then it exits 0 and the dump holds all 200000 rows

### QA-021 pg_dump older than the server stops the run
- Covers: Rule 4
- Type: failure
- Given pg_dump major 15 and server version 16
- When the backup starts
- Then it stops with a fixed message and writes no file

### QA-022 pg_dump 17 against server 16 passes
- Covers: Rule 4, 15
- Type: functional
- Given pg_dump major 17 and server major 16
- When the backup runs
- Then it exits 0

### QA-023 Dump content as the app role
- Covers: Rule 5
- Type: functional
- Given a migrated schema and the app role
- When the dump is listed
- Then it holds 5 tables, alembic_version, the turn id sequence state and the constraints

### QA-024 Missing grant fails loudly
- Covers: Rule 5
- Type: failure
- Given the app role has SELECT revoked on one table
- When the nightly backup runs
- Then it exits non-zero, and no final-name file exists

### QA-025 Recovery path with ota-db-setup
- Covers: Rule 11
- Type: functional
- Given an empty scratch database prepared by ota-db-setup
- When the backup is restored as the owner with --no-owner
- Then the app role can run INSERT, SELECT, UPDATE and DELETE on the 5 tables

### QA-026 Count mismatch fails with a diff
- Covers: Failure Mode (differs from source)
- Type: failure
- Given a restored copy where the turn table has 119 rows and the source has 120
- When the restore check compares
- Then it fails and the output shows turn: 120 vs 119

### QA-027 Vector count mismatch fails
- Covers: Failure Mode, Success Metric 2
- Type: failure
- Given a source collection of 500 points and a restored collection of 499
- When the restore check compares
- Then it fails and the output shows 500 vs 499

### QA-028 Empty schema stops the nightly backup
- Covers: Edge Case (empty schema)
- Type: edge
- Given device "kitchen" with schema ota_kitchen holding 0 tables
- When ota-backup runs
- Then it exits non-zero with a "nothing to back up" message and writes no file

### QA-029 Missing schema stops the nightly backup
- Covers: Edge Case (schema missing)
- Type: edge
- Given Postgres with no schema ota_kitchen
- When ota-backup runs
- Then it exits non-zero with a clear error

### QA-030 Several Qdrant collections get one snapshot each
- Covers: Edge Case (several collections)
- Type: edge
- Given collections "ota_kitchen_mem_m1" and "ota_kitchen_mem_m2", and "ota_garage_mem_m1"
- When ota-backup runs for "kitchen"
- Then 2 snapshots are made and none for "garage"

### QA-031 No Qdrant collection
- Covers: Edge Case (collection missing)
- Type: edge
- Given Qdrant is up and holds no collection with the prefix "ota_kitchen_mem_"
- When ota-backup runs
- Then the Postgres dump is written and the run exits 0 with a log line that no collection was found
- OPEN: the requirement does not say if zero collections is success or an error.

### QA-032 Qdrant unreachable keeps the Postgres dump
- Covers: Edge Case (Qdrant unreachable), Rule 12
- Type: failure
- Given OTA_QDRANT_URL points to a closed port
- When ota-backup runs
- Then the Postgres dump file stays with its final name, the exit code is non-zero, and the log has no URL

### QA-033 Qdrant wrong key keeps the Postgres dump
- Covers: Edge Case (wrong key), Rule 12
- Type: failure
- Given Qdrant answers 401 for the key "MARKER-key-9c1d"
- When ota-backup runs
- Then the Postgres dump stays, the exit code is non-zero, and the key is not in the output

### QA-034 Qdrant not configured is skipped
- Covers: Self-answered (Qdrant optional)
- Type: functional
- Given OTA_QDRANT_URL is not set
- When ota-backup runs
- Then it exits 0 and logs exactly 1 line that says Qdrant is skipped

### QA-035 Server-side snapshot copy is deleted
- Covers: Rule 12
- Type: functional
- Given a collection with 500 points
- When ota-backup succeeds
- Then the Qdrant server holds 0 snapshots for that collection

### QA-036 Server-side copy deleted after a failed download
- Covers: Rule 12
- Type: failure
- Given the snapshot download fails with HTTP 500
- When ota-backup runs
- Then a delete request for the snapshot is sent and the run exits non-zero

### QA-037 Qdrant key only in the header
- Covers: Rule 12, 19
- Type: security
- Given key "MARKER-key-9c1d"
- When any Qdrant request is sent
- Then the key is in the api-key header and not in the URL or query

### QA-038 Atomic write on failure
- Covers: Edge Case (partial file), Failure Mode (pg_dump fails)
- Type: failure
- Given pg_dump exits 1 after 10 KB of output
- When ota-backup runs
- Then the backup directory holds 0 files, and the log has the exit code and the first line of stderr only

### QA-039 Disk full leaves no final-name file
- Covers: Edge Case (disk full)
- Type: failure
- Given the backup directory has 1 KB free and the dump needs 5 MB
- When ota-backup runs
- Then it exits non-zero and no file has the final name

### QA-040 pg_dump missing
- Covers: Failure Mode (pg_dump missing)
- Type: failure
- Given no pg_dump binary on the path
- When ota-backup runs
- Then it exits non-zero with a fixed message and the directory holds no partial file

### QA-041 Two runs at once
- Covers: Edge Case (two runs)
- Type: edge
- Given two ota-backup runs start in the same second
- When both finish
- Then no file is corrupt, file names differ, and each valid file restores

### QA-042 Backup directory created with mode 700
- Covers: Edge Case (directory missing), Constraint 5
- Type: functional
- Given the backup directory "/backup/kitchen" does not exist
- When ota-backup runs
- Then the directory exists with mode 700 and the dump file has mode 600

### QA-043 Invalid DEVICE_ID
- Covers: Edge Case (DEVICE_ID invalid)
- Type: failure
- Given DEVICE_ID is "Kitchen; DROP"
- When ota-backup runs
- Then it exits non-zero and opens 0 connections

### QA-044 Empty DEVICE_ID
- Covers: Edge Case (DEVICE_ID invalid)
- Type: failure
- Given DEVICE_ID is an empty string
- When ota-backup runs
- Then it exits non-zero before any connection

### QA-045 Prune keeps the newest 7 nightly files
- Covers: Self-answered (retention), T3
- Type: functional
- Given 9 nightly files of the tool with different UTC timestamps
- When a new backup finishes
- Then 7 nightly files remain, the 3 oldest are removed, and the new file is kept

### QA-046 Prune scope
- Covers: Self-answered (retention)
- Type: security
- Given the backup directory also holds "notes.txt", "other.dump" and a directory "archive"
- When prune runs
- Then those 3 items remain unchanged

### QA-047 Prune does not mix nightly and pre-migration
- Covers: Self-answered (retention)
- Type: edge
- Given 8 nightly files and 4 pre-migration files
- When prune runs
- Then 7 nightly and 3 pre-migration files remain

### QA-048 Prune does not run after a failed backup
- Covers: Self-answered (retention)
- Type: failure
- Given 7 nightly files and a pg_dump that fails
- When ota-backup runs
- Then the 7 old files remain
- OPEN: the requirement does not say if prune runs after a failed run.

### QA-049 Pre-migration dump on a non-empty schema
- Covers: Success Metric 6, Rule 8
- Type: functional
- Given OTA_BACKUP_DIR is set and schema ota_kitchen holds 5 tables
- When migrate runs upgrade
- Then exactly 1 pre-migration dump file is written before the first migration step

### QA-050 Pre-migration dump skipped on an empty schema
- Covers: Success Metric 6
- Type: functional
- Given OTA_BACKUP_DIR is set and the schema is empty
- When migrate runs upgrade
- Then 0 dump files are written and the migration passes

### QA-051 Pre-migration dump skipped on a missing schema
- Covers: Edge Case (schema missing, pre-migration)
- Type: edge
- Given OTA_BACKUP_DIR is set and the schema does not exist
- When migrate runs upgrade
- Then 0 dump files, no error from the dump step, and the migration passes

### QA-052 Pre-migration dump skipped without OTA_BACKUP_DIR
- Covers: Self-answered (pre-migration)
- Type: functional
- Given OTA_BACKUP_DIR is not set and the schema has 5 tables
- When migrate runs upgrade
- Then 0 dump files and the migration passes

### QA-053 Pre-migration dump runs for downgrade
- Covers: Rule 9
- Type: functional
- Given OTA_BACKUP_DIR is set and the schema has 5 tables
- When migrate runs downgrade by one revision
- Then exactly 1 dump file is written first

### QA-054 Failed pre-migration dump stops the migration
- Covers: Rule 9
- Type: failure
- Given the dump fails with exit 1
- When migrate runs upgrade
- Then it fails with a migration error and the schema is unchanged (alembic_version is the old value)

### QA-055 Pre-migration dump uses the owner URL
- Covers: Rule 1
- Type: security
- Given migrate has the owner URL and OTA_BACKUP_DIR set
- When the pre-migration dump runs
- Then the dump connects as "ota_kitchen_owner", not as the admin or the app role

### QA-056 Lock connection idle during dump
- Covers: Rule 8
- Type: functional
- Given a pre-migration dump that takes at least 2 s
- When pg_stat_activity is read during the dump
- Then the lock connection state is "idle", not "idle in transaction"

### QA-057 Second migrate waits during a long dump
- Covers: Rule 9
- Type: edge
- Given a first migrate in its dump step
- When a second migrate starts for the same schema
- Then the second waits for the lock and does not start its own dump

### QA-058 Repeated backup run on the same data
- Covers: negative, repeated action
- Type: edge
- Given a successful backup 1 minute ago
- When ota-backup runs again
- Then a new file with a later UTC timestamp is written and the first file is unchanged

### QA-059 Gate green without Docker
- Covers: Success Metric 5, Constraint 7
- Type: functional
- Given no Docker and no OTA_TEST_DATABASE_URL
- When the project gate runs
- Then it exits 0, the integration tests show as skipped, and coverage of the new modules is at least 90%

### QA-060 Help output
- Covers: T4, T5
- Type: functional
- Given the installed package
- When "ota-backup --help" and "ota-restore-check --help" run
- Then both exit 0

### QA-061 Image has pg_dump 17
- Covers: Rule 15, T7
- Type: functional
- Given the server image is built
- When "pg_dump --version" runs inside it
- Then it prints major version 17

### QA-062 Compose backup service hardening
- Covers: Rule 17
- Type: security
- Given the compose config is rendered
- When the "backup" service is read
- Then profile is ops, restart is "no", env_file is .env.backup only, read_only is true, cap_drop is ALL, no-new-privileges is set, cpus 0.2, mem_limit 128m, pids_limit 64, tmpfs /tmp 16m, and /backup is the only writable mount

### QA-063 Backup service is not started by default
- Covers: Rule 17
- Type: functional
- Given the compose stack started without profiles
- When running services are listed
- Then "backup" and "qdrant-test" are absent

### QA-064 Migrate service has the backup mount
- Covers: Rule 17
- Type: functional
- Given the compose config is rendered
- When the "migrate" service is read
- Then it has the ${OTA_BACKUP_DIR}:/backup mount and OTA_BACKUP_DIR=/backup

### QA-065 Qdrant test service
- Covers: Rule 18
- Type: security
- Given the compose config is rendered with profile test
- When the "qdrant-test" service is read
- Then the image tag is pinned (not "latest"), the port binds to 127.0.0.1, and an API key is set

### QA-066 Marker database in test Postgres
- Covers: Rule 10, T7
- Type: functional
- Given the postgres-test service starts fresh
- When databases are listed
- Then "ota_scratch_allowed" exists

### QA-067 Docs content
- Covers: Rule 14, T9, Business Goals (RPO, RTO)
- Type: functional
- Given the docs are updated
- When the owner reads the backup guide and the Backup section of the data model
- Then the guide has the cron line "docker compose run --rm backup", the monthly restore steps, the warning about conversation text with modes 700 and 600, and the version check; the data model says "scratch database", RPO 24 h and RTO 1 h

### QA-068 Restore within RTO
- Covers: Business Goal (RTO 1 h)
- Type: performance
- Given a backup of a schema with 200000 turn rows
- When the owner restores it to a scratch database
- Then the restore ends in under 60 minutes
- OPEN: no data size is given for the RTO target.

### QA-069 Restore uses the strict flags
- Covers: Rule 7
- Type: functional
- Given a restore check run
- When pg_restore starts
- Then argv holds --no-owner, --no-acl and --exit-on-error, and holds neither --clean nor --create

### QA-070 Restore error stops at first error
- Covers: Rule 7
- Type: failure
- Given a corrupt dump file of 2 KB of random bytes
- When ota-restore-check runs
- Then it exits non-zero, drops the scratch database it created, and drops no other database

### QA-071 Drop only own database
- Covers: Rule 7
- Type: security
- Given a database "ota_scratch_old1" made by an earlier run and a database "ota_scratch_allowed"
- When a new restore check ends
- Then "ota_scratch_old1" and "ota_scratch_allowed" still exist

### QA-072 Retention defaults
- Covers: T1
- Type: functional
- Given no retention setting is given
- When the settings load
- Then keep-count is 7 for nightly and 3 for pre-migration
