# Requirements: retention follow-ups (issue #95)

Size: S. No production code changes. The user chose the two open policies on 2026-12-22.

## Business Goals
- The owner can read what the retention job does after downtime, and what happens when a turn insert races a delete.
- Both behaviours stay fixed: a test fails if a later change breaks them.

## Technical Constraints
1. Do not change production code. In particular, do not change hub or reconnect code (#39 runs in parallel).
2. Policy (user): after downtime, the conversation phase has no batch limit, so one run deletes the whole backlog in transactions of at most 500 rows. A run that ends `busy` or `failed`, or skips a locked row, leaves the rest for the next run.
3. Policy (user): error 23503 gets a test and a doc note. No handling code.
4. Qdrant purge is out of scope: `origin/main` (e7e9cfa) has no Qdrant code, so the project writes no vectors.
5. Tests use Postgres 16 through the existing `OTA_TEST_DATABASE_URL` fixtures. No new dependency.

## Edge Cases
- A backlog of more than 200 batches (the audit phase limit) is deleted in one run.
- A turn insert starts while the delete transaction holds the conversation row: the insert fails with SQLSTATE 23503 after the delete commits.
- A turn insert holds the conversation row before the job runs: the job skips that conversation while the insert is uncommitted. A later batch or run deletes it with its turns, because age ignores turns.

## Failure Modes
- The delete itself cannot raise 23503: the only foreign key to `conversation` is `turn`, with `ON DELETE CASCADE`.
- A test that waits for a blocked insert proves the wait with `pg_blocking_pids` and uses a deadline, so a regression fails and does not hang.

## Success Metrics
- 2100 expired conversations with batch size 10 (210 batches): one run deletes 2100, 0 remain.
- Insert after delete: exactly one `ForeignKeyViolation` (23503), 0 orphan turns.
- Insert before delete (a real uncommitted turn insert, plus one unlocked expired row): the run returns `ok` with 1 deleted; the second run deletes the other one, 0 turns remain.
- `server/scripts/gate.sh` passes and the Postgres tests pass.
