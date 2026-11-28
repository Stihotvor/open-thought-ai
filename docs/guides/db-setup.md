# Database setup

Run this guide once for each device, before the first `migrate`.

## Roles and URLs
Each instance has two roles. The owner role is `ota_<id>_owner`. The app role is `ota_<id>_app`. The `<id>` is your `OTA_DEVICE_ID`.

You need three database URLs.
- Admin URL (`OTA_ADMIN_DATABASE_URL`). Only `ota-db-setup` uses it.
- Owner URL (`OTA_OWNER_DATABASE_URL`). `migrate` uses it. Compose passes it as `OTA_DATABASE_URL`.
- App URL (`OTA_APP_DATABASE_URL`). The server uses it. Compose passes it as `OTA_DATABASE_URL`.

`migrate` runs as the owner role. The owner role needs no `CREATE` on the database. The server runs as the app role. The app role can read and write rows. It cannot change the schema.

## Run the setup
1. Set `OTA_ADMIN_DATABASE_URL`, `OTA_DEVICE_ID`, `OTA_OWNER_DB_PASSWORD` and `OTA_APP_DB_PASSWORD` in your shell.
2. Run `ota-db-setup`.
3. Set the owner URL and the app URL for compose.
4. Start the stack with `docker compose up`.

The admin role needs `CREATEROLE`. On PostgreSQL 16, the script grants the admin `SET` on the owner role. A superuser needs no grant. A role that is not a superuser also needs `CREATE` on the database, because the script creates the schema. The owner and app roles never need `CREATE` on the database.

Both password variables are required on every run. The script sets a password only when it creates a role. To set a new password, run `ota-db-setup --rotate-passwords`.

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

## TEMPORARY privilege
The `TEMPORARY` privilege keeps the PostgreSQL default. Every role can create temporary tables. We accept this.

## One DEVICE_ID per cluster
Role names are cluster-wide. Use one DEVICE_ID per cluster. Two databases in one cluster must not share a DEVICE_ID.

## Teardown
The script has no `DROP`. Do these steps by hand, as an admin.
1. Run `DROP OWNED BY ota_<id>_app;`.
2. Run `DROP SCHEMA ota_<id> CASCADE;`.
3. Run `DROP OWNED BY ota_<id>_owner;`.
4. Run `DROP ROLE ota_<id>_app;`.
5. Run `DROP ROLE ota_<id>_owner;`.

## Dev recovery
A dev `migrate` can create the schema before the setup runs. The dev user then owns that schema. The setup stops when another role owns the schema. Use a fresh database. Or drop the schema by hand and run the setup again.
