# Requirements: retention job (issue #37)

Source: `docs/data-model.md` (Retention and deletion, Isolation per instance), `docs/delivery-plan.md` (M5), `docs/design/alembic-migrations/decision.md`, `docs/design/role-schema-setup/decision.md`. Size: M.

The user was asleep for this run and put the solution-architect in charge. Each question that grill-me would ask was answered from the docs with the safest default. Each such answer has the tag `Self-answered`.

## Business Goals
- Old conversations leave the database on a schedule. The owner sets `settings.retention_days` (1..3650, default 90). Today nothing deletes data.
- The job deletes whole conversations where `coalesce(ended_at, started_at) < now() - retention_days`, in batches of 500. Turns go by `ON DELETE CASCADE`.
- Why now: the history page (#35) and the settings page show `retention_days`. The value must have an effect.

## Technical Constraints
1. One instance, one schema `ota_<device_id>`. The job runs as the app role (DML only). It needs no DDL and no new grant: the app role already has DELETE on `conversation`.
2. Names, settings and connections come from `ota_server.db` (`names`, `settings`, `engine`). No schema name in SQL text: the connection has `search_path`.
3. The app role has `statement_timeout=10s`. One batch of 500 rows must finish inside it.
4. One device per instance and one server process. The job still must be safe when two copies run (use the lock helpers in `db/lock.py` or an equivalent that does not block the server).
5. No new dependency and no new container, if possible. Prefer the stack that exists: Python, psycopg, SQLAlchemy, asyncio.
6. `gate.sh` stays green without Docker. Integration tests skip without `OTA_TEST_DATABASE_URL` and run against a throw-away Postgres 16 container only.
7. Logs hold counts only. They hold no conversation text and no URL.

## Open design questions (answered by the architects at G1)
- Where does the job run: a loop in the server lifespan, a one-shot CLI (`ota-retention`) run by a scheduler, or both?
- Qdrant: `data-model.md` says the same job deletes memory points older than `memory_retention_days`. The repo has no Qdrant code and no `qdrant-client`. Does #37 include this part?
- Does the job also delete the active conversation? What about a conversation with `ended_at IS NULL`?
- How is a failed batch handled, and how is the time of the daily run chosen?

## Self-answered
- Self-answered: the job reads `retention_days` from the `settings` row on each run, so a UI change takes effect on the next run with no restart.
- Self-answered: the job deletes any conversation older than the cutoff by `coalesce(ended_at, started_at)`, also when `ended_at` is null (a crashed session). A conversation whose row a turn insert holds locked is skipped in this run.
- Self-answered: a dry-run mode that prints the count and deletes nothing is useful for the owner and is cheap. Include it only if it adds no new code path in the delete logic.
- Self-answered: the job deletes only. It does not run `VACUUM`, and it does not touch other tables (`tool.seen_at` stale tools are shown in the UI, not deleted: "the admin deletes them").
- Self-answered: no new table for run history. The job logs one line per run with the deleted count.
- Self-answered: no secret, no `.env` change.

## Edge Cases
- Empty database: 0 deleted, exit OK.
- Exactly 500, 501 and 1500 old conversations: all deleted over several batches.
- A conversation exactly at the cutoff stays (strict `<`).
- `retention_days` changed between runs.
- `ended_at` set: use it. `ended_at` null: use `started_at`.
- A conversation that is old and gets a new turn during the run: the delete of that conversation must not leave an orphan or fail the run.
- The `settings` row is missing: the job skips with a warning and deletes nothing (safest default).

## Failure Modes
- A batch fails or hits `statement_timeout`: the run stops, rolls back the open batch, keeps earlier committed batches, and logs the class name only. The next run continues.
- Postgres is down: the job logs and retries on the next run. It never crashes the server.
- Two runs at the same time delete no row twice and raise no error.

## Success Metrics
- After a run on Postgres 16: 0 conversations older than the cutoff, all newer conversations and their turns intact, turns of deleted conversations gone (0 orphans).
- Batches never exceed 500 rows each (tested with 1500 rows: 3 batches).
- Second run right after the first: 0 deleted.
- Coverage of the new module is at least 90% (the project `fail_under`).
- `gate.sh` green without Docker. Integration tests green on Postgres 16.
