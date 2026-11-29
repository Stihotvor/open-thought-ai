# Requirements: backup script and restore test (issue #34)

Source: `docs/data-model.md` (Backup, Isolation per instance), `docs/delivery-plan.md` (M5), `docs/design/alembic-migrations/decision.md` (rule 8, rule 12) and `docs/design/role-schema-setup/decision.md`. Size: M.

The user was away for this run. The user put the solution-architect agent in charge of the design choice (G1). Each question that grill-me would ask was answered from the docs with the safest default. Each such answer has the tag `Self-answered`.

## Business Goals
- The owner can make a backup of one instance (Postgres schema and Qdrant collection) with one command.
- The owner can prove that a backup restores. A restore test runs on throw-away services and never on real data.
- RPO 24 h (nightly run). RTO target 1 h (`docs/data-model.md`).
- Before each migration, a `pg_dump -n` safety dump exists (rule 8 of the #32 record: "the `migrate` entrypoint will call it").
- Why now: #35 to #37 add pages, login and a retention job that delete and change data.

## Technical Constraints
1. Names come from `ota_server.db.names` only: schema `ota_<id>`, roles `ota_<id>_owner` and `ota_<id>_app`. Qdrant collection `ota_<id>_mem_<model_tag>`. The model tag is not fixed, so the script finds collections by the prefix `ota_<id>_mem_`.
2. Postgres dump: `pg_dump -n ota_<id> -Fc`. The Postgres major version of `pg_dump` must be at least the server version (16 in tests, 15 or newer in production). The server image has no `pg_dump` today.
3. The Qdrant snapshot uses the Qdrant REST API (create, download, delete the server-side copy). `httpx` is already a dependency. Qdrant has no code in the repo yet.
4. No new Python dependency. A new container or image is allowed only if it is the smallest option, and the record must say why.
5. Secrets (DB passwords, Qdrant API key) come from env vars only. They are never in argv, logs, exceptions or `repr` (the #33 rule). `pg_dump` receives the password through `PGPASSWORD` or a service file, never in argv. Never read or edit `.env`.
6. Compose keeps the hardening of the other services (`read_only`, `cap_drop`, `no-new-privileges`, resource limits). The stack CPU and RAM budget in `compose.yaml` still holds.
7. Quality tools stay in the project: `gate.sh` (ruff, strict mypy, pytest, `fail_under` coverage) stays green without Docker. Integration tests skip without `OTA_TEST_DATABASE_URL`, as in #32 and #33.
8. The restore test runs only against a throw-away test Postgres container (profile `test`) and, for Qdrant, a throw-away test container. The restore target is a scratch database and a scratch collection with a random name. The test refuses a target that is not marked as a scratch target.
9. Docs: update `docs/data-model.md` (Backup) and add an owner guide `docs/guides/backup.md`.

## Self-answered
- Run mode: the owner schedules the command (host cron or a systemd timer). Compose does not hold a scheduler. The guide gives an example line. The pre-migration dump is called by `migrate`.
- Backup role: the dump needs read access only. The default is the app role URL, because it is the least privilege that works. A `pg_dump` run with `--no-owner --no-acl` keeps the dump portable to the scratch restore. The owner URL is accepted too. Never the admin URL.
- Encryption and off-site copy: not in v1. The guide says the dump holds all conversation text and the owner must protect the backup directory (mode 700, files 600) and copy it off the host.
- Retention of backup files: keep the newest N files (default 7 for nightly, 3 for pre-migration). The script deletes only files that it made, matched by its own name pattern, inside its own backup directory. It never deletes anything else.
- Qdrant version: REST API of 1.x (`docs/data-model.md`). The OPEN item about the exact version stays open.
- Qdrant is optional: if `OTA_QDRANT_URL` is not set, the backup skips Qdrant and says so in one log line. (Memory is not built yet.)
- Pre-migration dump: `ota-migrate` calls the dump only when `OTA_BACKUP_DIR` is set and the schema already has tables. A failed dump stops the migration (fail closed). On an empty or missing schema it does nothing.
- The monthly restore test is a manual owner step in v1, plus an automated CI test on the throw-away containers.

## Edge Cases
- Empty schema or schema missing: the backup stops with a clear error (nothing to back up), except in the pre-migration case where it is a no-op.
- Qdrant collection missing, or several collections with the prefix (model change): back up all of them, one snapshot each.
- Qdrant unreachable or wrong key: the run exits non-zero, and the Postgres dump that finished stays. No URL or key in the log.
- Disk full or a partial file: write to a temp name, `fsync`, then rename. A partial file never has the final name.
- Two runs at once: they must not corrupt each other (unique file names with a UTC timestamp, and a lock file or advisory lock).
- Backup directory missing: create it with mode 700.
- A restore target that already exists: the restore refuses (no overwrite).
- `DEVICE_ID` invalid: exit non-zero before any connection.

## Failure Modes
- `pg_dump` is missing or exits non-zero: exit non-zero, remove the partial file, log the exit code and the first line of stderr with no URL or password.
- Any secret in a log line, exception or `repr`: a test with a marker secret checks this.
- The restore test finds a row count, a constraint or a vector count that differs from the source: the test fails with a diff of the counts.

## Success Metrics
- A test creates data in a source schema (built by `migrate`), runs the backup, restores into a scratch database with a random name, and compares the row counts of all 5 tables and the `alembic_version`. 100% equal.
- The same for Qdrant: create a collection with N points, snapshot, restore into a scratch collection, compare the point count and one vector.
- The restore refuses a non-scratch target (tested).
- 0 marker secrets in captured logs, exceptions and `repr`.
- Coverage of the new modules at least 90%. `gate.sh` is green without Docker.
- The pre-migration dump runs once on a non-empty schema and not on an empty one (tested).

## Open
- OPEN: the home stack Postgres and Qdrant versions (inherited). `pg_dump` is at least the server major version. The guide says to check it.
- OPEN: off-site copy and encryption of backups (follow-up).
