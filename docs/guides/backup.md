# Backup and restore

The application has no built-in backup. Use the standard Postgres and Qdrant tools. This guide gives the commands.

## What to back up
The compose stack keeps its data in two named volumes:
- `pgdata` holds the Postgres data. Back up the database with `pg_dump` below. A copy of the volume files while Postgres runs is not safe.
- `firmware-out` holds the built firmware and the flasher files. Do not back it up. Run `docker compose run --rm firmware` to rebuild it.

The model caches (`speaches-cache`, `llm-cache`) hold downloaded models. They need no backup.

Back up these items:
- The Postgres schema `ota_<id>`. The `<id>` is your `OTA_DEVICE_ID`.
- Each Qdrant collection with the prefix `ota_<id>_mem_`. The full name is `ota_<id>_mem_<model_tag>`.

The roles are `ota_<id>_app` (the server uses it) and `ota_<id>_owner` (it owns the tables). See `docs/data-model.md` for the schema.

The dump holds all conversation text. Treat each backup file as private data. Make the backup directory mode 700 and the files mode 600. Keep an off-site copy of the files. The commands below do no encryption.

Targets: RPO 24 h and RTO 1 h.

Official references:
- Postgres: [pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html), [pg_restore](https://www.postgresql.org/docs/current/app-pgrestore.html).
- Qdrant: [snapshots](https://qdrant.tech/documentation/concepts/snapshots/).

## Before you start
- Install `pg_dump` and `pg_restore` on a host that can reach Postgres. The server image does not carry them.
- The major version of `pg_dump` must be at least the server major version. Check both with `pg_dump --version` and `SHOW server_version;`.
- Give the password with `~/.pgpass` (mode 0600).
- Or give it with `PGPASSWORD` in the environment.
- Do not put the password in the command line or in a URL, because `ps` shows it.

## Postgres dump
Run this command each night with host cron or a systemd timer. Use the app role (`ota_<id>_app`). It needs read access only.

```bash
umask 077
pg_dump -n ota_<id> -Fc --no-owner --no-acl -h HOST -U ota_<id>_app -d DB \
  -f /backup/ota_<id>_$(date -u +%Y%m%dT%H%M%SZ).dump
```

The flags `-Fc --no-owner --no-acl` make a custom-format dump without owner and grant statements. The restore sets the owner.

Delete old files with your own rule, for example `find /backup -name 'ota_<id>_*.dump' -mtime +7 -delete`.

## Before a migration
Run the same dump by hand before each `ota-migrate` run. `ota-migrate` does not run it for you. Do it for upgrade and for downgrade. If the dump fails, do not migrate.

## Qdrant snapshot
Replace `QDRANT` with the Qdrant URL. Add `-H "api-key: $QDRANT_API_KEY"` when the server uses a key.

```bash
# list the collections and pick the ones with the prefix ota_<id>_mem_
curl -s "$QDRANT/collections"
# create a snapshot (the answer holds the snapshot name)
curl -s -X POST "$QDRANT/collections/ota_<id>_mem_<model_tag>/snapshots?wait=true"
# download it, then delete the copy on the server
curl -s -o ota_<id>_mem_<model_tag>.snapshot "$QDRANT/collections/ota_<id>_mem_<model_tag>/snapshots/SNAPSHOT"
curl -s -X DELETE "$QDRANT/collections/ota_<id>_mem_<model_tag>/snapshots/SNAPSHOT"
```

## Monthly restore test
Run this monthly test on throw-away containers. Never run it on real data. The test passes when the counts match and the run takes less than the RTO of 1 h.

```bash
docker run -d --rm --name ota-pg-scratch -e POSTGRES_PASSWORD -p 55432:5432 postgres:16
docker run -d --rm --name ota-qd-scratch -p 56333:6333 qdrant/qdrant
```

Set `POSTGRES_PASSWORD` in the environment first. Remove the containers with `docker stop ota-pg-scratch ota-qd-scratch`.

1. Make a fresh dump and a fresh snapshot.
2. Create an empty scratch database, for example `createdb ota_scratch_test`.
3. Run `ota-db-setup` on it. See `docs/guides/db-setup.md`.
4. Restore the dump with the pipeline in "Restore for real" below.
5. Compare the row count of each table with the source: `conversation`, `turn`, `settings`, `mcp_server`, `tool`. Compare `alembic_version` too. Run this on both sides:
   ```bash
   psql -X -d DB -c "SELECT relname, n_live_tup FROM pg_stat_user_tables WHERE schemaname = 'ota_<id>' ORDER BY relname;"
   ```
   Run `ANALYZE` first, or use `SELECT count(*)` per table for exact counts.
6. Restore the Qdrant snapshot into a scratch collection (see below). Compare the point count:
   ```bash
   curl -s -X POST "$QDRANT/collections/ota_<id>_mem_<model_tag>/points/count" -H 'Content-Type: application/json' -d '{"exact": true}'
   ```
7. Time the run. Compare it with the RTO of 1 h.
8. Drop the scratch database and the scratch collection.

If the test fails, stop. Find the cause before the next migration.

## Restore for real
1. Create a new database. Run `ota-db-setup` on it.
2. Restore as the admin role with `SET ROLE` to the owner. The owner has no `CREATE` on the database and `ota-db-setup` already made the schema, so the pipeline drops the `CREATE SCHEMA` line. Never use `--clean` or `--create`. Replace `<id>` with the device id.
   ```bash
   pg_restore -f - --no-owner --no-acl FILE \
     | grep -v -e '^SET transaction_timeout = 0;$' -e '^CREATE SCHEMA ota_<id>;$' \
     | { echo 'SET ROLE ota_<id>_owner;'; cat; } \
     | psql -X -v ON_ERROR_STOP=1 --single-transaction -d DB
   ```
   The `SET transaction_timeout` filter is needed only when `pg_dump` is version 17 or newer and the server is older than 17. The tables then belong to the owner, and the default privileges give the app role DML.
3. Check that the server runs with the app role.
4. Restore the Qdrant snapshot into an empty collection:
   ```bash
   curl -s -X POST "$QDRANT/collections/ota_<id>_mem_<model_tag>/snapshots/upload?priority=snapshot" \
     -F snapshot=@ota_<id>_mem_<model_tag>.snapshot
   ```

Restore only dumps that you made yourself. The restore runs the dump as SQL.

## Open items
- Check the Postgres and Qdrant versions of the home stack. Compare `pg_dump --version` with the server version.
- Choose an off-site copy and encryption for the backup files. This guide does not cover them.
