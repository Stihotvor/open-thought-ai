# Path 2: database as the single read model

Lens: at startup the server syncs the live MCP registry into the `mcp_server` and `tool` tables. All five pages read Postgres only. This challenges C8 and delivers E9 (stale tools).

## Facts
- `McpRegistry.start` runs once. No change event exists. "Each registry change" means startup only. A reconnect cannot change the tool set (`McpSource._verify` denies it).
- Live data: `McpServerConfig` (name, transport, url, headers) and `McpSource.specs()` (source, name, description, schema, confirm).
- The `tool` table has no description column. The `mcp_server` table has no "connected" column.

## Components
- `web/sync.py`: `sync_registry(conninfo, configs, sources)`, run in a threadpool from the lifespan after `start_mcp_sources`, as a background task. It catches every `Exception`, logs the class name, and never raises (F1).
- Schema hash: sha256 of canonical JSON (sorted keys) of `ToolSpec.schema`.
- `web/queries.py`: read-only SQL for servers, tools and history.
- Migration 0002 (assumption): `mcp_server.last_seen_at`, `mcp_server.connected`, `tool.description`. Without it E7 and descriptions are lost.

## Sync write path (one transaction, app role, `SET LOCAL statement_timeout = '5s'`)
1. Each config: `INSERT INTO mcp_server (name, transport, url, secret_headers) ... ON CONFLICT (name) DO UPDATE SET transport, url, secret_headers, connected, last_seen_at = now() RETURNING id`. Never writes `enabled`.
2. Each live spec: `INSERT INTO tool (mcp_server_id, name, schema_hash, description, confirm) ... ON CONFLICT (mcp_server_id, name) DO UPDATE SET schema_hash, description, seen_at = now()`. Never writes `enabled`, `confirm` or `approved_at` on update. New rows get `enabled=false`.
3. Hash change sets `approved_at = NULL` (pin reset for #36, not read at run time).
4. Never deletes rows. A missing tool keeps its old `seen_at` (E9). The `device` row is never touched.
5. `secret_headers` stores `{header: ENV_NAME}` only (C10).

## Transport mapping
- `http` to `streamable_http`, `sse` to `sse`, `stdio` to `stdio`. One dict. A test asserts it covers every item of `TRANSPORTS`.
- Trap: `CHECK ((transport='device') = (url IS NULL))` rejects a stdio row with NULL url. Store `url=''` for stdio.

## Pages
- Status: `SELECT 1`, connected server count, tool count, `max(last_seen_at)`.
- Settings and history: as in the other paths.
- MCP servers: `mcp_server ORDER BY name`. `connected=false` gives "not connected". A server removed from the file stays in the table ("not in file").
- Tools: `tool JOIN mcp_server`. Stale: `seen_at < now() - interval '30 days'`.
- Cost: E1 and E2 now hit four of five pages. Under C8 the MCP pages work without a DB.

## Tests
- Unit: sync SQL params, transport map coverage, stable hash, swallowed sync error (F1), no secret value in params.
- Integration: double upsert gives one row; `enabled`/`confirm` survive re-sync; hash change resets `approved_at`; backdated `seen_at` shows stale; stdio insert passes the CHECK; `device` row untouched; hub tool list is the same with tables empty or full.
- Web: XSS from DB values, zero DB writes from page requests.

## Effort, risk
- Effort: M (migration, sync module, lifespan hook, queries, DB tests).
- Main risk: pages go blank or stale when Postgres is down or the sync failed, while the live registry is fine. Pages can disagree with what the voice path uses. Also: the stdio CHECK trap, and a future writer that flips `enabled` while runtime ignores it.
- Scope added to #35: sync module, migration 0002, lifespan hook, stale marker, transport map, "synced at" label. Reverses C8 and E9.
