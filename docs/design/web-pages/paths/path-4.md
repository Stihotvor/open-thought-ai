# Path 4: separate admin process

Lens: the pages run as a second ASGI app (`ota-web`), in its own compose service and port. It never shares memory with the voice server. The voice server gains one internal read-only status route.

## Facts
- `compose.yaml` has `server`, `migrate`, `postgres-test`. `server` has `cpus 0.5`, `mem 256m`, `pids 128`, `read_only`.
- `main.py` keeps the registry in `app.state.mcp_sources`. `engine.py` uses NullPool.

## Files
- `web/app.py` (`create_web_app()`, headers middleware), `web/guard.py`, `web/queries.py`, `web/templates/`.
- `web/status_client.py`: fetches voice status, 1 s timeout, "unknown" on any error.
- `web/cli.py`: runs uvicorn. pyproject: `ota-web = "ota_server.web.cli:main"`, dependency `jinja2`.
- `ota_server/status_route.py`: internal route on the voice app. Names, states, tool names, descriptions only.

## Compose
- Service `web`: same image, `command: ["ota-web"]`, `env_file: .env`, `profiles: [web]` (off by default, C5).
- Port `127.0.0.1:${OTA_WEB_PORT:-8001}:8001`. Same hardening as `server`. Limits `cpus 0.2`, `mem 128m`, `pids 64` (assumption).
- `depends_on: migrate`. No dependency on `server`.
- `OTA_STATUS_URL=http://server:8000/internal/mcp-status`. Not published on the host.

## MCP live state
- The status route reads `app.state.mcp_sources` per call. No MCP call (F4).
- The web process reads the servers file itself (read-only mount). Configured and live: "live". Configured, not live: "not connected" (E7). Voice unreachable: every server "unknown".
- OPEN: the internal route has no auth. Peer filter on the compose subnet is a guess. A bearer secret from env is an option.

## Connection budget (C7)
- Voice: retention loop, 1 at peak. Web: NullPool, 1 per request, semaphore of 3. Peak 4 of 5.
- The two processes share no pool. `OTA_WEB_MAX_DB=3`, rejected above 4 at startup.

## Guard (C6)
- `admin_guard` reads the socket peer, ignores `X-Forwarded-For`, None gives 404. Uvicorn with `proxy_headers=False`.
- Main problem: with Docker port publishing, a host request arrives from the bridge gateway, not `127.0.0.1`. A loopback guard inside the container then returns 404 for every host request. Fix (assumption): allow loopback or the configured gateway address. Test on a real Docker run. This problem applies to every in-container loopback guard, also in paths 1 and 3.

## Tests
- Unit: guard, headers, `|safe` scan, XSS, secrets (M4, M5, M7). Status client: ok, timeout, 500, bad JSON.
- F1: break the DB and templates in the web process; voice `/healthz` and a WebSocket echo still pass.
- Integration (`OTA_TEST_DATABASE_URL`): 10,000 conversations, 200,000 turns, EXPLAIN, p95, connection count.
- Compose smoke: host 127.0.0.1:8001 gives 200, LAN IP refused, `/internal/mcp-status` not reachable from host.

## Effort, risk, #36
- Effort: M. Two entry points, one compose service, one internal route.
- Main risk: the loopback guard behind Docker port mapping. Others: a new unauthenticated internal route on the voice app; one more container against the resource budget.
- #36: replace `admin_guard`. Writes go through the web connection, so revisit the budget. Settings writes need a way to reach the voice process (restart or reload). Bearer secret on the status route if the web port is exposed.
