# Database setup

The compose stack runs this setup for you. The one-shot service `db-setup` runs `ota-db-setup` before `migrate`. Read this guide to know what it does, or to run it by hand.

## Roles and URLs
Each instance has two roles. The owner role is `ota_<id>_owner`. The app role is `ota_<id>_app`. The `<id>` is your `OTA_DEVICE_ID`.

You need three database URLs.
- Admin URL (`OTA_ADMIN_DATABASE_URL`). Only `ota-db-setup` uses it. Keep it in your shell, not in a file.
- Owner URL. `migrate` uses it. Put it in `.env.migrate` as `OTA_DATABASE_URL`.
- App URL. The server uses it. Put it in `.env` as `OTA_DATABASE_URL`.

The server must never see the owner URL or the admin URL. The setup script `scripts/setup.sh` writes three env files. All have mode 600 and Git ignores them.
- `.env` goes to the server. It holds the app URL.
- `.env.migrate` goes only to `migrate`. It holds the owner URL.
- `.env.setup` goes only to `postgres` and `db-setup`. It holds the Postgres password, the admin URL and the two role passwords.

The files `.env.example`, `.env.migrate.example` and `.env.setup.example` show the layout with placeholders.

`migrate` runs as the owner role. The owner role needs no `CREATE` on the database. The server runs as the app role. The app role can read and write rows. It cannot change the schema.

## Run the setup by hand
With compose, run `docker compose up` and the service `db-setup` does this. Use the steps below only for a Postgres that compose does not start. `ota-db-setup` reads the process environment only. It never reads `.env`. Export the admin URL and the two passwords in the shell.

1. Set `OTA_ADMIN_DATABASE_URL`, `OTA_DEVICE_ID`, `OTA_OWNER_DB_PASSWORD` and `OTA_APP_DB_PASSWORD` in your shell.
2. Run `ota-db-setup`.
3. Set the app URL in `.env` and the owner URL in `.env.migrate`.
4. Start the stack with `docker compose up`. The service `db-setup` then finds nothing to change.

The admin role needs `CREATEROLE`. On PostgreSQL 16, the script grants the admin `SET` on the owner role. A superuser needs no grant. A role that is not a superuser also needs `CREATE` on the database, because the script creates the schema. The owner and app roles never need `CREATE` on the database.

Both password variables are required on every run. The script sets a password only when it creates a role. To set a new password, run `ota-db-setup --rotate-passwords`.

PostgreSQL 15 or newer is required. Older versions let PUBLIC create in the `public` schema.

The admin role keeps `ADMIN OPTION` on the roles it creates. Treat the admin credential as high value. Use it only for setup.

A second run changes nothing. The script never drops anything. It never changes shared objects.

The script hashes each password on the client with SCRAM-SHA-256. The Postgres statement log can show the `CREATE ROLE` text. It shows only the verifier. It never shows the password.

Connect directly to Postgres. A pooler breaks the session lock.

## Manual REVOKE statements
The script does not change shared objects. Run these two statements once, as a superuser or the database owner.

```sql
REVOKE CONNECT ON DATABASE <dbname> FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
```

The first statement stops other roles from connecting. The script grants `CONNECT` to the two roles of each instance. The second statement stops other roles from using the `public` schema.

## Accepted risks
The app role can change `alembic_version`. A compromised server could break the migrations. We accept this.

Any role with `CONNECT` can hold the advisory lock of an instance. It can delay setup or `migrate`. We accept this.

## TEMPORARY privilege
The `TEMPORARY` privilege keeps the PostgreSQL default. Every role can create temporary tables. We accept this.

## One DEVICE_ID per cluster
Role names are cluster-wide. Use one DEVICE_ID per cluster. Two databases in one cluster must not share a DEVICE_ID.

## Retention job
The retention job deletes conversations older than `retention_days`. See `docs/data-model.md` for the rules.
- Use `--dry-run` to count the rows the job would delete. It deletes nothing.
- A cron entry is optional. The server can run the job on its own.
- The first run starts 60 s after server start and has no batch limit: one run deletes the whole backlog. After a long backlog, take `pg_dump -n ota_<id>` before you start the server. The delete cannot be undone.

## Teardown
The script has no `DROP`. Do these steps by hand, as an admin.
1. Run `DROP OWNED BY ota_<id>_app;`.
2. Run `DROP SCHEMA ota_<id> CASCADE;`.
3. Run `DROP OWNED BY ota_<id>_owner;`.
4. Run `DROP ROLE ota_<id>_app;`.
5. Run `DROP ROLE ota_<id>_owner;`.

## Dev recovery
A dev `migrate` can create the schema before the setup runs. The dev user then owns that schema. The setup stops when another role owns the schema. Use a fresh database. Or drop the schema by hand and run the setup again.
