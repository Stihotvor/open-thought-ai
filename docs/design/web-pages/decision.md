# Decision: web pages (issue #35)

## Context
See `requirements.md`. No web package exists. Nothing reads `settings`, `mcp_server`, `tool`, `conversation` or `turn` except `db/retention.py`. MCP servers load from the servers file (pins in the file). Settings come from env. Admin login, CSRF, re-auth and audit are #36 and stay out of scope. Four design-path agents sketched four paths (2026-11-30). The user was away and put the solution-architect in charge of the choice (G1).

## Options
| Row | 1 In-process SSR | 2 DB read model | 3 Ports + JSON API | 4 Separate process |
|---|---|---|---|---|
| Fit to constraints | All C items. C8 and C9 as written. | Reverses C8 and E9. Needs migration 0002. | All C items. Adds an API that C/G items do not ask for. | All C items. Adds a container and an internal route. |
| Failure modes | F1-F6. MCP pages work without a DB. | F1 holds, but four of five pages fail when the DB is down. Pages can disagree with the live registry. | F1-F6. Same as path 1. | F1 strongest (separate process). Voice unreachable gives "unknown" MCP state. |
| Complexity | Lowest: about 10 modules and templates. | Sync module, transport map, stdio CHECK trap, migration. | 4 ports, 5 adapters, 2 routers, 7 templates. | 2 entry points, compose service, status client, internal route. |
| Effort | M | M (largest scope) | M | M |
| Main risk | M2 needs a composite index. Loopback guard behind Docker. | Stale or blank pages when sync or DB fails. | API with no consumer in #35 (YAGNI). | Loopback guard behind Docker. New unauthenticated internal route. |

## Decision
Verdict: path 1 (in-process server-rendered monolith), with three parts taken from the other paths. The solution-architect chose it. Reasons:
1. It meets every requirement with the least code (C1, C2, G4). Paths 3 and 4 add an API or a process that no requirement needs in #35.
2. The MCP and tools pages read the live registry, so they show what the voice path really uses and work without a database (C8, E7). Path 2 can show a state that the voice path does not use.
3. One `admin_guard` and one route-list test are the only seam #36 must change (C6).

Given up: the stale-tool marker (E9) and a persistent tool history (path 2), hard process isolation (path 4), and a reusable JSON read model (path 3).

