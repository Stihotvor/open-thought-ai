# Backup and restore

The compose stack can make a backup each night. It is off until you turn it on. Targets: at most 24 h of lost data (RPO), and a restore in less than 1 h (RTO).

## What is in a backup
| File | Content |
|---|---|
| `ota_<id>_<time>.dump` | The Postgres schema `ota_<id>`: conversations, settings, tools, the login log. |
| `ota_<id>_mem_<model>_<time>.snapshot` | One Qdrant memory collection. Only with [long-term memory](memory.md) on. |

`<id>` is your `OTA_DEVICE_ID`. `<time>` is in UTC.

The files hold all conversation text and are not encrypted. The backup makes the directory mode 700 and the files mode 600.

Not in a backup:
- `.env`, `.env.migrate` and `.env.setup`. Keep a copy of them in a safe place, for example a password manager.
- The volume `firmware-out`. Run `docker compose run --rm firmware` to rebuild it.
- The model caches (`speaches-cache`, `llm-cache`). They download again.

## Turn it on
1. Make the directory on the host, next to `compose.yaml`:
   ```bash
   mkdir -m 700 backups
   ```
2. Add `backup` to the profiles in `.env`:
   ```bash
   COMPOSE_PROFILES=local,backup
   ```
   Without local models, write `COMPOSE_PROFILES=backup`.
3. If `id -u` and `id -g` do not both print 1000, add them to `.env`, for example `OTA_BACKUP_USER=1001:1001`.
4. Start it and look at the log:
   ```bash
   docker compose up -d --build
   docker compose logs backup
   ```

The first backup starts at once. The log shows a line `saved ota_<id>_...dump`.

| Variable in `.env` | Meaning | Default |
|---|---|---|
| `OTA_BACKUP_TIME` | Time of the backup, in `OTA_TIMEZONE` | `03:00` |
| `OTA_BACKUP_KEEP_DAYS` | Files older than this are deleted | `7` |
| `OTA_BACKUP_DIR` | Directory on the host | `./backups` |
| `OTA_BACKUP_USER` | User and group that own the directory | `1000:1000` |

- If the host was off at that time, the backup runs at the next start.
- If a backup fails, the log has a line with `ERROR` and the next try is one hour later. A failed backup leaves no `.dump` or `.snapshot` file.
- Old files are deleted at each run. The newest file of the database and of each memory collection always stays. After a change of the embedding model, delete the last snapshot of the old collection yourself.

Nobody gets a message when a backup fails. Look at the files from time to time: `ls -l backups`.

## Backup by hand
Make one before each update that can migrate the database, and before each `ota-migrate` run. If it fails, do not migrate.

```bash
docker compose run --rm --no-deps backup now
```

`--no-deps` matters: without it, compose runs the migration first.

## Keep a copy on another machine
A backup on the same disk does not help when the disk fails. Copy the directory each day from another machine, for example with cron there:

```bash
rsync -a --chmod=D700,F600 HOST:open-thought-ai/backups/ ota-backups/
```

`rsync` without `--delete` keeps old files, so delete them there yourself. Use an encrypted disk, or a tool with encryption such as [restic](https://restic.net/).

## Deleted history in old backups
"Forget everything" and the retention job do not reach the backups. Deleted conversations and facts stay in the files:
- For `OTA_BACKUP_KEEP_DAYS` days (default 7), and up to one day more until the next run.
- Longer, if the backup is turned off or fails: then nothing deletes the newest file.
- In each copy on another machine, until you delete it there.

To remove them now, delete the files and make a new backup:

```bash
rm backups/ota_*
docker compose run --rm --no-deps backup now
```

## Restore the database
Restore only files that you made yourself: the restore runs the dump as SQL. The restore goes into a new, empty database. The old one stays until you drop it.

1. On a new machine, install the stack first ([user guide](user-guide.md)) with the same `OTA_DEVICE_ID`. You can use your saved `.env` files.
2. Stop what uses the database:
   ```bash
   docker compose stop server backup
   docker compose up -d postgres
   ```
3. Create the new database:
   ```bash
   docker compose exec -T postgres createdb -U postgres ota_restored
   ```
4. Change the database name at the end of `OTA_DATABASE_URL` in `.env` and `.env.migrate`, and of `OTA_ADMIN_DATABASE_URL` in `.env.setup`, from `/ota` to `/ota_restored`. Then create the schema and the rights:
   ```bash
   docker compose run --rm db-setup
   ```
5. Restore. Replace `<id>` and `FILE`:
   ```bash restore
   docker compose exec -T postgres pg_restore -f - --no-owner --no-acl < FILE \
     | grep -v -e '^SET transaction_timeout = 0;$' -e '^CREATE SCHEMA ota_<id>;$' \
     | { echo 'SET ROLE ota_<id>_owner;'; cat; } \
     | docker compose exec -T postgres psql -U postgres -X -q -v ON_ERROR_STOP=1 --single-transaction -d ota_restored
   ```
   `db-setup` already made the schema, so the command drops that line. `SET ROLE` gives the tables to the owner role. Never use `--clean` or `--create`.
6. Start the stack: `docker compose up -d`. It applies newer migrations, if there are any. Look at the History page.

## Restore the memory
Stop the server first. Replace `QDRANT` with the Qdrant URL. Add `-H "api-key: $OTA_QDRANT_KEY"` when Qdrant has a key. The name of the collection is the file name without `_<time>.snapshot`.

```bash
curl -sS --fail -X POST "$QDRANT/collections/ota_<id>_mem_<model>/snapshots/upload?priority=snapshot" \
  -F snapshot=@backups/ota_<id>_mem_<model>_<time>.snapshot
```

This replaces the facts in the collection. Use a Qdrant of the same minor version as the one that made the snapshot.

## Test your backup
A backup that you never restored may not work. Each month, restore the newest files on another machine or in a second copy of the stack, and look at the History page. Do not test on the running stack. Time it: the target is less than 1 h.

## Without compose
Run the same script from host cron or a systemd timer. It needs `bash`, `curl`, `jq`, `flock` and a `pg_dump` that is not older than the Postgres server. Set `OTA_DEVICE_ID`, `OTA_DATABASE_URL` (the app role) and `OTA_BACKUP_DIR`, then run `backup/backup.sh now`.

Official references: [pg_dump](https://www.postgresql.org/docs/16/app-pgdump.html), [pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html), [Qdrant snapshots](https://qdrant.tech/documentation/concepts/snapshots/).
