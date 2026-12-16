# Decision: finish the product for the first manual test

Source: `requirements.md`, `brief.md`. Branch `feat/first-manual-test` from `docs/94-report-follow-up-state`. One PR: `Closes #98`, `Closes #99`, `Closes #100`.

## Overview
Seven blocks, one commit per task, tests in the same commit: setup tool, compose stack, migration 0006, write-route framework with the forms, trusted proxies, break-glass unlock, local models, firmware build and flasher, docs.

## Goals and Non-Goals
As in `requirements.md`. No new tool or MCP form. No live reload. No weakened control.

## Technical Plan

### D1. Env files and the secret split
Three files, all mode 0600, all git-ignored, all written by `ota-setup-env`:
- `.env`: server and compose values. The app URL (DML role). `OTA_WEB_ENABLED=true`, `OTA_PIPELINE=voice`, `OTA_ADMIN_PASSWORD_HASH`, `OTA_DEVICE_TOKEN_SHA256`, `COMPOSE_PROFILES=local`, model roles, `OTA_WEB_ALLOWED_CLIENTS` with the fixed gateway address.
- `.env.migrate`: the owner URL. Only `migrate` reads it.
- `.env.setup`: `POSTGRES_PASSWORD`, the admin URL, the owner and app passwords. Only `postgres` and `db-setup` read it.
The script prints the device token and the admin password once, to stdout, and never logs them. Database passwords go only into the files. It refuses to overwrite without `--force`. A shell wrapper `scripts/setup.sh` runs it with `docker run --rm -v "$PWD":/out -u "$(id -u)"` on the server image.

