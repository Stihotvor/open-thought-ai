# Decision: retention follow-ups (issue #95)

## Overview
Issue #95 has three items. The Qdrant purge is out, because the project has no Qdrant code. The user chose the other two policies on 2026-12-22: no batch limit after downtime, and test plus document for error 23503. The change holds tests and docs only.

## Goals and Non-Goals
Goals: pin both policies with Postgres 16 tests and state them in the docs.
Non-goals: Qdrant purge, retry or skip code, a log hint, a batch limit, the turn writer, hub and reconnect code.

## Technical Plan
1. **Catch-up.** The conversation phase keeps no batch limit. One run deletes the whole backlog in batches of at most 500. A `busy` or `failed` run keeps its committed batches and leaves the rest. A locked row is skipped. So `ok` does not mean that no expired row is left. The audit phase keeps its limit of 200 batches.
2. **Test A, no batch limit.** Seed 2100 expired conversations. Run with `batch=10` (210 batches). Assert `deleted == 2100` and 0 rows left.
3. **Test B, delete first.** Run the job with a spy that pauses before the commit of the delete batch. Start a turn insert on a second connection in a thread. Prove that it waits, with `pg_blocking_pids`, under a deadline well below the 10 s statement timeout. Let the job commit. Assert that the insert raises `ForeignKeyViolation` (23503), the job returns `ok`, and no orphan turn exists.
4. **Test C, insert first.** Seed two expired conversations. Insert a turn into one of them on a non-autocommit connection and do not commit. Run the job with `batch=10`: it returns `ok` with 1 deleted. Commit the insert. Run again: 1 deleted, 0 turns left.
5. **Docs.** `docs/data-model.md`, "Retention and deletion": state the catch-up policy, correct the `SKIP LOCKED` line (the row goes in a later batch or run), and state that 23503 can occur only on the side that inserts a turn (READ COMMITTED). The future turn writer must handle it. `docs/guides/db-setup.md`, "Retention job": the first run starts 60 s after server start and has no batch limit, so take `pg_dump` before you start the server after a long backlog.

## Alternatives Considered
- **Add a SQLSTATE hint to the failure log.** Rejected: code for a case that cannot happen today. It gives up a clearer log line if a later schema adds a foreign key without cascade. In that case the oldest batch fails on every run, so retention stops until a person fixes it.
- **Cap a run at 200 batches.** Rejected: a large backlog would need several days.

## Detailed Implementation
| File | Change | Reason |
|---|---|---|
| `server/tests/integration/test_retention_race_pg.py` (new) | Tests A, B, C. Import `instance`, `seed` and the other helpers from `test_retention_pg.py`. | The existing module has 405 lines and `pylint` caps a module at 500. |
| `docs/data-model.md` | Retention rules as in step 5. | Single source of the job rules. |
| `docs/guides/db-setup.md` | Owner note as in step 5. | The owner must back up before the first run. |

No production code changes. The tests describe current behaviour, so they pass on the first run. To show that they can fail, break the rule once by hand (`max_batches=200` for test A, no `SKIP LOCKED` for test C) and then restore the file.
