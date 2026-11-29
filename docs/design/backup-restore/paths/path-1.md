Name: library function plus thin CLI inside the existing server image (the `ota-db-setup` pattern).

Core idea: a new `ota_server.db.backup` library runs `pg_dump` as a subprocess and talks to Qdrant through `httpx`. Two console scripts, `ota-backup` and `ota-restore-check`, wrap it. `migrate()` calls the same library for the safety dump.

**Modules** (under `server/src/ota_server/db/`, plus `qdrant.py` and `restore_check.py`)
- `names.py` adds `collection_prefix(id)`, which returns `ota_<id>_mem_`. It also adds `scratch_schema(rand)` and `scratch_collection(rand)`. Both carry a marker prefix, `ota_scratch_`, so the restore check can refuse any other target.
- `backup_settings.py` has `BackupSettings`, which reads env only.
  - Fields: `device_id`, `backup_dir`, `backup_database_url` (a `SecretStr`, defaulting to the app URL), `qdrant_url`, `qdrant_api_key` (a `SecretStr`), `keep`.
  - Its `repr` hides all secrets.
- `backup.py` has `backup_instance(settings, kind="nightly"|"premigrate") -> BackupResult`.
  - `dump_postgres()` runs `pg_dump -n ota_<id> -Fc --no-owner --no-acl -f <tmp>`. It passes `-h`, `-p`, `-U` and `-d` as separate parts, never the URL. The password goes in the `PGPASSWORD` env of the child process only.
  - The dump writes to `<name>.part`, then `fsync`, then `rename` to `ota_<id>_<kind>_<UTC>.dump`.
  - `prune()` matches only its own name pattern.
  - `schema_has_tables()` is one read-only query.
- `qdrant.py` has `snapshot_collections(client, prefix, dir)`. It lists collections by prefix, then runs create snapshot, stream download, and delete the server-side copy. Every collection gets its own file. An `api-key` header is the only place the key appears. Errors are re-raised with a fixed message and `from None`.
- `restore_check.py` has `restore_check(settings, dump, scratch_url, qdrant_scratch_url)`. It rejects any target without the scratch marker. It refuses a target that already exists. It runs `pg_restore --no-owner --no-acl` into a scratch schema, compares the 5 table counts and `alembic_version` with the source, and restores the Qdrant snapshot into a scratch collection and compares the point count and one vector. A mismatch gives a diff of the counts.
- `backup_cli.py` and `restore_cli.py` follow the `cli.py` shape: an injected `load` and `fn`, exit codes 0, 1 and 2, and one log line per step.
- `pyproject.toml` adds `ota-backup` and `ota-restore-check` entry points. There is no new Python dependency.

**Data flow (nightly)**
1. `ota-backup` validates `DEVICE_ID` with `schema_name()` before any connection. It creates the backup dir with mode 700.
2. It takes a file lock (`flock` on `<dir>/.lock`, non-blocking). Unique UTC names make parallel runs safe.
3. It checks the schema exists and has tables. If not, it exits with an error (or does nothing when `kind=premigrate`).
4. It dumps Postgres, then snapshots each Qdrant collection (skipped with one log line when `OTA_QDRANT_URL` is unset).
5. It prunes the oldest files (7 nightly, 3 premigrate). The exit code is non-zero if Qdrant failed, and the finished Postgres dump stays.

**pg_dump in the image**
- Add one `RUN apt-get install -y --no-install-recommends postgresql-client-17` layer, then clear the apt lists. It goes before `USER ota`.
- I take client 17 because it is at least the server version (16 in tests, 15 or newer in production). A pg_dump of version N dumps servers of version N or older.
- Assumption: `python:3.12-slim` is Debian 13 (trixie) today, which ships `postgresql-client-17`. Check this with `docker run python:3.12-slim cat /etc/os-release` and `apt-cache policy`. If the base is bookworm, it only has client 15. Then either add the PGDG repo (a new trust root) or pin the base to trixie.
- Assumption: the extra size is about 20 to 35 MB (client binaries plus `libpq5` and a few libraries). Measure with `docker image ls` before and after, and put the number in the record. No new image or container is needed.
- The `migrate` service uses the same image, so `pg_dump` is available there with no change.
- Add a build-time `RUN pg_dump --version` smoke check. The test also asserts that the major version is at least the server's.

