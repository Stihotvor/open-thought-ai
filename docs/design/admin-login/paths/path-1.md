# Path 1: in-memory sessions
Server-side sessions, lockout and CSRF seeds in process memory. Audit rows in Postgres (migration 0003), log fallback. Restart ends sessions and resets lockouts. Needs one worker. Effort M. Risks: restart resets brute-force budget, locking and sweeper bugs, incomplete audit when DB is down.
