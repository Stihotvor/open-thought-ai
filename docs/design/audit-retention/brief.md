# Retention rule for admin_audit

* **Author:** Claude (Elephant), for issue #97
* **Date:** 2026-12-07

## Overview
The web UI writes one row to `admin_audit` for each login, failure, lockout, logout, re-auth and CSRF rejection. Nothing deletes old rows. The app role has INSERT and SELECT only, on purpose, so a bug or a stolen app credential cannot edit or erase the trail. The retention job runs as the app role, so it cannot delete these rows.

This brief adds a retention rule that deletes old rows and keeps the app role without UPDATE, DELETE and TRUNCATE on the table.

## Analysis
- The server holds only the app role URL. `DbSettings` has no owner URL. The owner URL exists only for `ota-db-setup` and migrations. A solution that needs the owner URL at run time needs a new secret in the server environment or a second scheduled process.
- The retention loop in the server lifespan already runs daily as the app role. A solution that this loop can call needs no new secret and no new scheduler.
- A SECURITY DEFINER function runs with the rights of its owner. The migration runs as the owner role, so the owner role owns the function. The app role gets EXECUTE only. The function reads the age from the `settings` row. A caller cannot pass an age. The function deletes only rows older than the age, in bounded batches. A thief with app credentials can call it, but it only removes rows that are already expired. This leaves the trail intact for the retention window.
- Residual risk of the function route: the thief can force early expiry only by changing `settings.audit_retention_days`. The app role can UPDATE `settings` today (the admin UI edits it). The design record states this risk. The function has a hard floor of 30 days, and the setting CHECK starts at 30, so one rule holds. The floor also covers the 15 minute lock window of the issue. A stronger fix (the age in an owner-only place) is the variant (b2) for G1.
- The `admin_audit` table has an index on `ts`. A batch delete by `ts` order is cheap and fits the 10 s `statement_timeout` at 500 rows.

## Goals vs. Non-Goals
* **In-Scope Goals:**
  - Delete `admin_audit` rows older than `settings.audit_retention_days` (default 365) on the same daily schedule as conversations.
  - Keep UPDATE, DELETE and TRUNCATE revoked from the app role. Prove it with an integration test.
  - Small batches under an advisory lock, like the existing job.
  - A new setting column by migration 0004. Updated docs and a design record.
  - A dry-run count for audit rows in `ota-retention --dry-run`.
* **Out-of-Scope Non-Goals:**
  - A UI control for `audit_retention_days`. The owner sets it in SQL for now.
  - Archiving or export of deleted rows.
  - Partitioning `admin_audit`.
  - Qdrant purge (still deferred in #37).
  - Changes to the throttle or to what events are written.

## Alternatives Weighed
1. **(a) Owner-role CLI `ota-retention --audit` under an owner URL.** Mechanism: a second command connects with the owner role and runs DELETE. Trade-off: the app role is untouched and the logic is plain SQL. Fails when: the owner URL is not in the server environment (it is not today). The operator then needs cron and an owner secret on the host. If nobody schedules it, the table grows again. Also it gives a long-lived owner credential to a routine job. Rejected.
2. **(b) SECURITY DEFINER function `purge_admin_audit(batch)` owned by the owner role, EXECUTE granted to the app role.** Mechanism: migration 0004 creates the function and the setting column. The existing retention loop and CLI call the function in batches. Trade-off: no new secret, no new scheduler, and the app role still has no DELETE on the table. It gives the app role a narrow way to remove expired rows. Fails when: the function is written without a pinned `search_path` (a hijack risk), when `EXECUTE` stays open to PUBLIC, or when the setting can be lowered to nothing by the app role. The design closes all three: pinned `search_path`, REVOKE FROM PUBLIC, a floor inside the function. Chosen.
3. **(c) Time partitions of `admin_audit`, dropped by the owner role.** Mechanism: partition by month. An owner job drops old partitions. Trade-off: drops are instant and leave no dead rows. Fails when: the table already holds data (a rewrite is needed), the primary key must include `ts`, and a drop still needs an owner-role run. This has the same missing-secret problem as (a) and costs more. Rejected.

## Key Decisions & Staging for Next Steps
- Choose (b).
- Setting: `settings.audit_retention_days integer NOT NULL DEFAULT 365 CHECK (BETWEEN 30 AND 3650)`.
- Floor inside the function: rows younger than 30 days never go, whatever the setting. This covers the 15 minute safe bound of the issue with margin.
- The function reads the age and returns the number of deleted rows. It takes a batch size, clamped to 1..500, and a dry-run flag.
- The Python side reuses the batch loop and lock of `db/retention.py`. The audit phase uses its own lock key suffix. A failure in one phase does not stop the other.
- `ota-retention` runs both phases. `--dry-run` counts both, with the same function. A new fix: `ota-db-setup` re-grants DELETE on every table, so setup re-revokes on `admin_audit`.
- Stages: (1) migration 0004 and its test, (2) setup re-revoke, (3) Python phase and loop wiring, (4) CLI output and dry-run, (5) docs.
