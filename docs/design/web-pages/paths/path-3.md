# Path 3: hexagonal read ports plus a versioned JSON admin API

Lens: read-only ports with adapters. Two adapters on the ports: a JSON API under `/admin/api/v1` and thin Jinja pages under `/admin`.

## Page rendering choice
Jinja views over the ports. No JS client in #35.
- C4: the CSP `default-src 'none'` has no `script-src`. A JS client needs `script-src 'self'` and a static route.
- C2: a JS client adds vendored code and a second escape layer (`textContent`) that the C3 lint cannot check.

## Layout (`server/src/ota_server/web/`)
- `ports.py`: Protocols and frozen DTOs. No secret field in any DTO.
- `adapters/status.py`, `settings.py`, `mcp.py`, `history.py`, `queries.py`.
- `guard.py`, `headers.py`, `api.py` (JSON router), `pages.py` (HTML router), `deps.py` (`get_ports(request) -> Ports`, overridden in tests).
- `templates/` (7 files), `static/admin.css`.
- `web/__init__.py: mount(app, settings)`, called from `create_app` only if `OTA_WEB_ENABLED` (C5, M9).

## Ports (sync, read-only, plain `def` routes in the threadpool)
- `StatusReader.status() -> StatusView(server_ok, db: Literal["ok","not_configured","unavailable"], mcp_live, mcp_configured, pipeline)`
- `SettingsReader.settings() -> list[SettingView(key, value, source: Literal["env","db"], used)]`
- `McpReader.servers() -> list[McpServerView(name, transport, connected, tool_count, header_names, secret_env_names)]`
- `McpReader.tools() -> list[ToolView(server, name, description)]`
- `HistoryReader.conversations(cursor, limit=50) -> Page[ConversationRow]`
- `HistoryReader.turns(conversation_id, cursor, limit=50) -> Page[TurnView(id, role, text, truncated)]`
- Errors: `DbNotConfigured`, `DbUnavailable`.
- Note: the sketch typed `conversation_id` as int. The column is `uuid`.

## Adapters
- `RegistryMcpReader`: reads `app.state.mcp_sources` and `load_servers`. Configured but not live gives `connected=False` (E7). No connection (F4). Header names and env names only.
- `EnvSettingsReader` (drops `database_url`), `PgSettingsReader` (only `retention_days` used), a composite reader.
- `PgHistoryReader`: one connection per call through `db/engine.make_engine` (NullPool, 5 s connect timeout), closed in `finally`. Keyset, no OFFSET, `left(text, 501)`.
- `AppStatusReader`: `SELECT 1` plus registry counts.

## Routes (GET only, all behind `admin_guard`)
- API: `/admin/api/v1/status`, `/settings`, `/mcp/servers`, `/mcp/tools`, `/history?cursor=`, `/history/{id}/turns?cursor=`. Error shape `{"error": "db_unavailable"}` with 503.
- Pages: `/admin`, `/admin/settings`, `/admin/mcp`, `/admin/tools`, `/admin/history`, `/admin/history/{id}`.
- One `make_routers(guard)` helper builds both routers with `dependencies=[Depends(admin_guard)]`.

## Tests
- Port fakes through `app.dependency_overrides[get_ports]`. Page and API tests run without a DB.
- Route-list guard test, forwarded header, `client=None` (M6, E11, F5). M9, M7, secrets (M4) on pages and API.
- XSS (M5), template lint: no `|safe`, no `Markup(`, no `<script`, no `style=`.
- Postgres integration (`OTA_TEST_DATABASE_URL`, throw-away container): 10,000 conversations, 200,000 turns, keyset, E3, E10, M1, M2, M3, DB down gives 503 while `/healthz` stays ok.

## Effort, risk, #36
- Effort: M. 4 ports, 5 adapters, 2 routers, 7 templates.
- Risks: (1) the JSON API has no consumer in #35 (YAGNI) and doubles routes and tests. (2) A new route can miss the guard; the route-list test is the only protection. (3) `McpSource` has no public config accessor; the adapter matches by `ToolSpec.source`.
- #36: replace the body of `admin_guard`. Add write ports and POST routes with CSRF, re-auth and audit. Add a login route outside the guard. HTMX or a JS client needs `script-src 'self'`.
