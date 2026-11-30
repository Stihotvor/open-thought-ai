# Decision: retention job (issue #37)

## Context
See `requirements.md`. The schema, the roles and the two indexes exist (#32, #33). Nothing deletes data yet. The solution-architect and the dba agents reviewed two paths (2026-11-30). The user was asleep and put the solution-architect in charge of the choice (G1).

## Options
1. Loop inside the server lifespan (`asyncio` task). Feasible with change: run every 24 h from start, put the code in `db/`.
2. One-shot CLI `ota-retention` run by cron or a sidecar. Feasible, but alone it needs a scheduler that the repo lacks. A sidecar adds a container, and cron sits outside compose.

## Decision
Both reviewers found both paths feasible. The architect chose path 2 structure with path 1 scheduling: one library function, a thin CLI and a small lifespan loop that call the same function. The dba preferred path 1 and asked for a function that a CLI can reuse. The two views meet in the combined design. One delete path serves both callers.

Rules the build must follow:
1. `db/retention.py`: `run_retention(settings, *, dry_run=False, batch=500, connect=...) -> RetentionResult(status, deleted)`. Status is `ok`, `skipped`, `busy` or `failed`. `connect` is injected in tests.
2. One direct connection (`engine.connect`, NullPool) with the app URL. No server pool.
3. Lock: `pg_try_advisory_xact_lock(LOCK_APP_KEY, hashtext(<schema> || ':retention'))` as the first statement of each batch transaction (dba rule: safe behind a pooler, leaks nothing). A different key from `migrate`, so it never blocks `migrate`. No wait. A busy lock logs and returns `busy`. This differs from the architect's session-lock proposal: the dba review wins, and `lock.py` needs no new helper.
4. Read `retention_days` on each run: `SELECT retention_days FROM settings`. No row: warn, return `skipped`. Cutoff is computed once per run in SQL: `now() - make_interval(days => CAST(:d AS integer))`. Strict `<`.
5. Batch: `DELETE FROM conversation WHERE id IN (SELECT id FROM conversation WHERE coalesce(ended_at, started_at) < :cutoff ORDER BY coalesce(ended_at, started_at) LIMIT :batch FOR UPDATE SKIP LOCKED)`. The expression is exactly the index expression, with no tiebreak. One transaction per batch, commit after each. No schema name in SQL. Stop when the row count is below the batch size. A test checks with `EXPLAIN` (no ANALYZE) that the plan has no Sort node.
6. On `QueryCanceled` (statement timeout): halve the batch size down to a floor of 10 and retry. If the floor also fails, stop the run with `failed`. Keep committed batches. Log the class name only. Never raise `statement_timeout`.
7. `--dry-run` (CLI only) runs `SELECT count(*)` with a shared predicate constant. It adds no second delete path.
8. `db/retention_cli.py` and the `ota-retention [--dry-run]` entry point. Exit 0 for `ok`, `skipped`, `busy`. Exit 1 for `failed`.
9. Lifespan loop (`main.py`, only when `OTA_DATABASE_URL` is set): first run about 60 s after start, then every 24 h. Each run uses `asyncio.to_thread(run_retention, ...)`. It catches every `Exception`, logs the class name, and never stops the server. Shutdown cancels the loop task. No fixed time of day, so no timezone setting.
10. Logs: one line per run with status and deleted count. No URL, no text.
11. Tests: unit tests (injected connection, fake clock for the loop) at 90% coverage or more. Integration tests on Postgres 16 (gated by `OTA_TEST_DATABASE_URL`, throw-away container only): 0, 500, 501, 1500 old rows (3 batches); row at the cutoff stays; `ended_at` set and null; 0 orphan turns; second run deletes 0; two parallel runs; a row locked by another transaction is skipped; app role with `statement_timeout=10s` deletes 500 conversations with 200 turns each (time recorded in the QA results).
12. Docs: `docs/data-model.md` marks the Qdrant purge as deferred and states the job rules. Add a short owner note to the db guide (`--dry-run`, optional cron, first run after a long backlog: take `pg_dump -n` first).

## Self-answered grill-me questions
Each answer comes from the docs with the safest default. The user may change any of them.
- Qdrant purge: out of #37. The repo has no Qdrant code and no client. Adding `qdrant-client` for a feature that does not exist is a new dependency without a user. Follow-up: later the purge becomes a second step of `run_retention`. The user decides about the follow-up issue (no issue is opened here).
- Requirements self-answer 2 is reworded: the job deletes any conversation older than the cutoff by `coalesce(ended_at, started_at)`, also when `ended_at` is null (a crashed session). `SKIP LOCKED` skips a conversation while a turn insert holds its row lock.
- Batch size is a function parameter for tests only. No new setting and no new environment variable.
- The job does not check the database revision. A schema problem gives `failed`.
- Several uvicorn workers are safe (lock plus `SKIP LOCKED`).
- No new dependency, no new container, no run-history table.
- Server insert into a deleted conversation (FK error 23503): the server does not write conversations yet (checked in code). The error handling belongs to the history work. Follow-up note.

## Consequences
- New files `db/retention.py`, `db/retention_cli.py`. Changed `main.py` (lifespan), `pyproject.toml`, `docs/data-model.md`, the db guide.
- The server opens database connections at run time for the first time (one direct connection per run, inside the budget of 5).
- A stopped server deletes nothing. The next start catches up.
- A pooler is safe with the transaction lock. `migrate` still needs a direct connection.
- OPEN: turn count per conversation on the real instance, and whether the server uses a pooler. The test measures the cascade on synthetic data only.
- Follow-ups: Qdrant purge; handle FK 23503 when the server writes turns; catch-up run policy if a longer gap matters.

## Refinement answers (2026-11-30)
- `ota-retention` without `OTA_DATABASE_URL`: exit 1 with a short message that names the variable (safest default: a failed run is visible).
- The db guide is `docs/guides/db-setup.md` (rule 12). It is in the write scope of task T4.
