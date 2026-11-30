# Path 1: in-process server-rendered monolith, request-time reads

Lens: routes in a `web/` package inside the FastAPI app. Each request reads the live source and closes its DB connection before it returns.

## Files (`server/src/ota_server/`)
- `web/__init__.py`: `mount_web(app, settings)`. Adds the routers only when `OTA_WEB_ENABLED` is true (C5, M9).
- `web/guard.py`: `admin_guard(request)`. The one swappable function (C6).
- `web/headers.py`: middleware that sets the four C4 headers on web paths only.
- `web/db.py`: `db_conn(settings)` context manager. Calls `db.engine.connect(DbSettings())`, closes in `finally` (F2). Raises `DbNotConfigured` when the URL is None. Maps a driver error to `DbUnavailable` and logs the class name only. A `threading.BoundedSemaphore(3)` caps web connections. A wait over a short timeout gives 503.
- `web/queries.py`: read-only SQL: `list_conversations`, `get_conversation`, `list_turns`, `get_settings_row`.
- `web/views.py`: pure functions that build page models from `app.state.mcp_sources`, `load_servers(settings.mcp_servers_file)` and `Settings`. Models hold no secrets (C10).
- `web/routes.py`: sync `def` routes (threadpool): status, settings, mcp, tools, history, `history/{id}`.
- `web/templates/*.html`, `web/static/app.css`: `Jinja2Templates`, autoescape on, external CSS (CSP).
- `main.py`: `create_app` calls `mount_web`. The lifespan does not change.

## Guard and headers
- `admin_guard` reads `request.client.host`. Allows `127.0.0.1` and `::1` only. Other or None: `HTTPException(404)` (E11, F5). Never reads `X-Forwarded-For`.
- Uvicorn must run without proxy headers, or `client.host` is rewritten. Test it. Assumption: the run command was not read.
- `APIRouter(dependencies=[Depends(admin_guard)])`. A route-list test walks `app.routes` (M6).

## Data flow per page
1. Status: live source count, configured server count, pipeline name, `SELECT 1`. A DB error shows "unavailable" and stays 200.
2. Settings: env `Settings` and `DbSettings` without the URL, with source labels. One row: `SELECT language, voice, volume, retention_days, memory_retention_days, speech_cap_s, updated_at FROM settings`. `system_prompt` left out (private text risk, assumption). Only `retention_days` is "used".
3. MCP servers: `load_servers(path)` gives the configured list. Live set: `{s.name for s in app.state.mcp_sources}`. Configured but not live: "not connected" (E7). Header names and `MCP_SECRET_*` names only. No DB.
4. Tools: `source.specs()`: `full_name`, `description`, `confirm`. No DB.
5. History: one `db_conn`.

## SQL (no schema name; bad cursor gives page 1, E10)
- List: `SELECT c.id, c.started_at, c.ended_at, coalesce(c.ended_at, c.started_at) AS last_at FROM conversation c [WHERE (coalesce(c.ended_at, c.started_at), c.id) < (%(ts)s, %(id)s)] ORDER BY coalesce(c.ended_at, c.started_at) DESC, c.id DESC LIMIT 51`. Row 51 is the "has next" flag.
- Header: `SELECT id, started_at, ended_at FROM conversation WHERE id = %(id)s`. Missing row: 404.
- Turns: `SELECT id, role, left(content, 501) AS content, (tool_calls IS NOT NULL) AS has_tool_calls, truncated, provider_model, latency_ms, created_at FROM turn WHERE conversation_id = %(cid)s AND id > %(after)s ORDER BY id LIMIT 51`.
- Gap for M2: the index is on `coalesce(ended_at, started_at)` only. The `id` tiebreak can add an Incremental Sort node. Fix: migration for `(coalesce(ended_at, started_at) DESC, id DESC)`, or relax M2.

## Edge and failure cases
- E1: 200 "Database not configured". E2: 503 "Database unavailable", 5 s connect timeout, 10 s statement timeout.
- F1/F3: exception handler scoped to web routers gives a generic 500. Web code does not run in the lifespan. A bug in `mount_web` stops startup, so keep it tiny and tested.

## Tests
- Unit with fakes, 90% on `web/`: guard table (loopback, LAN, None, forwarded header), headers on 200/404/500, `|safe`/`Markup(` scan, M9, E1, E2, E3, E7, E8, E10.
- XSS in a turn, a tool description and a server name. Secrets test (M4). Route-list guard test.
- Postgres integration (`OTA_TEST_DATABASE_URL`, throw-away container): 10,000 conversations, 200,000 turns, equal timestamps, EXPLAIN (M2), connection count (M3), p95 (M1).

## Effort, risk, #36
- Effort: M.
- Main risk: M2 fails without a composite index. Smaller: proxy flag on uvicorn, semaphore wait looks like an outage.
- #36: replace the body of `admin_guard`. Add write routers behind the same guard, CSRF, audit. Relax `form-action`. HTMX needs `script-src 'self'`. The settings source moves from env to the DB row.