Rules the build must follow:
1. Layout `server/src/ota_server/web/`: `__init__.py` (`mount_web(app, settings)`), `guard.py`, `headers.py`, `db.py`, `queries.py`, `views.py`, `routes.py`, `templates/`, `static/app.css`. `create_app` calls `mount_web`. The lifespan does not change.
2. From path 3: page models are frozen dataclasses with no secret field. Secrets are removed in `views.py`, not in templates. No JSON API in #35.
3. `OTA_WEB_ENABLED` (bool, default false) in `Settings`. False: zero web routes (M9).
4. Guard: `admin_guard` reads `request.client.host` only, never `X-Forwarded-For`. None or not allowed: 404. Allowed peers come from `OTA_WEB_ALLOWED_CLIENTS` (comma list of IPs, default `127.0.0.1,::1`). From path 4: with Docker port publishing, a request from the host arrives from the bridge gateway address. The owner adds that address to the list. The guide states this. Uvicorn runs with proxy headers off; a test asserts it.
5. One `APIRouter(dependencies=[Depends(admin_guard)])` for all web routes. A route-list test fails if a web route lacks the guard (M6).
6. Headers middleware on web paths, also on 404 and 500: the CSP from C4, `nosniff`, `no-referrer`, `no-store` (M7). Jinja2 is the only new dependency. Autoescape on. A test fails on `|safe`, `Markup(`, `<script` or `style=` in templates.
7. DB access: `web/db.py` `db_conn()` uses `db.engine.connect` (NullPool, app URL, 5 s connect timeout), closes in `finally`. A `BoundedSemaphore(3)` caps web connections (retention keeps 1, budget 5). A wait over 2 s gives 503. Sync `def` routes run in the threadpool. No schema name in SQL.
8. States: no URL gives 200 "Database not configured" (E1). DB error gives 503 "Database unavailable" on settings and history, and "database: unavailable" with 200 on status. Logs hold the class name only.
9. Status page: server up, pipeline name, database state (`SELECT 1`), configured and live MCP server counts, live tool count, package version.
10. Settings page: env values (from `Settings`, `DbSettings` without the URL) with the label "env", and the DB row with the label "db". Only `retention_days` is "used"; the other DB values are "not used yet". `system_prompt` shows its length only, not the text.
11. MCP servers page: `load_servers` plus `app.state.mcp_sources`. Configured but not live: "not connected". Header names and `MCP_SECRET_*` env names only. No stdio `env` values, no `args`.
12. Tools page: `source.specs()`: full name, description, confirm flag. No stale marker in #35.
13. History: list of 50 per page, keyset on `(coalesce(ended_at, started_at), id)` DESC, row 51 as the "has next" flag, no turn text in the list. Conversation view: turns by `id > :after ORDER BY id LIMIT 51`, `left(content, 501)`, cut to 500 characters with a "truncated" marker. Bad cursor: page 1. Unknown or malformed conversation id (`uuid`): 404.
14. M2 gap (from path 1): the list order needs index support. Migration 0002 adds `conversation (coalesce(ended_at, started_at), id)`. It replaces `ix_conversation_last_activity` (dba review rule 1). Retention keeps its no-Sort EXPLAIN test.
15. Tests: unit with fakes at 90% or more of `web/`; guard table (loopback, LAN, None, forged `X-Forwarded-For`); XSS in a turn, a tool description and a server name (M5); secrets absent on all five pages (M4); M7, M9. Postgres integration gated by `OTA_TEST_DATABASE_URL`, throw-away container only: 10,000 conversations and 200,000 turns, equal timestamps across pages, EXPLAIN (M2), connections per request (M3), p95 under 300 ms (M1), DB down with `/healthz` still ok (F1).

## dba review (2026-11-30)
The dba agent reviewed the data access. Each answer is a rule for the build.
1. Index: replace, do not keep both. Migration 0002 creates `ix_conversation_last_activity_id` on `(coalesce(ended_at, started_at), id)`, then drops `ix_conversation_last_activity`. Use `CREATE INDEX CONCURRENTLY IF NOT EXISTS` and `DROP INDEX CONCURRENTLY IF EXISTS` inside `op.get_context().autocommit_block()`. Downgrade recreates the old index, then drops the new one. Retention keeps its no-Sort EXPLAIN test. Update the Indexes line in `docs/data-model.md`. A failed concurrent build leaves an INVALID index: the guide says to check `pg_index.indisvalid` and drop it before a retry.
2. Row comparison: use `WHERE (coalesce(ended_at, started_at), id) < (CAST(:ts AS timestamptz), CAST(:id AS uuid)) ORDER BY coalesce(ended_at, started_at) DESC, id DESC LIMIT 51`. Page 1 uses a query with no WHERE. The cursor holds `ts` as full-microsecond ISO text and `id` as a uuid string. The EXPLAIN test must show Index Scan Backward, no Sort, and the row compare in Index Cond. Fallback only if the test fails: `expr < :ts OR (expr = :ts AND id < :id)`. No turn count per row in the list.
3. Turn view: list columns explicitly, never `SELECT *`. Do not select `tool_calls`. Use `left(content, 501)` unless the integration test shows that `substr(content, 1, 501)` is cheaper (compare with `EXPLAIN (ANALYZE, BUFFERS)` on large rows). Alias the cut marker `content_cut`, because `turn.truncated` has another meaning. Check that the conversation exists by primary key first, in the same transaction (404 if not).
4. Pooling: NullPool plus `BoundedSemaphore(3)`, `acquire(timeout=2)`, release in `finally`, timeout gives 503. Budget is 3 web + 1 retention = 4 per process, valid for one uvicorn worker. The guide states "one worker". `/healthz` stays `async def` with no semaphore. The Pool line in `docs/data-model.md` is reconciled in the docs task: the server pages use short-lived direct connections.
5. Grants: no change, no read-only role before #36. The protection is the READ ONLY transaction, parameterized SQL and no schema name in SQL.
6. Timeouts: after BEGIN run `SET LOCAL statement_timeout = '3s'` and `SET LOCAL lock_timeout = '1s'` (constants). The role limits stay as backstop. `QueryCanceled` and `LockNotAvailable` give 503. Log the class name only.
7. One explicit READ ONLY transaction per request: `SET TRANSACTION READ ONLY` first, then the `SET LOCAL` lines, then the queries. No autocommit. No role-level or connection-level read-only default. A test checks that an INSERT on a web connection fails.
- Accepted: an active conversation moves up the list when it ends, so paging can skip or repeat it. The guide notes it.
- OPEN: the index build time and the `left` versus `substr` result are measured in the 200k-turn integration test. The exact Postgres version is still OPEN.

