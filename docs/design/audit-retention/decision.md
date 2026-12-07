# Decision: retention rule for admin_audit (issue #97)

Size M. Chosen option: (b) a SECURITY DEFINER function owned by the owner role. Source: `brief.md`, `requirements.md`.

## Overview
`admin_audit` grows without limit. The app role may only INSERT and SELECT, so the retention job cannot delete old rows. Migration 0004 adds a function `purge_admin_audit(batch, dry_run)`. The owner role owns it, so it may DELETE. The app role may only EXECUTE it. The existing daily retention loop and the `ota-retention` CLI call it after the conversation phase. The server needs no new secret and no new scheduler.

## Goals and Non-Goals
Goals:
- Delete rows older than `settings.audit_retention_days` (default 365) in batches of at most 500, under an advisory lock.
- The app role keeps no UPDATE, DELETE or TRUNCATE on `admin_audit`, also after a second run of `ota-db-setup`.
- One rule for the age floor: the function never deletes a row younger than 30 days. The CHECK range of the setting starts at 30, so the floor and the range agree. This also meets the issue rule that `login_failed` and `lockout` rows live at least 15 minutes.
- `ota-retention --dry-run` counts audit rows with the same rule.

Non-Goals:
- A UI control for the setting (the owner sets it in SQL).
- Export or archive of deleted rows, partitions, Qdrant purge.
- A rate limit for `login_failed` rows (named as a follow-up).
- Change of the events or of the throttle.

## Technical Plan
1. **Migration 0004** (raw SQL, no schema name, like 0003):
   - `ALTER TABLE settings ADD COLUMN audit_retention_days integer NOT NULL DEFAULT 365`, with a CHECK `BETWEEN 30 AND 3650` named `ck_settings_audit_retention_days`.
   - The function is created from one `DO` block that runs `EXECUTE format(...)` with `%I` on `current_schema()`. A plain `CREATE FUNCTION` cannot take a runtime schema in `SET search_path`. The function is `purge_admin_audit(p_batch integer, p_dry_run boolean DEFAULT false) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path = <schema>, pg_temp`. All table names inside are schema-qualified. Local names start with `v_`.
   - The function reads `audit_retention_days` from `settings`, computes the cutoff `now() - make_interval(days => greatest(days, 30))`, and returns NULL when the settings row is missing. The age is never an argument.
   - Real run: clamp `p_batch` to 1..500 (a value below 1 becomes 1), delete `WHERE id IN (SELECT id FROM admin_audit WHERE ts < cutoff ORDER BY ts LIMIT p_batch FOR UPDATE SKIP LOCKED)`, return the deleted count from `GET DIAGNOSTICS`. It runs one batch only.
   - Dry run: return `count(*)` of the first 100000 rows older than the cutoff (a `LIMIT` in a subselect, so the count cannot hit the 10 s timeout). It deletes nothing.
   - `REVOKE ALL ON FUNCTION ... FROM PUBLIC` on the full signature, then `GRANT EXECUTE ... TO <schema>_app` guarded by the `pg_roles` check like 0003 (nothing is granted when the role does not exist). The migration runs as the owner role, so the owner owns the function. Revision is `0004`, `down_revision` is `0003`.
   - Downgrade: drop the function, then drop the column.
