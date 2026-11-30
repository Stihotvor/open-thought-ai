# Path 1: in-server loop (single-process monolith)
A background asyncio task in the server lifespan sleeps until a daily time (default 03:30 server-local). Each run calls sync SQLAlchemy through `asyncio.to_thread`. Modules: `retention/job.py` (`run_once`), `retention/sql.py`, `retention/scheduler.py`, and about 10 lines in the `main.py` lifespan (only when `OTA_DATABASE_URL` is set).
- Lock: one `pg_try_advisory_lock(LOCK_APP_KEY, hashtext('ota_<id>:retention'))` try, so it never blocks migrate.
- Batch: `DELETE FROM conversation WHERE id IN (SELECT id ... WHERE coalesce(ended_at, started_at) < now() - make_interval(days => :d) ORDER BY ... LIMIT 500 FOR UPDATE SKIP LOCKED)`, one transaction per batch, stop when the rowcount is below 500.
- Qdrant: out of scope. A later `memory_retention.py` step joins `run_once`.
- Effort: S. Risks: the job dies with the server and a restart loop can skip days. `to_thread` cannot cancel a running batch (shutdown waits up to 10 s). The 500-row cascade under `statement_timeout` is unmeasured.
