# Decision: settings source moves to the database (issue #92)

## Overview
The server reads `language`, `voice`, `system_prompt` and `volume` from the `settings` row once at startup. `Settings` drops `language`, `volume` and `tts_voice`. See `requirements.md` (D1-D3) and `brief.md`.

## Goals and Non-Goals
Goals: one source (the row) for the four voice keys. The device `hello` frame, the pipeline and the web page agree with the row.
Non-Goals: an edit form or write route, reload without restart, `memory_retention_days` and `speech_cap_s`, moving secrets or tuning keys, a change to the `latency_run` tool (it keeps its own `OTA_TTS_VOICE`, because it is a standalone measuring tool and not the server).

## Technical Plan
1. New `db/voice_settings.py`: a frozen `VoiceSettings` (language, voice, system_prompt, volume), the constant `DEFAULT_VOICE_SETTINGS` (equal to the column defaults of migration 0001), and `load_voice_settings(db_settings)`. It returns the defaults when `database_url` is None. Otherwise it runs one SELECT as the app role. A missing row, a database error or an invalid value raises `VoiceSettingsError` with the key name or the exception class only.
2. `main.lifespan` builds one `DbSettings`, shares it with the loader, the retention task and the sync task, and calls the loader with `asyncio.to_thread` after `check_startup`. It stores the result in `application.state.voice_settings`, passes it to `start_reply_source`, and logs one INFO line: source (db or default), `updated_at`, language, volume. The line never holds `system_prompt` text. Echo mode reads the row too, because the `hello` frame needs it. The loader limits `system_prompt` to 2000 characters and raises `VoiceSettingsError` naming the key when the text is longer.
3. `gateway.device_endpoint` takes `language` and `volume` from `ws.app.state.voice_settings` (fallback `DEFAULT_VOICE_SETTINGS` when the lifespan did not run, as in a TestClient without a context manager). It passes the same `language` to `DeviceSession` (`gateway.py:87`, used by the hub for confirm texts), to the `hello` frame and, through the reply source, to the pipeline.
4. `agent.system_prompt(language, extra="")` appends the owner text under the heading "Additional instructions from the owner:" when `extra` is not empty (K3). `VoicePipeline` receives `language`, `voice` and `extra` from `VoiceSettings`.
5. `web/views.py`: `ENV_FIELDS` keeps only `pipeline`. `USED_SETTINGS` becomes `language`, `voice`, `system_prompt`, `volume`, `retention_days`. Only `memory_retention_days` and `speech_cap_s` stay "not used yet". `system_prompt` still shows its length only. The page adds one line: "Changes apply after a server restart." (the page reads the live row, the voice path reads the startup snapshot).
6. Deploy files: remove `OTA_LANGUAGE`, `OTA_VOLUME`, `OTA_TTS_VOICE` from `.env.example` and `compose.yaml`. Fix the text in `docs/guides/confirm-test.md` and `docs/guides/speech-server.md`. Add one note about the ignored env vars and the restart rule to `docs/data-model.md` or the settings guide (whichever documents `settings`).

## Resolved open questions
- `system_prompt` is appended, never a replacement, so the safety rules stay (K3).
- A missing row stops startup when a database URL is set (K4). The seed row makes this a broken-install signal.

## Alternatives Considered
See `brief.md`. The chosen path is the startup snapshot. It gives up reload without restart. The TTL loader stays available as a later change, behind the same `VoiceSettings` type.

## Detailed Implementation
- `server/src/ota_server/db/voice_settings.py` (new): the type, the defaults, the loader. Reason: one place for the row to Python mapping, testable without a server.
- `server/src/ota_server/config.py`: remove three fields. Reason: D3.
- `server/src/ota_server/main.py`: load and store the snapshot, pass it to the reply source. Reason: single read at startup (D2).
- `server/src/ota_server/gateway.py`: read the snapshot for `hello`. Reason: the device must match the pipeline.
- `server/src/ota_server/agent.py` and `pipeline.py`: the `extra` prompt text and the constructor change. Reason: gives `system_prompt` a consumer.
- `server/src/ota_server/web/views.py`: field lists. Reason: the page must show the real source.
- `.env.example`, `compose.yaml`, `docs/guides/confirm-test.md`, `docs/guides/speech-server.md`, settings doc: remove stale vars and explain the new rule.
- Tests: new `tests/test_voice_settings.py` (defaults equal migration defaults, loader maps a row, missing row, bad value, too long `system_prompt`, no URL, the INFO line holds no prompt text); a gateway test that `hello`, `DeviceSession` and the pipeline use the same language; a gateway test without lifespan; update `test_config.py`, `test_gateway.py`, `test_pipeline*.py`, `test_agent.py`, `test_web_views.py`; one integration test on Postgres 16 that reads a changed row and checks the `hello` frame values.

## Risks
- Volume default moves from 60 to 50 for installs that never set it. The note in the docs states this.
- Startup now fails when the database is down. This is intended (K4) and logged by class name.
- Old `.env` files with the removed vars keep working, but the values do nothing. The doc note covers this.