### D2. Compose stack
Services: `postgres` (postgres:16-alpine, named volume, healthcheck, 0.3 CPU, 256 MB), `db-setup` (one-shot `ota-db-setup`, reads `.env.setup`, waits for postgres healthy), `migrate` (waits for `db-setup`), `firmware` (one-shot build, D7), `server` (waits for `migrate` and `firmware`), profile `local`: `speaches`, `llm`. Fixed subnet `172.29.77.0/24`, gateway `.1`, static IPs for the model services (the endpoint check accepts a private IP only, with the insecure flag). Postgres publishes no port. The server publishes `${OTA_PORT}` and mounts a tmpfs `/run/ota` (break-glass file, D6) and the firmware volume read-only. Every service keeps `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, limits and `pids_limit`. A compose lint test (pytest, parses `compose.yaml`) checks these, that the server has no owner or admin URL, and that the budget table in the docs matches.
Exception to check by hand: `speaches` and `llm` write a model cache. They use a named volume plus tmpfs `/tmp` and keep `read_only`. If a service refuses to start, the owner reports it. The exception is then recorded, not hidden.

### D3. Migration 0006 (owner role runs it) — dba reviewed
- `admin_audit` event CHECK: the new list is the 0005 list (all base events and `audit_purge`) plus `settings_changed`, `token_regenerated`, `tool_deleted`, `admin_unlocked`. Use `ADD CONSTRAINT ... NOT VALID`, then `VALIDATE CONSTRAINT`, in one transaction, to keep the lock short. The docstring states the lock level.
- `settings` gains `device_token_sha256 text NULL CHECK (device_token_sha256 ~ '^[0-9a-f]{64}$')` and `device_token_changed_at timestamptz NULL`. NULL means: use the env token. The server compares with `hmac.compare_digest`. A token write updates only these two columns. It does not touch `settings.updated_at`, so the "restart needed" banner stays correct. The settings form uses an explicit column list and never writes the token columns.
- No new GRANT: the app role inherits table grants and default privileges (`db/setup.py`). A pg test proves INSERT and SELECT on `admin_audit` work, UPDATE and DELETE fail, and the grants survive a second `ota-db-setup` run.
- Downgrade refuses to run while rows with the four new events exist, and its notes say that dropping the token column makes the gateway fall back to the env token (a regenerated device then needs re-provisioning).

### D4. Write-route framework (#98)
- `AuditWriter.record_strict(conn, event, ip, detail)` raises on failure, runs on the caller's connection. The existing `record` (never raises) stays for login events.
- `web/writes.py`: one `write_transaction` context manager. It opens a short transaction as the app role, yields the connection, inserts the audit row last, commits. Any failure rolls back and gives 503 with a fixed text. No value in logs.
- Deps per route: `require_session`, `require_csrf` (the existing helper), Origin check, and `require_recent_auth` for dangerous actions. A pytest route-list test fails if a POST, PUT, PATCH or DELETE route lacks CSRF, or if a route in the dangerous list lacks re-auth. Dangerous list now: regenerate token, delete stale tool. (add MCP server, secret headers, confirm and forget-everything have no route in this PR.)
- Post, redirect, get (303). Plain HTML forms. No JavaScript, so the CSP of the pages stays unchanged.
- The `detail` allowlist grows with fixed keys only (`keys` as a comma list of changed column names, `tool_id`). No value is written.

### D5. Forms
- Settings: `GET/POST /settings` edit form for `language` (en, pl, uk), `voice`, `system_prompt` (≤ 2000), `volume` (0–100), `retention_days`, `memory_retention_days`, `speech_cap_s`. Validation reuses the limits of `voice_settings.py`. The page shows "restart needed" when the row `updated_at` is newer than the loaded `VoiceSettings.updated_at` (owner decision D2 of #92 stays: the server reads the row at startup). One audit row `settings_changed` with the key names.
- Regenerate token: `POST /device/token` (re-auth). 32 random bytes, URL-safe. The hash and the audit row go in one transaction. The plaintext shows once on the response page (`Cache-Control: no-store` is already global) and is not stored, logged or put in a URL. A `TokenHolder` on app state holds the active hash. The gateway reads it on each connect. It starts with the DB value if set, else the env value. On regenerate the live device socket closes with a normal close. The page explains the SoftAP re-provision. Without a database the route answers 503.
- Delete stale tools: `POST /tools/{id}/delete` (re-auth). The SQL is `DELETE FROM tool WHERE id = :id AND seen_at < now() - interval '30 days' RETURNING id`. Liveness is checked in code (the registry is in memory). Zero rows give 404 and no audit row. The device server row cannot be a target. The `tool` table has no child keys. Audit `tool_deleted` with the id.

### D6. Trusted proxies (#99) and break-glass (#100)
- `OTA_WEB_TRUSTED_PROXIES` (comma IPs, default empty, bad IP stops startup). `web/client.py` returns the client IP (right-most untrusted entry of `X-Forwarded-For`), the scheme and the host. It reads the headers only when the TCP peer is trusted. The guard, the throttle, the cookie `Secure` flag and the Origin check use it. Tests: a forged header from an untrusted peer, right-most address, allowlist on the forwarded address. `--no-proxy-headers` stays in the Docker CMD. The guide gets a tested proxy recipe.
- `OTA_WEB_LOGIN_GLOBAL_LIMIT` (default 20, 0 turns the global lock off) as in #100.
- Break-glass: `ota-admin-unlock` writes `/run/ota/unlock` (tmpfs, mode 0600, directory 0700, owner uid 10001). The login path, only while a lock holds, checks and removes the file, clears the global and per-IP state, and writes `admin_unlocked` (fail-open for this one event: it uses the never-raise writer, because blocking an unlock on the audit is a lockout). It is run by `docker compose exec server ota-admin-unlock`. No listener, no route. Tests cover the file check, the clear, the audit call, and that no route exists.

### D7. Local models (CPU)
- `speaches`: `ghcr.io/speaches-ai/speaches` with a pinned CPU tag, checked with `docker manifest inspect` (task T10). Models: `Systran/faster-whisper-small` and Piper voices for EN, PL, UK from the speaches model list. A model init step preloads them (`PRELOAD_MODELS`, or the speaches CLI if the env var is wrong). The task records the exact ids it found.
- `llm`: `ghcr.io/ggml-org/llama.cpp` server image, pinned build tag at or after the Nanbeige merge. Command: `-hf Nanbeige/Nanbeige4.3-3B-GGUF:Q4_K_M --alias ${OTA_CHAT_MODEL}` and `--chat-template-kwargs '{"enable_thinking": false}'` (thinking off for latency). Official GGUF repo, so no unofficial quant. Whether stock llama.cpp loads Nanbeige4.3 is **not verified**: the 4.2 support merged, the 4.3 claim comes from a secondary guide. Fallback if the owner finds it fails: set `OTA_LOCAL_CHAT_HF` to another GGUF (for example a Qwen small model) with no code change, and the cloud switch below.
- Env: `OTA_PIPELINE=voice`, `OTA_CHAT_BASE_URL`, `OTA_STT_BASE_URL`, `OTA_TTS_BASE_URL` to the fixed IPs, key `local`, `OTA_ALLOW_INSECURE_MODEL_ENDPOINT=1`, `OTA_CHAT_MODEL=nanbeige4.3-3b`, `OTA_STT_MODEL=Systran/faster-whisper-small`.
- Voice per language: with an empty `voice` setting, the pipeline picks `OTA_TTS_VOICE_EN`, `_PL`, `_UK` from env (new, small change in `pipeline.py`). A set `voice` wins.
- `OTA_TURN_DEADLINE_S` (new, default 8). The local setup writes 30. Without it every CPU turn would time out.
- Cloud switch (documented): remove `COMPOSE_PROFILES=local`, set the three `_BASE_URL`, `_KEY` and model names (the old `.env.example` cloud block stays as the example), keep `OTA_PIPELINE=voice`.
- Budget check (paper, 2026-12-16, no live run). Old budget: 1.2 CPU, 1800 MB for the stack on the t630 (4 cores, 6 GB). New limits: server 0.5/256, postgres 0.3/256, speaches 1.5/1536 (whisper small int8 about 0.5–1 GB, Piper under 0.3 GB), llm 3.0/3584 (Q4_K_M 2.79 GB plus KV cache and runtime). One-shot services run before the others. Total about 5.3 CPU limit and 5.6 GB limit. **This exceeds the old budget about 3× and uses almost all 6 GB of the t630 cores and RAM.** It does not fit next to Postgres, Redis, n8n, Qdrant and OpenWebUI on that host. The limits are set by `.env` so the owner can change them. Open question for the owner: smaller chat model, cloud chat, or a bigger host. The CPU speed of a 3B model on 4 shared cores is a guess (a few tokens per second), so the 5 s p50 goal is not expected for local chat. The owner measures with `docker stats` and the live latency run.

### D8. Firmware build and flasher
- `firmware/Dockerfile` (multi-stage): stage `build` on `espressif/idf:v5.5.x` (pinned after checking the Hub), `idf.py set-target esp32c3 build`, then `esptool merge-bin` with offset 0x0 from `flasher_args.json` (not hard-coded) into `merged.bin`, and a script writes `manifest.json` (name, version, `new_install_prompt_erase`, chip family ESP32-C3, one part at offset 0). Stage `out` (small base image, user 10001) copies the files into the named volume `firmware-out` when the one-shot service runs. Reproducible: `dependencies.lock` pins the components.
- `GET /flasher` (login required, CSP for this page only: `default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'`). The page includes the vendored `esp-web-tools` script from `/static/vendor/`, an "erase first" checkbox (sets the install button's erase prompt via the manifest choice) with the text from `docs/security.md` (NVS is plain: other firmware can read it), and a `<noscript>`-style fallback text shown when `navigator.serial` is missing. No inline script: a tiny own `flasher.js` in `/static/` checks `navigator.serial` and toggles the message.
- `GET /firmware/<name>`: serves only `manifest.json` and `merged.bin` from the read-only volume, behind the login, fixed name list, no path input.
- The page says: the flasher uses the USB cable, update only by USB, Web Serial needs Chrome or Edge and `https://` or `http://localhost`. On a LAN address use the TLS proxy recipe (#99) or the USB fallback.
- Risk: the vendored script may inject inline style. Task T11 checks the built script against the strict CSP rule by reading the file and a pytest that asserts the header. If it needs `unsafe-inline`, the plan stops (escalation) and uses `esptool-js`.

### D9. Docs
`docs/guides/user-guide.md` (new): install, first start, first login, SoftAP setup, web flasher, USB fallback, MCP tools in the config file, backup, troubleshooting, cloud switch, restart after settings. README status line replaced, guide linked first. `docs/delivery-plan.md`, `docs/guides/web-ui.md`, `db-setup.md`, `backup.md`, `speech-server.md`, `docs/security.md`, `THIRD_PARTY.md` updated. Existing guide tests are updated or extended in the same commit.

## Alternatives Considered
See `brief.md`, "Alternatives Weighed" (seven decisions).

## Detailed Implementation
| File | Reason |
|---|---|
| `server/src/ota_server/setup_env.py`, `scripts/setup.sh` | D1 |
| `compose.yaml`, `.env.example`, `.env.migrate.example`, `.env.setup.example`, `.gitignore`, `server/tests/test_compose.py` | D2, D7 |
| `server/src/ota_server/db/migrations/versions/0006_*.py`, `web/auth_audit.py`, `tests/integration/test_migration_0006.py` | D3 |
| `web/writes.py`, `web/auth_audit.py`, route-list test | D4 |
| `web/page_settings.py`, `web/forms.py`, `templates/settings.html`, `db/settings_write.py` | D5 |
| `hub/token_holder.py` or `gateway.py`, `web/page_device.py`, `templates/token.html` | D5 |
| `web/page_tools.py`, `templates/tools.html`, `web/queries.py` | D5 |
| `config.py`, `web/client.py`, `web/guard.py`, `web/auth_deps.py`, `web/auth_throttle.py`, `web/unlock.py`, `web/admin_unlock_cli.py`, `pyproject.toml` | D6 |
| `pipeline.py`, `ratelimit.py`, `config.py`, `endpoints.py` (docs only) | D7 |
| `firmware/Dockerfile`, `firmware/tools/make_manifest.py` and test | D8 |
| `web/page_flasher.py`, `templates/flasher.html`, `static/flasher.js`, `static/vendor/*`, `web/headers.py`, `THIRD_PARTY.md` | D8 |
| docs list in D9 | D9 |

## Risks
- Unverified model facts (D7). Each has a stated fallback.
- The settings form changes the voice path only after a restart. The page says so.
- The `firmware` image build is slow on first run and needs network. The guide says so.
- The paper budget check can be wrong. The owner measures.

## Review round 1 amendments (binding, from the Goldfish pass)
1. `write_transaction` re-raises `HTTPException` unchanged (rollback, no audit row). It maps every other error to 503. Test both.
2. The read opener `db_conn` is READ ONLY. Writes use a separate app-role write connection in `web/writes.py` with `statement_timeout`, `lock_timeout` and the 503 mapping.
3. Delete stale tool: the id is a UUID string (`CAST(:id AS uuid)`). 404 when no row is deleted (unknown, too recent, or the device server row). 409 when the tool is live. The SQL also has `AND mcp_server_id IN (SELECT id FROM mcp_server WHERE transport <> 'device')`. Test `test_device_server_row_not_deletable`. Path is `/tools/{tool_id}/delete` everywhere.
4. The route-list test matches dangerous routes by one shared constant of route names, not by a path string. `NEXT_PATHS` in `auth_deps.py` gains `/device`. A dangerous POST maps to its GET page for the re-auth `next`.
5. T2 follows D3: `NOT VALID` then `VALIDATE`, list includes `audit_purge`. Extra tests: `test_grants_survive_second_db_setup`, `test_downgrade_refuses_with_new_events`.
6. `docker compose config` on a clean checkout: the three env files get `required: false` on `env_file`, so the lint test runs without the files. T14 uses the `postgres-test` service (profile `test`) and then `pytest tests/integration`. The lint test reads YAML with the `yaml` module; T10 adds `pyyaml` as a dev dependency (the lock file changes in that commit).
7. D7 env list is complete: `OTA_CHAT_BASE_URL`, `OTA_STT_BASE_URL`, `OTA_TTS_BASE_URL`, `OTA_TTS_MODEL` (a Piper voice model id, not a single id for all three languages: the model is fixed per speaches and the `voice` picks the language voice), `OTA_*_KEY=local`. Fixed IPs: speaches `172.29.77.10`, llm `172.29.77.11`. T1 writes these values from constants shared with T10 (`ota_server/setup_defaults.py`), so there is one source.
8. Wave clashes fixed in `tasks.json`: T6 after T4, T5 after T12 and T9, T8 after T3, T13 after T1, T9, T11. Routers register in `web/routes.py::build_router`. Each new web prefix is added to `WEB_PREFIXES` in the same commit (it carries no-store and the CSP).
9. T7: fall back to the TCP peer when `X-Forwarded-For` is empty, malformed or fully trusted. `OTA_WEB_TRUSTED_PROXIES` takes IPs and CIDR ranges, IPv4 and IPv6. The cookie is Secure when the flag is set or the effective scheme is https. Tests: `test_throttle_keys_on_forwarded_ip`.
10. T8: the unlock check sits in `web/page_auth.py::attempt`, the path both login and re-auth use. The audit row carries the client IP.
11. T3: `test_foreign_origin_rejected` with a valid CSRF token. T5: `getattr(app.state, "token_holder", None)` fallback in the gateway, so gateway tests without the lifespan still pass.
12. T4: field limits live in `web/forms.py` and mirror the DB CHECKs (retention 1..3650, speech_cap_s 5..600, volume 0..100). T11: use `esptool merge-bin`. T13: extend the existing guide tests, create no `test_guides.py`.
13. One Postgres integration test proves the atomic audit for each write (settings, token, tool): a forced audit failure leaves the data unchanged. T14 runs it.
14. T13 and T14 run the pylint structure checks of `gate.sh`.

## Architect review amendments (binding, AFK G1 replacement, opus high)
15. B1: T14 starts the `postgres-test` service (profile `test`), then runs `pytest tests/integration`, and runs `server/scripts/gate.sh` for the gate (it holds the pylint line). No `integration` service exists.
16. B3: the `llm` command adds `-c 8192 --parallel 1 -t 3 --jinja` (Nanbeige config allows a 524288 context, which would exhaust the 3584 MB limit). `test_compose.py` asserts that `-c` is set.
17. Model decision (architect, replaces the peer's request): the default stays Nanbeige4.3-3B, `Nanbeige/Nanbeige4.3-3B-GGUF:Q4_K_M`, on llama.cpp server (not Ollama: no library entry, and reports of broken `think:false`). The peer claim "no GGUF" is false: the official GGUF repo exists (BF16, Q8_0, Q6_K, Q4_K_M 2.79 GB). The llama.cpp tag must be at or after the merge of Nanbeige4.2 support (PR 25994). Whether 4.3 loads is **not verified**: same `model_type` as 4.2, so likely. Fallback with no code change: set `OTA_LOCAL_CHAT_HF` to a Qwen3-1.7B Q4_K_M GGUF (about 2.0 CPU, 2048 MB, not verified). No optional profile. Nanbeige has two loops (`num_loops 2`), so it is likely slower per token than a plain 3B model (estimate).
18. T9 adds a pytest tool-call round trip with a fake chat endpoint that returns `tool_calls` (the current fake does not). Reason: tool calling is the risk of small models.
19. The owner confirms at the first `docker compose up` that llama.cpp loads Nanbeige4.3 and that tool calls work with thinking off. If not, use the Qwen fallback. This goes into the user guide and the AFK report.

## T12 findings (vendored esp-web-tools 10.5.2, CSP read)
Tarball integrity equals `npm view` (sha512-i5qsHv1b...). Files in `static/vendor/esp-web-tools/`, hashes in `THIRD_PARTY.md`. Read against `style-src 'self'`, `script-src 'self'`, `connect-src 'self'`, no `unsafe-inline`:
- No `eval`, `new Function`, `importScripts`, `new Worker`, `WebAssembly`, no CDN script or fetch. Dynamic `import("./x.js")` are relative (same origin). `fetch` only for the manifest and the parts (same origin). So no `unsafe-eval`, no CDN.
- Install button, install dialog and Lit use `adoptedStyleSheets` and `new CSSStyleSheet().replaceSync` (allowed by the CSP) and CSSOM calls (`style.setProperty`, `styleMap`, also allowed). They do not need `unsafe-inline` in Chrome and Edge, the browsers that have Web Serial.
- Inline style that the CSP would block, all outside the install path: (1) the `<style>` and `innerHTML` of the log console (`ewt-console`, install-dialog), only the look of the console; (2) static `style="width: 28px..."` attributes in the "no port picked" dialog svg; (3) `createElement("style")` fallbacks in `install-button.js` and `styles-*.js`, taken only when constructable stylesheets are missing. Effect: cosmetic loss in the console and an icon, no loss of function. A pytest pins these three files; a new version needs a new read.
- Hard-coded URLs: `my.home-assistant.io` links (only with a Home Assistant manifest field, which ours lacks) and driver download links (silabs, wch) as plain anchors in the error dialog. Navigation, not a fetch; `default-src 'none'` does not stop it.
- Decision: the CSP stays as in D8; no `unsafe-inline`, no `esptool-js` fallback needed. Not tested in a real browser (no Chrome here): the owner confirms the dialog opens and flashes at the first manual test.
- Erase checkbox: the install dialog takes its erase choice from the manifest (`new_install_prompt_erase` asks in the dialog); the page cannot switch it per click with one fixed manifest. The checkbox only shows a hint ("choose Erase device").

## T10 findings
Checked 2026-12-16 with `docker manifest inspect` (no pull). No live run.
- `ghcr.io/speaches-ai/speaches:0.8.3-cpu`: exists, same index digest as `latest-cpu` (first manifest sha256:1d4f852f...). Pinned to the versioned tag.
- `ghcr.io/ggml-org/llama.cpp:server-b13326`: index exists. The tag list could not be read (curl blocked by a hook), so the tag was found by probing build numbers; b13326 was the newest hit of a step-3 scan up to b30000 (sparse sampling, so a newer tag may exist). **UNVERIFIED: whether b13326 is at or after the merge of Nanbeige4.2 support (PR 25994).** It probably predates it. The owner must find a newer `server-b<N>` tag and bump it in `compose.yaml` before the first run.
- Piper voice ids UNVERIFIED (Hugging Face not queried): `speaches-ai/piper-en_US-amy-medium`, `speaches-ai/piper-pl_PL-darkman-medium`, `speaches-ai/piper-uk_UA-ukrainian_tts-medium`. STT `Systran/faster-whisper-small`.
- UNVERIFIED: speaches preload env `PRELOAD_MODELS`, its cache path `/home/ubuntu/.cache/huggingface/hub`, llama.cpp `LLAMA_CACHE=/cache`, `read_only` on speaches and llm, and whether llama.cpp loads Nanbeige4.3 (amendment 19).
- `.env.example` has no `OTA_TTS_VOICE_*` lines: `test_qa_029` forbids that substring in `.env.example` and `compose.yaml`.
- Postgres keeps `cap_drop: [ALL]` plus `cap_add` CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID (the image entrypoint needs them).
- Stale tests (not T10 files): `test_db_setup_guide.py::test_migrate_reads_only_the_migrate_env_file` and `::test_server_has_no_database_url_mapping` expect the short `env_file: .env` form and `${OTA_DEVICE_ID:?`. Amendment 6 (`required: false`) overrides; they need updating.
- The firmware image runs as uid 10001 and writes `/firmware`; a fresh named volume is root-owned unless the image has that dir owned by 10001 (T11 check).

Budget (limits, `compose.yaml` header table; one-shots excluded, they run first and exit):

| service | cpus | mem MB |
|---|---|---|
| server | 0.5 | 256 |
| postgres | 0.3 | 256 |
| speaches | 1.5 | 1536 |
| llm | 3.0 | 3584 |
| total | 5.3 | 5632 |

One-shots: db-setup 0.2/128, migrate 0.2/128, firmware 0.5/128. Without profile `local`: 0.8 CPU, 512 MB.

## Review round 1 results

Findings fixed:
- Compose comments and guides now agree on the verified facts. The llama.cpp tag `b11146` is 993 commits after the Nanbeige4.2 merge commit `b77d646`. The three Piper voice repos exist.
- The guides warn about the gateway address in `OTA_WEB_ALLOWED_CLIENTS` with rootless Docker or Docker Desktop.
- The user guide notes that `setup.sh --force` makes new database passwords (run `docker compose down -v` first) and that `docker compose build server` must run first.

Findings accepted:
- Settings POST does not need re-auth. The owner brief lists re-auth only for dangerous actions. A settings change is reversible and applies only after a restart (decision D2 of the settings issue).
- A 404 or 409 on delete writes no audit row. Nothing changed, and the transaction rolls back by design.
- No Permissions-Policy header. The flasher runs in a top-level page that the CSP already limits.

Follow-ups:
- Pin images by digest and the Hugging Face model by revision.
- Run postgres as user 70:70 without `cap_add`.
- Give postgres only `POSTGRES_PASSWORD` instead of the whole `.env.setup`.
- The `cap_add` set is the minimum for the image entrypoint.

## Model default change
On 2026-12-16 the owner asked for Qwen3 1.7B as the default local chat model. The architect had chosen Nanbeige4.3-3B. The default is now `Qwen/Qwen3-1.7B-GGUF:Q8_0` with the alias `qwen3-1.7b`.
Reason: the model is smaller (about 1.8 GB), so it needs less memory and runs faster on CPU. The repo exists and holds one file, `Qwen3-1.7B-Q8_0.gguf`.
Nanbeige stays one setting away: set `OTA_LOCAL_CHAT_HF=Nanbeige/Nanbeige4.3-3B-GGUF:Q4_K_M` and `OTA_CHAT_MODEL=nanbeige4.3-3b` in `.env`. The limits and the budget table are unchanged.
