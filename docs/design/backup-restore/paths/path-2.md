**Name:** Separate shell backup container (`postgres:16-alpine` + `curl`, POSIX sh, no Python).

**Core idea**
- A small image gets `pg_dump` from the same major version as the test server. A POSIX `sh` script runs the Postgres dump and the Qdrant snapshot calls.
- Compose runs it as a one-shot service. The pre-migration dump is a second service, chained before `migrate` with `depends_on`.

**Files**
- `backup/Dockerfile`: `FROM postgres:16-alpine`, `apk add --no-cache curl jq` (assumption: jq is acceptable, because sh cannot parse Qdrant JSON safely). It sets a non-root user, copies the scripts, and sets no ENTRYPOINT.
- `backup/ota-backup.sh`: the entry point. Modes are `nightly`, `pre-migrate` and `restore-test`.
- `backup/lib.sh`: shared functions (`validate_id`, `atomic_write`, `prune`, `qdrant_curl`, `log`).
- `backup/restore-test.sh`: restore into a scratch target and compare.
- `server/tests/test_backup_script.py`: runs the scripts with stub `pg_dump`, `psql` and `curl` on PATH.
- `server/tests/test_backup_names_drift.py`: the drift test (see Names).
- `server/tests/integration/test_backup_restore.py`: gated by `OTA_TEST_DATABASE_URL`, as in #32 and #33.
- `docs/guides/backup.md`, plus the Backup section of `docs/data-model.md`.

