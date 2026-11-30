# Path 2: one-shot CLI `ota-retention` (batch pipeline)
Library function `run_retention(settings, dry_run, batch)` in `db/retention.py` plus a thin CLI `db/retention_cli.py`, like `ota-migrate`. A scheduler starts it daily: host cron or an optional compose sidecar (`ota-retention; sleep 86400`).
- Lock: a non-blocking try-lock with a separate key so it never blocks migrate or the server. Busy lock: log and exit 0.
- Batch SQL: same as path 1 (`FOR UPDATE SKIP LOCKED`, 500 rows, one transaction per batch). `--dry-run` runs `SELECT count(*)` in a separate branch.
- Exit codes: 0 ok, skipped or lock busy. 1 failure. Logs hold counts only.
- Qdrant: out of scope. The CLI logs that the memory purge is not implemented.
- Effort: S to M. Risks: the sidecar loop drifts (cron fixes it but sits outside compose). Same unmeasured cascade time. A pooler breaks the session lock.
