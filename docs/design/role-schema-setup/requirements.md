# Requirements: role and schema setup per instance (issue #33)

Source: `docs/data-model.md` (Isolation per instance, Migrations), `docs/delivery-plan.md` (M5) and `docs/design/alembic-migrations/decision.md` (OPEN item for #33). Size: M.

The user was asleep for this run. Each question that grill-me would ask was answered from the docs with the safest default. Each such answer has the tag `Self-answered`.

## Business Goals
- The owner creates the Postgres role and schema for one new device instance with one command. Today `migrate` creates only a bare schema in dev, and nothing creates roles.
- One instance cannot read or change the data of another instance, even on a shared Postgres.
- The server at run time cannot change the schema (no DDL). `migrate` can.
- Why now: #34 (backup), #35 (pages), #36 (login) and #37 (retention) all need a stable role and a stable schema owner.
- Self-answered: the script is run by the owner by hand, once for each device, before the first `migrate`. It is not part of the compose start.

## Technical Constraints
1. `DEVICE_ID` matches `^[a-z0-9_]{1,40}$`. Names come from `ota_server.db.names` only. SQL identifiers go through `psycopg.sql.Identifier`. Passwords go through `sql.Literal` (DDL has no bind parameters).
2. The script uses the existing stack: Python, psycopg, and the `ota_server.db` package. No new dependency and no new container. The image has no `psql`, so the script is Python.
3. Two roles for each instance (this closes the OPEN item of #32): an owner role that holds DDL rights and is used by `migrate`, and a runtime role that has DML rights only and is used by `server`. Both roles are limited to their own schema.
4. The schema is owned by the owner role. `REVOKE ALL ON SCHEMA public FROM PUBLIC` and `REVOKE CONNECT ... FROM PUBLIC` change the shared database, so the script does not run them. Self-answered: they are manual steps in the owner guide (no `--harden-public` flag in v1, see `decision.md`).
5. The runtime role has these settings: `statement_timeout=10s`, `idle_in_transaction_session_timeout=30s`, `search_path=ota_<id>`. The owner role has the same `search_path`. The `migrate` session keeps its own timeouts (#32 rule 2).
6. Default privileges: tables and sequences that the owner creates later give DML to the runtime role. A migration needs no `GRANT` line.
7. The admin connection uses an env var (`OTA_ADMIN_DATABASE_URL`). The role passwords come from env vars. Secrets never come from argv, and they never appear in a log line, an exception, or a file in the repo. Self-answered: no password generation or printing in the first version.
8. The script is idempotent: a second run changes nothing and exits 0. A password change happens only with an explicit `--rotate-passwords` flag.
9. No `DROP` command in this issue (a destructive action). Teardown is a manual step in the guide.
10. Tests: unit tests without Postgres, and integration tests that skip without `OTA_TEST_DATABASE_URL` (the #32 pattern). `gate.sh` stays green without Docker.
11. Docs: update `docs/data-model.md` and add a short owner guide.

## Edge Cases
- Run twice in a row: the second run changes nothing.
- The role exists but the schema does not, and the reverse.
- The schema exists and belongs to another role (for example one that `migrate` made in dev): the script stops with an error and changes nothing (no silent `ALTER OWNER` on shared data). Self-answered: safest default.
- Two instances (`kitchen`, `kids_room`) on one database: separate roles, and neither can read the other.
- `DEVICE_ID` that is empty, 41 characters long, upper case, or holds a quote: exit non-zero before any connection.
- A password that holds a quote, a backslash or a non-ASCII character: it is stored exactly, with no SQL injection.
- A missing password env var: exit non-zero before any connection.
- Two copies of the script run at once: they use the same advisory lock as `migrate`, and both exit 0.
- The admin role has no `CREATEROLE` right: exit non-zero with a clear message.

## Failure Modes
- Any statement fails: the whole setup rolls back (DDL in one transaction). No half-made role stays. Exit code is not 0.
- Postgres is unreachable: exit non-zero with a log line that has no URL and no password.
- The password enters no log, no exception text, no `repr`. A test checks this.
- A run with a wrong admin password does not echo the URL.
- The owner sees one line per step (`role created`, `role exists`, `schema created`, `grants applied`) and no secret.

## Success Metrics
- On Postgres 16 CI: after setup, the runtime role can run `SELECT`, `INSERT`, `UPDATE`, `DELETE` on all tables that `migrate` made, and 0 of `CREATE TABLE`, `DROP TABLE`, `ALTER TABLE` succeed (3 of 3 denied).
- With the owner role, `migrate` upgrade, downgrade and upgrade pass (3 of 3 exit 0) when the owner has no `CREATE` on the database.
- Cross-instance: a role of instance A gets `permission denied` on 100% of tested statements on schema B (at least 4 statement kinds).
- Second run: 0 changes, exit 0. Two parallel runs: both exit 0, 1 role of each kind.
- 0 password strings in captured logs, in exception text, and in `repr` of settings (tested with a marker password).
- Coverage of the new module is at least 90% (the project `fail_under`).
- `gate.sh` is green without Docker.

## Open
- OPEN: the real Postgres version and `CREATEROLE` rights on the home stack (inherited from #32). Tests use 16. Accepted risk: the owner checks with the guide.
