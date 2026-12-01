# Decision: web pages follow-ups (issue #35)

Source: `docs/design/web-pages/decision.md`, section "Follow-ups". The solution-architect role decides because the user is away. No GitHub issue exists for these items. Each PR has no `Closes` line.

## 1. Compose smoke test (QA-074)
- Decision: run the check by hand with a throw-away compose project and env file. Record the result in `qa/results.md`. Fix a defect only if one shows.
- Result: no code defect. Host gets 200 with the gateway in the list. A non-gateway source gets 404. Other containers on the host look like the gateway, so the guide warns about them.
- Grill-me answers (safest default): no database is needed for the check. No real secret is used. The guard stays as it is.

## 2. Registry sync and stale-tool marker
- Decision: a daily loop (first run 10 s after start, only when `OTA_DATABASE_URL` is set) writes the live registry into `mcp_server` and `tool` as the app role. The same loop pattern as the retention loop. No schema change: the app role has DML only and the tables exist from migration 0001.
- Rules of the sync (`db/registry_sync.py`):
  1. Transport map: `http` to `streamable_http`, `sse` and `stdio` unchanged.
  2. `url` is written as the empty text for every server. A URL can hold a secret, and the device CHECK needs a non-NULL value for any other transport. Headers are never written.
  3. The sync never writes `mcp_server.enabled` and never touches the `device` row.
  4. A new tool gets the column defaults: `enabled=false`, `confirm=true`.
  5. A seen tool gets `seen_at = now()`. A changed `schema_hash` sets `enabled=false` and clears `approved_at`, as in `docs/data-model.md`.
  6. No row is deleted. A tool that is no longer listed keeps its old `seen_at`. The admin deletes stale tools in #36.
  7. `schema_hash` is the existing `tool_hash` of the name, description and schema in the live spec. It can differ from the pin in the servers file, because the hub cuts descriptions.
- Page: the Tools page adds a State column. Live tools show "live". Stored tools that are not live show "stale" (not seen for 30 days) or "not live". A missing or failing database removes the extra rows only. The page still lists live tools.
- Grill-me answers (safest default): store no URL. Do not store tool descriptions. Keep `confirm` from the database for stored rows. Sync once a day, so `seen_at` stays fresh on a long run.
- dba check: the upsert uses the unique keys `uq_mcp_server_name` and `uq_tool_mcp_server_id_name`. One transaction per run. Tested as the app role on Postgres 16.

## 3. Settings source from env to the database row: skipped
- Decision: not delivered. The step needs a change of scope.
- Reason: the Settings page only shows values. The server itself reads `language` and `volume` from env. `gateway.py` sends them to the device at hello, and `main.py` gives `language` to the voice pipeline and the hub. A page-only change would show a database value that the server does not use. That would mislead the owner.
- Strategic fix (a follow-up for the owner to decide): read `language` and `volume` from the `settings` row when a session starts, and keep the env value as the fallback. The fallback is needed because the database is optional (no `OTA_DATABASE_URL`) and a database outage must not stop the voice path (F1). The change touches the voice path, `compose.yaml` (OTA_LANGUAGE and OTA_VOLUME defaults) and the page labels. It fits best with the edit forms of #36.
- Grill-me answer (safest default): leave the runtime and the page as they are.

## 4. Fail-fast cap and cached engine for page reads
- Decision (replaces the 2 s wait of rule 7 in `web-pages/decision.md`):
  1. Fail fast. `ACQUIRE_TIMEOUT_S` is 0. When all 3 web slots are in use, the request gets 503 at once and no thread waits.
  2. The connect timeout of web reads is 2 s, not 5 s. The database is local, so a slow connect is a fault. The worst case for a request drops from 7 s to 2 s.
  3. One cached engine per URL (`functools.lru_cache`, size 2) in `web/db.py`. The engine uses `NullPool`, so it holds no connection and the 3-slot budget stays valid. The cache holds the URL text that the settings already hold.
  4. `db/engine.py` gets `build_engine(url, connect_timeout)`. `make_engine` uses it, so retention and migrations do not change.
- Measured (postgres:16 in a throw-away container, median of 40 reads of `SELECT 1`, loopback): new engine per read 14.4 ms, cached engine 11.5 ms. Busy slots give 503 in under 1 ms (0.45 ms in the unit test, limit 50 ms). Test: `tests/integration/test_web_db_pg.py` and `tests/test_web_db.py`.
- Grill-me answers (safest default): keep NullPool and the 3-slot cap. No pool, because the budget is 3 web plus 1 retention connections. No retry on 503.
