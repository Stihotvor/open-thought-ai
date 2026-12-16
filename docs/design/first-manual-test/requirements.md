# Requirements: finish the product for the first manual test

Source: owner brief (2026-12-16), issues #98, #99, #100 (follow-ups of #36), `compose.yaml`, `.env.example`, `server/src/ota_server/{config,main,gateway,endpoints,ratelimit,web/*}`, `docs/security.md`, `docs/guides/*`, `firmware/`. Size: L (many parts, each M). One branch `feat/first-manual-test`, one PR, one commit per change.

## Business Goals
- The owner runs one setup script and `docker compose up`. The stack then runs with no cloud key: Postgres, schema setup, migrate, server, local speech and chat models, and the firmware build.
- The owner manages settings, the device token and stale tools in the web UI, and flashes the board from a web page. Tools and MCP servers stay in the config file.
- The owner runs the manual tests at the end: live latency run, LiteLLM fallback, board sounds (#38, #39, #41), soak, reconnect and restart. These stay manual and outside this PR.

## Technical Constraints
1. Do not weaken a security control. The app database URL stays DML only. The owner URL and the admin URL never reach the server container. Keep `read_only`, `cap_drop: [ALL]`, `no-new-privileges` and resource limits on every service we run. A service that cannot keep one needs a written exception in `decision.md`.
2. Keep the CSP strict: no inline script or style, no CDN. A page-specific relaxation is allowed only to add `script-src 'self'` and `connect-src 'self'` on the flasher page.
3. Write routes: session, CSRF, Origin check, re-auth for dangerous actions, and the audit row in the same transaction. A failed audit insert rolls back the change and returns 503 (#98).
4. Trusted proxies (#99): `OTA_WEB_TRUSTED_PROXIES`. Forwarded headers count only from a trusted TCP peer.
5. Break-glass unlock (#100) is not reachable from any network page and writes an audit row.
6. Update only by USB: the flasher uses the USB cable. The device gets no OTA.
7. Tests: pytest only. No live test. The gate stays: ruff, format, mypy, bandit, pylint structure checks, pytest, and the integration tests on Postgres 16 (compose test profile).
8. Docs follow STE style. `docs/guides/user-guide.md` is the one entry guide.
9. CPU only. No GPU, no cloud key needed for the default stack.
10. Model facts that came from secondary sources (Nanbeige llama.cpp support, speaches image tag and voice ids) are unverified until the owner runs the stack. The plan names a fallback for each.

## Scope
1. One-command setup: `.env`, `.env.migrate`, `.env.setup` written by a script with generated secrets.
2. Local models: speaches (STT and TTS), llama.cpp server with Nanbeige4.3-3B (GGUF from the official repo), default `OTA_PIPELINE=voice`.
3. Web write forms: settings, regenerate token, delete stale tools. Rules from #98, #99, #100.
4. Web flasher page behind the login. Firmware built in a compose stage.
5. User guide, README, delivery plan and guide updates.

## Out of scope
#85, #95, #5, #7, tool forms, MCP server forms, live settings reload, OTA, NVS encryption. #38, #39, #41 are "manual, by owner, at the end".

## Open design questions (answered in decision.md, open to override at G1)
- Does a settings edit apply live or after a restart?
- Where does the new device token hash live, and how does a running gateway use it?
- How does the owner unlock the global login lock without a new network surface?
- Can the stack stay inside the old CPU and RAM budget with local models?
- Can the flasher keep the strict CSP?

## Self-answered
- Self-answered: no AskUserQuestion batch. The owner is away and the brief names every product choice.
- Self-answered: the setup script prints the device token and the admin password once. The database passwords go only into the files (least exposure). This differs from "each secret".
- Self-answered: the local model services sit in the compose profile `local`. The setup script writes `COMPOSE_PROFILES=local` into `.env`, so plain `docker compose up` starts them. A cloud setup removes the profile.
- Self-answered: size L, but no four-path divergence. Each part follows an existing pattern in the repo. Alternatives are weighed per decision in `brief.md`.

## Edge Cases
- `.env` exists: the script refuses and changes nothing unless `--force`.
- The audit insert fails during a write: change rolled back, 503, nothing logged with secrets.
- The database is down: write forms answer 503. Reads keep the current behavior.
- The token is regenerated: the live device socket closes. The new plaintext shows once and is never stored or logged.
- Web Serial is missing (Firefox, Safari, plain http on a LAN address): the page shows a clear message and the USB fallback.
- The firmware build fails: the server does not start (dependency on the build service). The guide shows how to skip it.
- A model download fails (no network): the model service stays unhealthy, the server still starts, a turn ends with an error code.

## Failure Modes
- The 3B model on 4 CPU cores is slower than the 8 s turn deadline. Mitigation: `OTA_TURN_DEADLINE_S` (new, default 8), local default 30. The p50 ≤ 5 s goal stays a cloud-model goal.
- Local models exceed the 1.8 GB stack budget. Mitigation: record the numbers, give the model services their own limits, and ask the owner at the end.
- esp-web-tools needs inline style under CSP. Mitigation: fallback to `esptool-js` with an own small page. Never `unsafe-inline`.

## Success Metrics
- `docker compose config` is valid. The compose lint test passes (hardening, limits, no owner URL in the server env).
- pytest and the gate pass, including integration tests on Postgres 16.
- One PR with `Closes #98, #99, #100` and a manual test plan.