**Compose (hardened like the others)**
- `backup`: `build: ./backup`, `command: ["ota-backup.sh","nightly"]`, `env_file: .env.backup`, `profiles: [ops]`, `restart: "no"`.
  - It has `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, `cpus: 0.2`, `mem_limit: 128m`, `pids_limit: 64`.
  - A bind mount `${OTA_BACKUP_DIR}:/backups` is writable. `tmpfs: /tmp` holds the lock file and temp files.
  - The owner runs it from host cron with `docker compose run --rm backup`.
- `backup-pre`: same image, command `pre-migrate`, no profile.
  - `migrate` gets `depends_on: backup-pre: condition: service_completed_successfully`.
  - Budget: the new services are one-shot and run one at a time, so the stack total of 1.2 CPU and 1800 MB stays valid. This is an assumption, because compose limits do not sum across sequential runs.
- `postgres-test` and a new `qdrant-test` (profile `test`) are the CI targets. The image tag for `qdrant-test` is OPEN.

**Pre-migration trigger**
1. `backup-pre` runs `psql -tAc "SELECT count(*) FROM pg_tables WHERE schemaname='ota_<id>'"`.
2. If the count is 0, it logs one line and exits 0.
3. Otherwise it runs `pg_dump -n ota_<id> -Fc --no-owner --no-acl` to `pre-<UTC>.dump.tmp`, then `sync` and `mv`.
4. A non-zero exit stops the chain, so `migrate` and `server` never start (fail closed).
- Deviation: the requirements say `migrate` "calls" the dump. Here compose orders it and `ota-migrate` stays unchanged. The dump runs before the advisory lock, so a concurrent migrate could change the schema between dump and lock. That is a small window.
- The `OTA_BACKUP_DIR`-unset skip becomes `OTA_BACKUP_PRE=off` in `.env.backup`. The script exits 0 with one log line.

**Data flow (nightly)**
1. Validate `OTA_DEVICE_ID` against the regex. Exit before any connection if it is invalid.
2. Take `flock` on `/tmp/ota.lock`, or a unique timestamped name plus the lock.
3. `pg_dump` to a temp file, then `sync` and rename to `ota_<id>-<UTC>.dump`. Chmod 600 (files) and 700 (directory).
4. If `OTA_QDRANT_URL` is set:
   - `curl` lists collections, and `jq` selects those starting with `ota_<id>_mem_`.
   - For each one, it POSTs a snapshot, downloads it to a temp name, renames it, and DELETEs the server-side copy.
5. `prune` keeps the newest N files that match its own name pattern in its own directory.
6. Exit non-zero if any step failed. A finished Postgres dump stays in place.

**Restore test in CI**
- `docker compose --profile test up -d postgres-test qdrant-test`, then `ota-migrate` (Python) builds the source schema.
- pytest seeds rows and points, runs `backup`, then runs `restore-test.sh`.
- The script restores with `pg_restore` into a scratch schema `ota_scratch_<random>`. `pg_restore -n` remaps nothing, so the dump goes into a scratch database and is renamed there (assumption). Alternative: restore into a throw-away database `scratch_<random>`.
- The marker is a comment on the scratch object (`COMMENT ... 'ota-scratch'`). The script refuses any target without the marker or without the `scratch_` prefix.
- It compares row counts of the 5 tables and `alembic_version`, the Qdrant point count, and one vector. A diff of the counts goes to the log.
- Restore into an existing target is refused.

**Names: duplicated, with a drift guard**
- The shell cannot import `ota_server.db.names`. It re-implements the regex `^[a-z0-9_]{1,40}$`, the prefix `ota_`, the schema `ota_<id>`, and the collection prefix `ota_<id>_mem_`. This is a duplication, and it is the main cost of this lens.
- The drift test parses these constants from `lib.sh`. It asserts they equal `DEVICE_ID_PATTERN`, `SCHEMA_PREFIX` and `schema_name()` for a table of valid and invalid ids. A second parametrised test runs `validate_id` through `sh`.
- Role names are not needed. The backup uses the app URL only.

**Secrets**
- Use libpq env vars (`PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`) from `.env.backup`. Never put a URL with a password in argv. (The Python code uses `OTA_DATABASE_URL`, so this is a different env contract.)
- Qdrant key: write `header = "api-key: $KEY"` through `printf` (a builtin) into `curl -K -` on stdin. Never in argv.
- No `set -x`. Stderr from `pg_dump` and `curl` is cut to its first line, and `curl` uses `-sS` without `-v`.
- `.env.backup` is a new env file. The server never reads it. Never open `.env`.

**Fit**
- No Python dependency. The new image is justified because `pg_dump` 16 is already in `postgres:16-alpine`, so no apt layer is needed in the server image.
- Constraints 1 to 6 are met by the script. Constraint 7 is met only through the pytest wrappers (see Tests).
- The three key requirements:
  - One-command backup: met.
  - Proven restore: met in CI.
  - Pre-migration safety dump: met, via compose ordering.

**Tests (shell is invisible to coverage, mypy and `gate.sh`)**
- Stub-based pytest runs the scripts with fake `pg_dump`, `psql` and `curl`, and no Docker. It covers:
  - invalid id (no connection);
  - empty schema is a no-op in pre mode;
  - `pg_dump` failure removes the partial file;
  - Qdrant failure exits non-zero and keeps the dump;
  - the marker secret is absent from captured stdout, stderr and the stub argv log;
  - pruning touches only its own files.
- Coverage: the 90% rule applies to Python. The shell has no line coverage, so the stub tests are the only proof. This is the weak point.
- `gate.sh`: add `shellcheck` and `sh -n` (assumption: shellcheck is available, or the gate skips it with a warning). Add `hadolint` as optional.
- Integration tests (the real restore compare) are skipped without `OTA_TEST_DATABASE_URL`. They also need `qdrant-test`, so use a second env var `OTA_TEST_QDRANT_URL`.

**Failure modes**
- Handled: missing or failing `pg_dump`, unreachable Qdrant, partial files, two runs at once, and a bad id.
- Handled in tests: a count mismatch gives a diff.
- Not handled: a secret leaked by a future shell edit, because only the marker test guards it. Also the window between `backup-pre` and `migrate`.

**Effort:** M to L. It adds an image, a CI service, and a drift guard, and the shell needs separate test scaffolding.

**Risks**
1. Duplicated names and regex can drift. The drift test is the only guard.
2. The shell has no coverage, so the 90% metric says little about it. Parsing Qdrant JSON in sh depends on `jq`.
3. The pre-migration dump is outside `migrate`, so it is not under the advisory lock. The requirements ("migrate calls it") and `migrate` fail-closed semantics need the owner's sign-off.
- Also OPEN: the `pg_restore` target for a schema-only dump, and a second Alpine/Postgres version for production 15.

**Choose it when:** you want the smallest runtime change, with no new Python in the server image, and you accept shell-level test limits and duplicated names.
