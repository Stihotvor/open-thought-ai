# AFK log: logging setup (issue #85)

Start: 2026-12-22 14:14 CET. Phase: plan, auto-review. Branch: `feat/85-logging-setup`. No PR yet.
Remaining: agent G1, build (T1 to T4), verify, agent G2, merge, report.

| Time | Type | Event |
|---|---|---|
| 14:14 | start | `/sdlc-to-afk` typed by the owner |
| 14:00 | decision | Owner: `OTA_LOG_FORMAT` text or json. The level applies to our loggers only |
| 14:10 | decision | Lifespan failures are logged by us and re-raised with the type name only (checked in starlette `routing.py`) |
| 14:30 | gate | G1 by agent review passed (2 rounds). Goal narrowed: library message first line is not cleaned. `mcp` logs at WARNING |