**Compose changes**
- `backup` is a one-shot service with `profiles: [ops]` and `restart: "no"`. It uses the same hardening as `migrate`: `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, `cpus: 0.2`, `mem_limit: 128m`, `pids_limit: 64`. It has `command: ["ota-backup"]` and its own `env_file: .env.backup` (app URL, Qdrant URL and key). It never reads `.env.migrate`.
- The profile keeps it out of `up`, so the stack CPU and RAM budget holds. The host cron line is `docker compose run --rm backup`. Compose holds no scheduler.
- The backup dir is a bind mount, `${OTA_BACKUP_DIR}:/backup`. It is the only writable path.
- For `read_only`, add `tmpfs: /tmp` (16m) because `pg_dump` and `httpx` may want a temp file. The `.part` file lives on the bind mount, so the rename is atomic on one filesystem.
- The mount must be owned by uid 10001 with mode 700. The guide says so.
- `migrate` gets the same bind mount and `OTA_BACKUP_DIR=/backup`. Nothing else changes for it.

**Pre-migration hook**
- In `migrate._run_locked`, after the lock and `_ensure_schema` but before `run(...)`, call `backup_instance(kind="premigrate")` only when `OTA_BACKUP_DIR` is set. `DbSettings` gets an optional `backup_dir`.
- The dump uses the owner URL, which `migrate` already has.
- The advisory lock is already held, so no second lock is needed for Postgres.
- A failed dump raises `MigrationError`, which fails closed. An empty schema is a no-op.
- Add an injectable `dump_fn` parameter to `migrate()`, in line with the existing `upgrade_fn`.
- Downgrade also takes the dump, because it changes data.

**Test plan**
- Unit tests inject `run` (subprocess) and an `httpx.MockTransport`, so `gate.sh` stays Docker-free.
  - They cover argv (no URL or password in it, and `PGPASSWORD` only in env), the temp-then-rename step, prune scope, a non-zero `pg_dump` exit (partial file removed, first stderr line logged), and a missing binary.
  - They cover Qdrant with several collections, a 401, and an unreachable server.
  - They cover the file lock and `DEVICE_ID` validation.
  - A marker secret test checks logs, exceptions and `repr`.
  - They check that the pre-migrate hook runs once on a non-empty schema and not on an empty one.
- Integration tests skip without `OTA_TEST_DATABASE_URL` (postgres-test, PG16).
  - They run `migrate`, insert rows, run the backup, restore into a random scratch schema, and compare the 5 tables and `alembic_version`.
  - They check that a non-scratch target is refused and an existing target is refused.
- Qdrant integration is gated by `OTA_TEST_QDRANT_URL`. This needs a new `qdrant-test` service with `profiles: [test]` and a pinned `qdrant/qdrant:v1.x` image (assumption: the tag is chosen at build time). It binds to localhost and sets a test API key. The test creates a collection with N points, snapshots it, restores it into a scratch collection, and compares the count and one vector.
- Target is at least 90% coverage on the new modules.

**Fit**
- It adds no dependency, no new image, and no new container beyond the `ops` one-shot. It reuses `names`, `lock`, the `SecretStr` pattern and the CLI shape.
- Business goals 1 to 4 are covered. The owner makes a backup with one command. The restore proof runs on throw-away services. RPO is 24 h through host cron. The safety dump runs before each migration.

**Failure modes**
- Handled: missing or failing `pg_dump`, partial file, disk full, Qdrant down (Postgres dump kept), parallel runs, bad `DEVICE_ID`, existing restore target, secret leaks.
- Not handled: backups on the same host as the data (off-site copy and encryption are out of scope), and a scheduler. Both are owner steps.

**Effort:** M. It is about 5 small modules, one Dockerfile layer and one compose service, mirroring #33.

**Risks**
1. The Debian base release decides which `postgresql-client` version `apt` offers. The PGDG fallback adds a trust root.
2. The `read_only` bind mount has uid and mode pitfalls (10001, 700), and a wrong owner gives a confusing failure. The image grows by tens of MB for a rarely run tool. Both the server and `migrate` carry it, and it cannot be removed from the server image without a second build target.
3. The app role may lack read access to all objects (sequences and other items). The dump could then be incomplete in a way row counts do not show. The integration test must dump with the app role. The Qdrant snapshot API shape is unchecked, because the repo has no Qdrant code and the exact version is OPEN.

**Choose it when:** you want the smallest change that reuses the #32 and #33 code, tests and hardening, and you accept a larger server image.
