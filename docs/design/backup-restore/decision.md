# Decision: backup script and restore test (issue #34)

## Context
See `requirements.md`. The repo has no backup today. The server image has no `pg_dump`. Rule 8 of the #32 record says the `migrate` entrypoint calls a `pg_dump -n` safety dump. Pages, login and a retention job (#35 to #37) will soon delete and change data. The solution-architect and the dba agents reviewed two paths (2026-11-29). The user was away and put the solution-architect in charge of the choice (G1).

Reviewers: solution-architect and dba approve this record.

## Options
1. Library `ota_server.db.backup` plus thin CLIs `ota-backup` and `ota-restore-check` in the existing server image (the `ota-db-setup` pattern). dba: feasible with change.
2. Separate shell container (`postgres:16-alpine` plus `curl` and `jq`, POSIX `sh`). dba: not feasible. The pre-migration dump runs outside the advisory lock, which breaks rule 8 of the #32 record. The shell copies the names and the id regex. The shell has no coverage, no mypy and no unit tests in `gate.sh`.

## Decision
Path 1. Both reviewers chose it. Path 2 is rejected. Its ideas of libpq env vars for the child process and a fixed first-line stderr log carry over.

Rules the build must follow (from the dba and the solution-architect reviews):
1. Dump command: `pg_dump -n ota_<id> -Fc --no-owner --no-acl`. The nightly run uses the app role URL. The pre-migration dump uses the owner URL that `migrate` already has. Never use the admin URL.
2. Connection data: parse the URL into `PGHOST`, `PGPORT`, `PGUSER`, `PGDATABASE`, `PGPASSWORD` and `PGSSLMODE`. Put them in the env of the child process only, never in argv. Forward `sslmode`. Fail with a fixed message on any other URL query option, because a silent drop can change the connection security.
3. Timeouts: the app role has `statement_timeout=10s` and `idle_in_transaction_session_timeout=30s` (#33 rule 7). Test: run `ALTER ROLE app SET statement_timeout='1ms'` and `idle_in_transaction_session_timeout='1ms'`, and the nightly dump still passes (`pg_dump` sets both to 0 in its own session). Also test a dump that takes more than 1 s.
4. Version check: before each dump, compare the major version of `pg_dump --version` with `server_version_num`. If the client major is lower than the server major, stop with a fixed message. The Dockerfile has a build-time `RUN pg_dump --version` smoke check.
5. Integration test as the app role: the dump exits 0 and holds all 5 tables, `alembic_version`, the state of the turn id sequence, and the constraints. A missing grant must fail loudly, not give a partial dump. The ACL of the identity sequence for the app role is not confirmed yet, and this test confirms it.
6. Restore compare goes beyond row counts. Compare the `pg_constraint` and `pg_indexes` definitions, the identity flag, the turn sequence `last_value`, and `alembic_version`. After the restore, insert one turn row and check that the id continues after the source maximum.
7. Restore target is a scratch DATABASE, not a scratch schema, because `pg_restore` cannot rename a schema. The tool creates `ota_scratch_<random>` itself with `CREATE DATABASE`. It never accepts an existing name. It runs `pg_restore --no-owner --no-acl --exit-on-error`, never `--clean` or `--create`. It drops only a database that it created in this run and that has its prefix. Change "scratch schema" to "scratch database" in `docs/data-model.md` and in the requirements metrics.
8. Pre-migration dump order: after the lock and `_ensure_schema`, before `run(...)`. The lock connection holds no open transaction during the dump. Changed from the dba text "stays autocommit": the code today uses explicit `commit()` after `acquire_lock`, not autocommit. The rule keeps the substance (no open transaction, no held row or catalog locks). Test: during the dump, `pg_stat_activity` shows the lock connection as `idle`, not `idle in transaction`.
9. Pre-migration dump runs for upgrade and for downgrade, through an injectable `dump_fn` in `migrate()` (next to `upgrade_fn`). A failed dump raises `MigrationError` (fail closed). A long dump counts against the 5 min lock poll of other `migrate` runs. The guide says so.
10. Restore guard (allow-list): the restore check needs `OTA_SCRATCH_ADMIN_URL` (a `CREATEDB` role on a throw-away server). It refuses to run unless that server holds a marker database `ota_scratch_allowed` and the target name has the `ota_scratch_` prefix. The `postgres-test` init creates the marker database. Tests: refusal when the marker database is missing, refusal of an existing target.
11. Real recovery path test: run `ota-db-setup` on a scratch database, then restore as the admin with this pipeline: `pg_restore --no-owner --no-acl -f - FILE`, drop the lines `SET transaction_timeout = 0;` and `CREATE SCHEMA ota_<id>;`, prepend `SET ROLE ota_<id>_owner;`, then `psql -X -v ON_ERROR_STOP=1 --single-transaction`. Check that app role DML works and that the owner can run DDL. (Changed after the real run: the owner has no CREATE on the database.)
12. Qdrant API: before the build fixes the calls, verify them against the Qdrant docs (explore-docs or explore-web) for the pinned tag. Expected shape:
    - create: `POST /collections/{c}/snapshots?wait=true`;
    - download: `GET /collections/{c}/snapshots/{name}`;
    - delete the server-side copy in `finally`;
    - restore: `POST /collections/{scratch}/snapshots/upload?priority=snapshot`, multipart field `snapshot`;
    - the key goes only in the `api-key` header.
    Restore into a random `ota_scratch_` collection. If Qdrant fails, keep the finished Postgres dump and exit non-zero.
13. The restore check never uses the production `OTA_QDRANT_URL`. It uses `OTA_TEST_QDRANT_URL` or a scratch URL only.
14. Update the Backup section of `docs/data-model.md` and add `docs/guides/backup.md`.
15. Base image: pin `FROM python:3.12-slim-trixie` (Debian 13) and install `postgresql-client-17` from the Debian archive. No PGDG repo, so no new trust root. Client 17 dumps servers 16 and 15. Assumption: the plain `python:3.12-slim` tag points to trixie today. The pin stops a silent base change. If the build finds no `postgresql-client-17`, stop and reopen this rule.
16. Image size: measured +59 MB (see below) extra (client binaries, `libpq5`, a few libraries). Measure with `docker image ls` before and after and write the number in this record.
17. Compose `backup` service: one-shot, `profiles: [ops]`, `restart: "no"`, `command: ["ota-backup"]`, `env_file: .env.backup` (app URL, Qdrant URL and key). It never reads `.env.migrate` or `.env`. Hardening as `migrate`: `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, `cpus: 0.2`, `mem_limit: 128m`, `pids_limit: 64`, `tmpfs: /tmp` (16m). Bind mount `${OTA_BACKUP_DIR}:/backup` is the only writable path (uid 10001, mode 700). The host cron line is `docker compose run --rm backup`. `migrate` gets the same bind mount and `OTA_BACKUP_DIR=/backup`.
18. Compose `qdrant-test` service: `profiles: [test]`, a pinned `qdrant/qdrant:v1.x` tag (chosen and verified in the build), bound to localhost, with a test API key. It is the only new container. It is the smallest option: the restore proof for Qdrant needs a real Qdrant server, the repo has none, and a mock cannot prove a snapshot restores. The `backup` service reuses the server image, so it adds no image.
19. Secrets: `SecretStr` for URLs and the Qdrant key. Never in argv, logs, exceptions or `repr`. Errors are re-raised with a fixed message and `from None`. A marker secret test covers logs, exceptions, `repr` and the child argv.

## Self-answered grill-me questions
Each answer comes from the docs with the safest default. The user may change any of them.
- Run mode: the owner schedules `docker compose run --rm backup` with host cron or a systemd timer. Compose holds no scheduler. `migrate` calls the pre-migration dump.
- Backup role: the app role URL for the nightly run (least privilege that works). The owner URL for the pre-migration dump. Never the admin URL.
- Encryption and off-site copy: not in v1. The guide says the dump holds all conversation text. The owner protects the directory (mode 700, files 600) and copies it off the host.
- Retention: keep the newest 7 nightly files and 3 pre-migration files. The script deletes only files that match its own name pattern in its own directory.
- Qdrant version: REST API 1.x. The exact tag is chosen in the build and pinned.
- Qdrant is optional: without `OTA_QDRANT_URL`, the backup skips Qdrant with one log line.
- Restore guard: the same-host check was dropped after the real run; the marker database is the allow-list (rule 10).
- Pre-migration dump: only when `OTA_BACKUP_DIR` is set and the schema has tables. A failed dump stops the migration. An empty or missing schema is a no-op.
- Restore test: a manual monthly owner step in v1, plus an automated test on the throw-away containers.
- Restore target: a scratch database, not a scratch schema (dba review, rule 7). This changes a line in `docs/data-model.md` and a metric in `requirements.md`.
- Lock connection: no open transaction during the dump, instead of autocommit (rule 8, matches the current code).
- Base image: pin `python:3.12-slim-trixie` with `postgresql-client-17`, no PGDG repo (rule 15).
- Nightly run: a compose one-shot `backup` service in profile `ops` with `.env.backup` (rule 17).
- New container: `qdrant-test` in profile `test` only (rule 18).
- Unknown URL query options: fail, not drop (rule 2).
- Zero Qdrant collections with the prefix: success, with one log line (memory is not built yet). Answer for QA-031.
- Prune after a failed backup: no prune. A failed run never deletes older backups. Answer for QA-048.
- The 1 h RTO has no data size stated. The guide gives the restore steps and the owner times them. Answer for QA-068.
- `migrate` check "schema has tables": the check is injectable (`has_tables_fn`), a small signature change next to `dump_fn`. Answer for the OPEN item in the T6 spec.
- If the integration run shows that the app role lacks a grant on the identity sequence, the fix goes into the default privileges of `ota-db-setup` (small change, same rule as #33 rule 6). Answer for the OPEN item in the T8 spec.

## Consequences
- `ota_server.db` gets `backup.py`, `backup_settings.py`, `qdrant.py`, `restore_check.py`, `backup_cli.py`, `restore_cli.py`, and `collection_prefix()` plus scratch-name functions in `names.py`. `pyproject.toml` gets `ota-backup` and `ota-restore-check` entry points. No new Python dependency.
- `migrate()` gets `dump_fn`, and `DbSettings` gets an optional `backup_dir`. The #32 and #33 tests must stay green.
- The server image grows by 59 MB (measured, see below). The server and `migrate` both carry `pg_dump`. A second build target is a possible follow-up.
- New env: `.env.backup`, `OTA_BACKUP_DIR`, `OTA_SCRATCH_ADMIN_URL`, `OTA_TEST_QDRANT_URL`.
- `postgres-test` init creates the marker database `ota_scratch_allowed`.
- OPEN: the home stack Postgres and Qdrant versions (inherited). The guide says to check them against `pg_dump` 17.
- CLOSED: the app role ACL on the identity sequence. The rule 5 test passes on Postgres 16 (2026-11-30).
- OPEN: off-site copy and encryption (follow-up).

After the real run (2026-11-30):
- The restore pipeline filters `SET transaction_timeout` because the client is 17 and the test server is 16. The strategic fix is a client that matches the server major. Follow-up: a second build target or the PGDG repo; it needs the production version.
- The probe sets its timeouts in the connection options, so role settings such as `statement_timeout=1ms` cannot kill it.
- The same-host guard was dropped (already recorded).
- Measured image size (rule 16): base 357 MB, new 416 MB on disk (+59 MB) with `python:3.12-slim-trixie` and `postgresql-client-17` (17.12). Verified.
- Qdrant tag `qdrant/qdrant:v1.15.0` was pulled and ran. Verified.
- Rule 11 changed: the owner has no `CREATE` on the database, so the restore runs as the admin with `SET ROLE` owner and without `CREATE SCHEMA`.
- The restore compare pins `search_path` to the schema on both connections, so constraint and index names look the same for the app role and the admin.

## Review (2026-11-30)
Verdict: PASS WITH WARNINGS. Gate: 1170 unit tests passed, coverage 96.6%. Integration: 103 passed on Postgres 16 and Qdrant v1.15.0. QA: 46 pass, 15 partial, 11 not-automated, 0 fail (`qa/results.md`).
- Fixed: Qdrant archives were never pruned (now pruned with the same keep count). Archives had no fixed file mode (now 0600, atomic write, partial file removed on any error). An existing backup directory keeps its old mode (now chmod 0700). `pg_dump` had no timeout (now 3600 s, and `PGCONNECT_TIMEOUT=10`). The pre-migration failure message hid the lock cause (now shows the fixed reason). A lock-file open error escaped as a raw OSError (now `BackupError`).
- Accepted, and written in the guide: the restore check compares with the live source, so run it right after a backup on a quiet system (no manifest in v1). The restore runs the dump as SQL on the scratch server, so restore only dumps you made. `pg_dump` errors in logs can name the host and user.
- Follow-ups: a manifest next to each dump for the restore compare. A client that matches the server major version. Off-site copy and encryption.
