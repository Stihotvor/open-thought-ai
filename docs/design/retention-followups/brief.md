# Brief: retention follow-ups (issue #95)

## Overview
Issue #95 lists three items left over from the retention job (#37): a Qdrant purge, FK error 23503, and a catch-up policy. The project has no Qdrant code, so the purge is out. The user chose "delete all in one run" and "test and document 23503".

## Analysis
- `db/retention.py` deletes in batches of 500 with `FOR UPDATE SKIP LOCKED` until a short batch. No batch limit. This already is the chosen catch-up policy.
- `turn.conversation_id` has `ON DELETE CASCADE` and is the only foreign key to `conversation`. The delete cannot raise 23503.
- A turn insert takes a key-share lock on its conversation. If the insert comes first, the job skips the row while the insert is uncommitted. If the delete comes first, the insert waits and then fails with 23503.
- No server code writes turns yet.

## Goals vs. Non-Goals
Goals: pin both behaviours with Postgres tests and write them in the docs.
Non-goals: Qdrant purge, retry or skip code, a batch limit, the turn writer, hub and reconnect code.

## Alternatives Weighed
1. Tests and docs only. Mechanism: three integration tests and two doc edits. Trade-off: no log hint if a future foreign key without cascade appears. Fails when: a later schema adds such a key; the run then stops with `failed (IntegrityError)`.
2. Add a SQLSTATE hint to the failure log. Mechanism: pass a `hint` function to `delete_batches`, as the audit phase does. Trade-off: code for a case that cannot happen today. Fails when: never worse than today, but stays untested without a fake schema.
3. Cap a run at 200 batches. Mechanism: pass `max_batches`. Trade-off: a large backlog needs several days. Fails when: expired data must go at once.

## Key Decisions
- Alternative 1 (user choice).
