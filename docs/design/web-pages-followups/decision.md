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