## Review (2026-11-30)
Security, performance and structure passes ran on the branch. Verdict: PASS WITH WARNINGS. No critical or high finding.
Fixed in code: the headers middleware now covers web paths only; the status page uses the shared page dependencies and `queries.ping`; one `live_sources` helper; settings come from `app.state`.
Accepted and recorded:
- The guard trusts the TCP peer only. A reverse proxy or tunnel on the same host, or the Docker bridge gateway in the allowlist, makes remote clients look local. The guide says: never put the pages behind a same-host proxy before #36. This is the reason for the SSH tunnel advice.
- Uvicorn proxy headers are off in the Docker CMD. A direct `uvicorn` start must pass `--no-proxy-headers`. The guide says so.
- `/static` (only `app.css`) is public when the web is on. A mount cannot carry the guard. Do not put anything else in `static/`.
- Tool descriptions are not cut again on the page: the hub already caps them at 1,000 characters.
- Under a slow database, many page requests can hold threadpool threads for up to 7 s (2 s semaphore wait plus 5 s connect). The pages are off by default and admin-only. Follow-up: a fail-fast cap and a cached engine if traffic grows.
- The claim "`admin_guard` is the only seam" is about access control. #36 also changes the CSP in `headers.py` (form-action, script-src for HTMX) and adds write routes.

## Consequences
- New package `web/`, new dependency `jinja2`, new settings `OTA_WEB_ENABLED` and `OTA_WEB_ALLOWED_CLIENTS`, migration 0002 (one index), changes to `main.py` and `config.py`.
- The server opens DB connections per page request for the first time (at most 3 at once).
- LAN access to the pages waits for #36. Until then the owner uses an SSH tunnel.
- OPEN: the Docker bridge gateway behaviour (userland proxy on or off) is not tested on the real stack. A compose smoke test must prove 200 from the host and 404 from a LAN client.
- OPEN: the owner accepts that LAN access waits for #36 (safest default taken).
- Follow-ups: (1) sync the registry into `mcp_server` and `tool` and show the stale marker (path 2 notes: transport map `http` to `streamable_http`, stdio needs `url=''` because of the device CHECK, never write `enabled`); (2) HTMX and forms in #36 need `script-src 'self'` and a relaxed `form-action`; (3) the settings source moves from env to the DB row when #36 adds edits.

## Self-answered grill-me questions
Each answer comes from the docs with the safest default. The user may change any of them.
- Read-only pages in #35. Writes need CSRF and re-auth from #36.
- MCP and tools pages read the live registry and the servers file, not the DB tables (nothing writes them yet).
- Settings page shows env and the DB row, each with its source.
- History: 50 per page, keyset, 500-character truncation, no full-text view.
- Stale-tool marker: follow-up, because `tool.seen_at` is never written.
- Interim protection: off by default, peer allowlist with loopback default, 404 for others.
- No HTMX in #35. Jinja2 only.