2. **`ota-db-setup` fix** (`db/setup.py`): a new private helper, called at the end of `_grant_privileges` in the same transaction, revokes UPDATE, DELETE and TRUNCATE on `admin_audit` from the app role when `to_regclass` finds the table. It then asserts `has_table_privilege(app, 'admin_audit', 'DELETE') = false` and raises `SetupError` otherwise (a non-owner REVOKE only warns). On the first setup run the table does not exist yet, so the helper does nothing. Reason: today a second setup run re-grants them (`_grant_privileges` grants DML on all tables). A test runs setup, migrate, setup and checks that 3 of 3 direct statements are refused.
3. **Python batch loop** (`db/retention.py`): `_delete_batches` and `_one_batch` take the SQL, the parameters, a reader for the count, the lock suffix, a phase label and an optional `max_batches`, so the same loop serves `DELETE` (rowcount) and `SELECT purge_admin_audit(:batch, false)` (scalar). The existing names `DELETE_SQL`, `LOCK_SUFFIX` and the lock key `<schema>:retention` stay, because tests use them. The end rule `rows < batch` stays: a short batch from `SKIP LOCKED` ends the run and the next run continues. The timeout halving with `BATCH_FLOOR` stays. The default batch stays 500. `batch` is clamped to 1..500 in Python too.
4. **Audit phase** (new `db/audit_retention.py`): `run_audit_retention(settings, *, dry_run=False, batch=DEFAULT_BATCH, connect=_connect)` returns the existing `retention.RetentionResult`. It uses its own lock suffix `:audit-retention` and a cap of 200 batches per run (100000 rows). At the cap the status is `ok` with the count so far, and the log says `capped`. The run reads `audit_retention_days` first: no settings row gives `skipped`. A dry run is one `SELECT purge_admin_audit(:batch, true)`, with no loop and no lock. The log lines carry `phase=audit` and counts only. An error with SQLSTATE 42883 (function missing, also after a downgrade) or 42501 (no EXECUTE), read with `getattr(exc.orig, 'sqlstate', None)` from a `ProgrammingError`, logs a distinct class-name-only message. The next daily run retries.
5. **Wiring**: `retention_loop.py` calls the conversation phase and then the audit phase inside separate `try` blocks, so one failure never stops the other. `retention_cli.py` prints one line for each phase. The audit phase runs even when the conversation phase failed. Exit 1 if any phase failed. `--dry-run` passes through to both phases. Existing output of the conversation line stays the same.
6. **Docs**: `docs/data-model.md` (the `admin_audit` bullet, the `settings` bullet, the Retention section) and `docs/guides/web-ui.md`.
7. **Tests**: unit tests with fake connections for the phase, the loop and the CLI. Integration tests on Postgres 16 (skip without `OTA_TEST_DATABASE_URL`): deletion of old rows, strict cutoff, 501 and 1500 rows, the floor (setting 30 with 29-day-old rows), `proconfig` holds the pinned `search_path`, `has_function_privilege` is false for PUBLIC and true for the app role, 3 of 3 refused statements, the dry run, downgrade then upgrade.

## Alternatives Considered
- **(a) Owner-role CLI `ota-retention --audit`.** Needs an owner URL in the host environment and a scheduler outside the server. Rejected: a new long-lived secret, and nobody may schedule it. Choose this when the operator already runs an owner-side cron and wants no function in the schema.
- **(c) Monthly partitions dropped by the owner role.** Instant drops, but it needs a table rewrite, a primary key with `ts`, and still an owner run. Rejected for cost.
- **(b2) Variant of the chosen option with the age held where the app role cannot write** (an owner-only table or a constant in the function). It removes the risk below. It gives up the issue request for a setting. The human may choose it at G1.

## Detailed Implementation
- `server/src/ota_server/db/migrations/versions/0004_audit_retention.py` (new): the column, the CHECK, the function, the grants, the downgrade.
- `server/src/ota_server/db/setup.py`: re-revoke on `admin_audit` after the grants.
- `server/src/ota_server/db/retention.py`: parametrize the batch loop. Keep the public `run_retention` unchanged.
- `server/src/ota_server/db/audit_retention.py` (new): the audit phase.
- `server/src/ota_server/retention_loop.py`: call both phases in separate `try` blocks. The existing `server/tests/test_retention_loop.py` and `test_retention_cli.py` patch `run_audit_retention` too.
- `server/src/ota_server/db/retention_cli.py`: run and print both phases.
- `server/tests/` (new and changed, including `test_db_setup.py`, `test_retention.py`, `test_retention_loop.py`, `test_retention_cli.py`, and every test that asserts the head revision `0003` or the settings column set): unit tests for the three Python modules, the setup fix, the migration constants. `server/tests/integration/`: the Postgres tests.
- `docs/data-model.md`, `docs/guides/web-ui.md`: the new setting, the function, the rule and the residual risk.
- `docs/design/audit-retention/`: this record, `qa/cases.md`, `qa/results.md`.

## Risks
- The app role can UPDATE `settings`. A thief can set `audit_retention_days` to 30 and call the function. Rows older than 30 days then go. Rows younger than 30 days stay, whatever the setting. This keeps the trail of the last 30 days. The risk is accepted and stated in the docs. Option (b2) removes it.
- The app role can call the function in a loop. The 200 batch cap lives in Python only. The function still deletes only rows older than the floor, so the loop adds no new power.
- A flood of `login_failed` rows between runs is not capped. A follow-up task should rate-limit `login_failed` like `csrf_rejected`. The 200 batch cap bounds the work of one run. Autovacuum handles the dead rows.
- `SECURITY DEFINER` hijack: closed by the pinned `search_path` with `pg_temp` last, schema-qualified writes inside the function, and `REVOKE ... FROM PUBLIC`.
