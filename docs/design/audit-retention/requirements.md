# Requirements: retention rule for admin_audit (issue #97)

Source: issue #97, `docs/design/admin-login/decision.md` (Consequences), `server/src/ota_server/db/migrations/versions/0003_admin_audit.py`, `server/src/ota_server/db/retention.py`, `server/src/ota_server/retention_loop.py`, `docs/data-model.md`. Size: M.

Each question that grill-me would ask was answered from the code and the issue with the safest default. Each such answer has the tag `Self-answered`.

## Business Goals
- Old rows leave `admin_audit` on a schedule. Today the table grows without limit, and a flood of `login_failed` rows is not rate-limited.
- The audit trail stays protected from direct edits. The app role keeps INSERT and SELECT only. It gets no UPDATE, DELETE or TRUNCATE on `admin_audit`.
- Why now: the admin login (#36) shipped the table. The retention job (#37) cannot touch it, because it runs as the app role.
- Self-answered: the age comes from a new column `settings.audit_retention_days`, range 30..3650, default 365 (the issue suggests 365). A migration adds it.

## Technical Constraints
1. One instance, one schema `ota_<device_id>`. The server holds only the app role URL (`OTA_DATABASE_URL`). It never holds the owner URL (`DbSettings` has no owner field). Only `ota-db-setup` and the migration tooling see owner credentials.
2. Migration 0003 revokes UPDATE, DELETE and TRUNCATE on `admin_audit` from the app role. No change may restore any of them. A new migration may add objects owned by the owner role.
3. Names and connections come from `ota_server.db` (`names`, `settings`, `engine`). No schema name in SQL text: the connection has `search_path`.
4. The app role has `statement_timeout=10s`. Batches must be small and each batch is one transaction that starts with a transaction-level advisory lock, like `db/retention.py`.
5. No new dependency and no new container, if possible. Python, psycopg, SQLAlchemy, Alembic, asyncio.
6. `gate.sh` stays green without Docker. Integration tests skip without `OTA_TEST_DATABASE_URL` and run against a throw-away Postgres 16 container only.
7. Logs hold counts only. They hold no IP address, no `detail` value and no URL.
8. Docs to update: `docs/data-model.md` (the `admin_audit` bullet and the Retention section) and `docs/guides/web-ui.md`. A design record goes in `docs/design/audit-retention/`.
9. Safe lower bound: the function never deletes a row younger than 30 days, whatever the setting. The setting CHECK starts at 30, so the floor and the range agree. This covers the issue rule that `login_failed` and `lockout` rows live at least 15 minutes. A test proves it with setting 30 and rows of 29 days.

## Edge Cases
- Empty table: 0 deleted, status ok.
- Exactly 500, 501 and 1500 old rows: all deleted over several batches.
- A row exactly at the cutoff stays (strict `<`, same as conversations).
- `audit_retention_days` changed between runs: the next run uses the new value.
- The `settings` row is missing: the run skips with a warning and deletes nothing.
- Rows with `id` order different from `ts` order (clock change): the delete uses `ts`, not `id`.
- Two runs at the same time: no row deleted twice, no error (advisory lock, `SKIP LOCKED`).
- Concurrent INSERT by the web UI during a run: no blocking, no lost insert.
- The app role calls the delete path with a crafted argument: it must not delete rows younger than the configured age. The age comes from the `settings` row, not from the caller.
- Self-answered: the existing conversation retention keeps running as before. The audit rule does not change `run_retention` results.

## Failure Modes
- A batch fails or hits `statement_timeout`: the run stops, rolls back the open batch, keeps earlier committed batches, and logs the class name only. The next run continues.
- Postgres is down: the run logs and retries on the next run. It never crashes the server.
- A second `ota-db-setup` run re-grants DML on all tables: setup must re-revoke UPDATE, DELETE and TRUNCATE on `admin_audit` (3 of 3 refused after setup, migrate, setup).
- Migration run without the app role (dev, CI): nothing is granted or revoked, no error.
- The new function or its grant is missing (old schema, migration not applied): the audit step logs a failure by class name and the conversation retention result stays correct.
- An attacker with the app credentials: can call the delete path and can lower `audit_retention_days` to 30. The path deletes only rows older than 30 days (the hard floor). The 30 day trail stays. It cannot UPDATE or TRUNCATE, and cannot delete younger rows. This residual risk is named in the design record.

## Success Metrics
- After a run on Postgres 16: 0 rows older than the cutoff, 100% of newer rows intact.
- Batches never exceed 500 rows each (1500 old rows: 3 full batches plus one empty batch).
- A second run right after the first deletes 0 rows.
- Integration test: the app role gets `permission denied` for a direct `DELETE`, `UPDATE` and `TRUNCATE` on `admin_audit` after the migration (3 of 3 refused).
- Integration test: a row younger than 30 days survives any setting (setting 30, rows of 29 days: 100% stay).
- Coverage of each new module is at least 90% (the project `fail_under`).
- `gate.sh` green without Docker. Integration tests green on Postgres 16.
