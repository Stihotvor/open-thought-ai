# Requirements: web pages (issue #35)

Issue #35 (M5): pages for status, settings, MCP servers, tools and history.
The user was away. The solution-architect answered each grill-me question from the docs with the safest default (2026-11-30). Each answer is marked `Self-answer`. The user may change any of them.

Sources: `docs/architecture.md:67` (web row: FastAPI + Jinja + HTMX), `docs/security.md:25-31` (Web UI), `docs/data-model.md`, `docs/delivery-plan.md:78-84`, `server/src/ota_server/main.py`, `config.py`, `db/settings.py`, `db/engine.py`, `mcp/config.py`, `mcp/registry.py`, `mcp/source.py`, migration `0001_initial.py`.

## Business Goals
- G1. The owner sees the state of one instance in a browser on the LAN: is it up, which settings apply, which MCP servers and tools are live, and what was said.
- G2. Why now: M5 adds Postgres, migrations and retention. Without pages the owner must use `psql` to see any of it.
- G3. Self-answer: the pages are read-only in #35. Write routes need CSRF, re-auth and audit from #36. A write route without them is a security gap (`docs/security.md:28-31`).
- G4. Scope stays at five pages: status, settings, MCP servers, tools, history. No login page, no "forget everything", no tool approval in #35.

Decided: five read-only pages that show the instance state. Writes wait for #36.

## Technical Constraints
- C1. Stack: FastAPI in the existing app (`main.py`). Server-rendered HTML.
- C2. Self-answer: Jinja2 is the only new runtime dependency. `markupsafe`, `starlette` and `python-multipart` are already in `server/uv.lock`. No HTMX in #35: read-only pages need no partial updates. The architecture row names HTMX; #36 or a later issue can add it for forms.
- C3. Self-answer: Jinja autoescape is on for all templates. No `|safe` filter anywhere. A test fails the build if a template contains `|safe` or `Markup(`.
- C4. Self-answer: every web response sets `Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`. No inline script and no inline style.
- C5. Self-answer: the web pages are off by default. `OTA_WEB_ENABLED=false` mounts no web route. The device protocol and `/healthz` do not change.
- C6. Self-answer (interim protection until #36): every web route depends on one `admin_guard` FastAPI dependency. In #35 it allows only loopback clients (`127.0.0.1`, `::1`) and returns 404 to all others. #36 replaces this one function with the session check. Remote LAN access needs an SSH tunnel until #36. OPEN: the owner accepts that LAN access waits for #36 (safest default taken).
- C7. Database access: the app URL (`OTA_DATABASE_URL`, app role) only. Short-lived connection per request through the sync driver (psycopg 3) in a threadpool. No schema name in SQL (`search_path` comes from the role). Pool budget: at most 5 connections per instance (`docs/data-model.md:15-16`). The app role has `statement_timeout=10s`.
- C8. Self-answer (data source for MCP servers and tools): the live registry (`app.state.mcp_sources`) and the servers file are the source of truth. No code writes the `mcp_server` and `tool` tables yet. The pages read the live state, not the DB tables. The design paths may challenge this.
- C9. Self-answer (settings source): the env values in force (`Settings`, `DbSettings` without the URL) are the source of truth today. The `settings` DB row exists but only `retention_days` is used (by `db/retention.py`). The page shows both, each with its source label. The DB values that nothing uses yet are marked "not used yet".
- C10. Secrets never appear on a page: no database URL, no device token hash, no header value, no stdio `env` value. MCP header entries show the header name and the `MCP_SECRET_*` env name only.
- C11. Self-answer (layout): new package `ota_server/web/` with one router module per page, `templates/`, a `guard.py` with `admin_guard`, and a `queries.py` with read-only SQL for history. Final layout is a design-path choice.
- C12. Tests: unit tests with injected fakes and 90% coverage or more (project `fail_under = 90`). Postgres integration tests gated by `OTA_TEST_DATABASE_URL`, on a throw-away container only.

Decided: Jinja2 only, autoescape, strict CSP, off by default, loopback guard, live state for MCP, env plus DB row for settings, app role per request.

## Edge Cases
- E1. No `OTA_DATABASE_URL`: the settings and history pages show "Database not configured". Status shows "database: not configured". HTTP 200, no stack trace.
- E2. Database down or timeout: the page shows "Database unavailable" with HTTP 503. The log line holds the exception class name only (no URL).
- E3. No conversations: the history page shows "No conversations yet".
- E4. Many conversations: history lists 50 per page. Self-answer: keyset pagination on `(coalesce(ended_at, started_at), id)` descending for the list, and on `turn.id` for the turns of one conversation (`turn (conversation_id, id)` index). No `OFFSET`.
- E5. Long or private content: the list shows no turn text. The conversation view shows each turn truncated to 500 characters, with a "truncated" marker. Self-answer: no full-text view in #35 (privacy, smaller pages).
- E6. Hostile text in turn content, tool names, tool descriptions or server names (for example `<script>`): the page shows it as text. An XSS test proves it.
- E7. MCP server in the servers file that failed to connect: the MCP servers page shows it as "not connected" (configured but not live). A live server with zero admitted tools is dropped by the registry and also shows as "not connected".
- E8. Empty or missing servers file: "No MCP servers configured".
- E9. Stale tools: the `tool.seen_at` column is never written yet. Self-answer: the stale marker (not seen for 30 days, `docs/data-model.md:100`) is a follow-up for the issue that writes the `tool` table. The tools page shows no stale marker in #35.
- E10. Invalid page cursor in the URL (bad format, unknown id): treat it as the first page. HTTP 200.
- E11. Non-loopback client, also with `X-Forwarded-For: 127.0.0.1`: HTTP 404. The guard reads the socket peer, never a forwarded header.

Decided: clear empty and error states, keyset pages of 50, 500-character truncation, no stale marker yet, forwarded headers ignored.

## Failure Modes
- F1. A web page error never stops the voice path. The device WebSocket and `/healthz` keep working when the database is down or a template fails.
- F2. A page request never holds a database connection longer than the request. The connection closes in a `finally` block, also on error.
- F3. A template error returns HTTP 500 with a generic page. The log holds the class name only.
- F4. The web pages open no MCP connection and call no tool. They read the in-memory registry only.
- F5. The guard fails closed: an unknown client address (None) gets 404.
- F6. `OTA_WEB_ENABLED` with a bad value stops the server at startup (pydantic validation), like the other settings.

Decided: web failures stay inside the web routes. The voice path and `/healthz` survive.

## Success Metrics
- M1. Each page renders in under 300 ms (p95) on the test machine with 10,000 conversations and 200,000 turns in the integration database.
- M2. History queries use an index scan: an `EXPLAIN` test shows no `Seq Scan` on `turn` and no `Sort` node for the conversation list.
- M3. At most 1 database connection per page request. A test counts the connections opened per request.
- M4. 0 secret values in rendered HTML: a test sets known secret env values and asserts that none appears in any of the five pages.
- M5. 0 executed scripts: the XSS test stores `<script>alert(1)</script>` in a turn, a tool description and a server name, and asserts the HTML holds only the escaped form `&lt;script&gt;`.
- M6. 100% of web routes return 404 to a non-loopback client in tests (a route list test, so a new route cannot skip the guard).
- M7. 100% of web responses carry the four security headers from C4.
- M8. Line coverage of `ota_server/web/` is 90% or more.
- M9. With `OTA_WEB_ENABLED=false`, 0 web routes exist in the app route table.
