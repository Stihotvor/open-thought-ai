# Decision: role and schema setup per instance (issue #33)

## Context
See `requirements.md`. `migrate()` (#32) creates a bare schema in dev and sets no roles. The #32 record left one OPEN item for #33: split an owner role (DDL) from a runtime role (DML). The solution-architect and the dba agents reviewed two paths (2026-11-28). The user was asleep and put the solution-architect in charge of the choice (G1).

## Options
1. Library function `setup_instance(settings)` in `ota_server.db` plus a thin CLI `ota-db-setup`. Feasible with change.
2. Declarative SQL file run by `psql` in a one-shot container. Not feasible: it adds a container (constraint 2), copies the names and the lock key, echoes the password in errors, and its logic has no unit tests or coverage.

## Decision
Path 1. Both reviewers chose it. Path 2 is rejected. The ideas of the guard block and "lock first" carry over.

Rules the build must follow (from the dba and the solution-architect reviews):
1. Move the lock helpers (`_acquire_lock`, `_release`, `LOCK_APP_KEY`) from `migrate.py` into a shared `db/lock.py`. Setup and `migrate` use the same session lock `pg_try_advisory_lock(0x4F544149, hashtext(schema))`, a bounded poll, and unlock in `finally`.
2. All state checks (roles, schema owner) run after the lock, in one transaction. Only the input checks and the read-only `CREATEROLE` check run before it. Each `CREATE ROLE` sits behind a `pg_roles` check, and `duplicate_object` is a backstop (role names are cluster-wide).
3. Two roles for each instance: `ota_<id>_owner` and `ota_<id>_app`, both `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT`. The app role is never a member of the owner role. An existing role with other flags aborts the run and nothing changes.
4. The schema is created `AUTHORIZATION` the owner role. A foreign owner of an existing schema aborts the run. The admin needs the right to `SET ROLE` to the owner: on PG16 the script runs `GRANT owner TO admin WITH SET TRUE` (skip it when it exists or when the admin is a superuser). Branch on `server_version_num`.
5. `migrate` runs as the owner role (not the admin, not the app role). The owner needs no `CREATE` on the database. The compose `migrate` service and the guide say so.
6. `ALTER DEFAULT PRIVILEGES FOR ROLE owner IN SCHEMA ota_<id>`: DML on tables, `USAGE, SELECT, UPDATE` on sequences, for the app role. Also `GRANT USAGE ON SCHEMA` (never `CREATE`), one `GRANT` on existing tables and sequences, and `GRANT CONNECT ON DATABASE` to both roles.
7. `ALTER ROLE ... SET` on each run: `statement_timeout=10s` and `idle_in_transaction_session_timeout=30s` (app only), `search_path` (both).
8. Passwords: a client-side SCRAM-SHA-256 verifier (`psycopg.pq.PGconn.encrypt_password`), passed with `sql.Literal`. The cleartext never reaches the server statement log. Passwords are `SecretStr`, come from env only, and are never in argv, `repr`, logs or exceptions. psycopg errors are re-raised with a fixed message and `from None`. A password is set only on create or with `--rotate-passwords`.
9. The two password env vars are required on every run, also without `--rotate-passwords` (one simple rule).
10. The script does not touch shared objects. The `--harden-public` flag is NOT in v1. The two `REVOKE` statements (CONNECT and `public` schema) go into the owner guide as a manual step.
11. No `DROP` in code. Teardown and the dev recovery step (a dev `migrate` schema owned by the dev user: use a fresh database or drop it by hand) are manual steps in the guide.
12. Exit code 0 on success and on "nothing changed". One log line per step, with no URL and no password.
13. Tests: unit tests with an injected `connect`. Integration tests (gated by `OTA_TEST_DATABASE_URL`, Postgres 16) use a non-superuser `CREATEROLE` admin as well as the superuser. They cover: app DML works and DDL fails, including `CREATE` on `public` (3 of 3 denied); cross-instance denial for SELECT, INSERT, UPDATE, DELETE and CREATE; a second run changes nothing; two parallel runs; `migrate` up, down, up as the owner without database `CREATE`; a marker password absent from logs, exceptions and `repr`. The guide states whether `TEMPORARY` is accepted.
14. Update `docs/data-model.md` and the OPEN item in the #32 record. State in the guide that role names are cluster-wide: one `DEVICE_ID` per cluster.

## Self-answered grill-me questions
Each answer comes from the docs with the safest default. The user may change any of them.
- Run by hand, once for each device, before the first `migrate`. Not part of the compose start.
- The script never drops anything and never alters shared objects.
- A schema with a foreign owner stops the run.
- No password generation or printing in v1.
- The `--harden-public` flag was removed (architect review: it changes the shared database and adds a code path that does not deliver the goal).
- Lock type: a session lock, as `migrate` uses (dba review). The architect proposed a transaction lock. Both share one key space. The session lock wins because it reuses the `migrate` code with no copy.
- No new dependency or container.
- The success value of `setup_instance` is the list of step names that ran.
- The password env vars are `OTA_OWNER_DB_PASSWORD` and `OTA_APP_DB_PASSWORD`. The admin URL is `OTA_ADMIN_DATABASE_URL`.
- The integration test fixture creates a non-superuser `CREATEROLE` admin and drops it after the test.
- The `TEMPORARY` privilege keeps the PostgreSQL default (accepted, stated in the guide).

## Consequences
- `ota_server.db` gets `setup.py`, `setup_cli.py`, `lock.py`, and two role-name functions in `names.py`. `pyproject.toml` gets the `ota-db-setup` entry point.
- `migrate.py` imports the lock helpers from `lock.py`. The #32 tests must stay green.
- Production needs two DB URLs: the admin URL for `ota-db-setup`, the owner URL for `migrate`, the app URL for `server`.
- OPEN: the home stack Postgres version and `CREATEROLE` rights. The PG16 membership rules need the non-superuser integration test.
- A pooler would break the session lock (inherited from #32).
- The Postgres statement log can still show `CREATE ROLE` text, but only with the SCRAM verifier.

## Review (2026-11-29)
Verdict: PASS WITH WARNINGS. Gate: 1070 passed. Integration: 85 passed on Postgres 16. QA: 25 pass, 10 partial, 4 not-automated, 0 fail.
- Fixed: the server container received the owner URL through the env file (high). Now `migrate` reads its own env file with the owner URL and `server` reads the main env file with the app URL only. `ota-db-setup` reads the process environment only. An existing role that is a member of another role aborts the run. Setup sets `lock_timeout` and `statement_timeout`. Smaller structure fixes (one settings class, no private cross-module names).
- Rejected: revoke the admin membership after `CREATE SCHEMA`. The admin keeps ADMIN OPTION on the roles it creates, so a revoke adds no isolation. The guide says to treat the admin credential as high value.
- Accepted risks (in the guide): the app role can change `alembic_version`. Any role with CONNECT can hold the advisory lock. PostgreSQL 15 or newer is required.
- Follow-ups: restrict the app role on `alembic_version`; one base settings class for `settings.py` and `setup_settings.py`; move the SCRAM and connect helpers out of `setup.py`.
