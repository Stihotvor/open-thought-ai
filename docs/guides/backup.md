# Backup and restore

Use this guide to run the nightly backup and to test the restore each month.

## What the backup holds
The backup has two parts.
- A `pg_dump` file of the schema `ota_<id>`. The `<id>` is your `OTA_DEVICE_ID`.
- A Qdrant snapshot of each collection with the prefix `ota_<id>_mem_`. Without `OTA_QDRANT_URL`, the backup skips Qdrant.

The dump holds all conversation text. Treat each backup file as private data. The backup has no encryption.

Targets: RPO 24 h and RTO 1 h.

## Set up
1. Make a backup directory on the host. Set the owner to uid 10001 and the mode to 700. Files in it get mode 600.
2. Set `OTA_BACKUP_DIR` to that path in `.env`. Compose mounts it as `/backup`.
3. Copy `.env.backup.example` to `.env.backup`. Set the mode to 600. Git ignores `.env.backup`.
4. Set the variables in `.env.backup`.

| Variable | Use |
|---|---|
| `OTA_DATABASE_URL` | App URL (role `ota_<id>_app`). Connect directly to Postgres. |
| `OTA_DEVICE_ID` | Your device id. |
| `OTA_QDRANT_URL` | Qdrant URL. Optional. |
| `OTA_QDRANT_API_KEY` | Qdrant API key. |

Only the `backup` container reads `.env.backup`. It never reads `.env` or `.env.migrate`. The nightly run uses the app URL. It never uses the admin URL.

## Run the backup
Run this command by hand to test.

```
docker compose run --rm backup
```

Add the same command to host cron or to a systemd timer. Compose has no scheduler. Run it once each night.

The script keeps the newest 7 nightly files and the newest 3 pre-migration files. It deletes only files with its own name pattern in its own directory. Qdrant archives are pruned the same way, with the same keep count per collection, and only after a successful snapshot. A failed run never deletes older backups.

If Qdrant fails, the script keeps the finished Postgres dump and exits with a non-zero code.

## Pre-migration dump
When `OTA_BACKUP_DIR` is set and the schema has tables, `migrate` writes a dump before each migration. This holds for upgrade and for downgrade. It uses the owner URL. If the dump fails, the migration stops.

A long dump counts against the 5 min lock poll of other `migrate` runs. A second `migrate` can time out while the first dump runs.

## Check the versions
The image carries `pg_dump 17`. The backup stops when the `pg_dump` major version is lower than the server major version. Before the first run, check the version of the home stack Postgres and the home stack Qdrant. Postgres must be 17 or lower. Qdrant must have a REST API 1.x.

## Monthly restore test
Run this test once each month. It proves that you can restore.

You need a throw-away Postgres server. It must hold an empty database named `ota_scratch_allowed`. The test refuses to run on a server without it. Do not add this database to your production server.

1. Run `docker compose run --rm backup` to make a fresh backup.
2. Set `OTA_SCRATCH_ADMIN_URL` to the throw-away server. The role needs `CREATEDB`.
3. For Qdrant, set `OTA_TEST_QDRANT_URL` to a throw-away Qdrant server. The test never uses `OTA_QDRANT_URL`.
4. Run `ota-restore-check`.
5. Read the result. The test restores into a new database named `ota_scratch_<random>` and a new collection with the same prefix. It compares row counts, constraints, indexes, `alembic_version` and the turn id sequence. It inserts one turn row and checks that the id continues. It drops only what it created.
6. Time the run. Write the time down. Compare it with the RTO of 1 h.

Notes on the test:
- `ota-restore-check` compares the restored copy with the live source. Run it right after a backup on a quiet system, or the counts differ. Version 1 has no manifest.
- Restore only dumps that you made yourself. The restore runs the dump as SQL on the scratch server.
- `pg_dump` errors in the logs can name the host and the user. Treat shipped logs as sensitive.

If the test fails, stop. Find the cause before the next migration.

## Off-site copy
The backup stays on the same host as the data. Copy the backup directory off the host. Use a tool that keeps the modes 700 and 600. The backup has no off-site copy and no encryption yet. This is open work.

## Restore for real
1. Create a new database. Run `ota-db-setup` on it.
2. Restore as the admin role with `SET ROLE` to the owner. The owner has no `CREATE` on the database and `ota-db-setup` already made the schema, so the pipeline drops the `CREATE SCHEMA` line. Never use `--clean` or `--create`. `pg_dump` 17 adds a setting that servers older than 17 do not know, so the pipeline removes that line too. Replace `<id>` with the device id.
   ```sh
   pg_restore --no-owner --no-acl -f - FILE \
     | grep -v -e '^SET transaction_timeout = 0;$' -e '^CREATE SCHEMA ota_<id>;$' \
     | { echo 'SET ROLE ota_<id>_owner;'; cat; } \
     | psql -X -v ON_ERROR_STOP=1 --single-transaction -d DB
   ```
   The tables then belong to the owner, and the default privileges give the app role DML.
3. Check that the server runs with the app role.
4. Restore the Qdrant snapshot with `POST /collections/<name>/snapshots/upload?priority=snapshot`.
