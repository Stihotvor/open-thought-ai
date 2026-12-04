# Requirements: settings source moves to the database (issue #92)

Source: issue #92, `docs/design/web-pages/decision.md` (follow-up 3), `server/src/ota_server/config.py`, `main.py`, `gateway.py`, `pipeline.py`, `agent.py`, `web/views.py`, `web/queries.py`, `db/retention.py`, migration `0001_initial.py`. Size: M.

## Business Goals
- The owner changes the settings in one place: the `settings` row in the database. Today the voice path reads language, volume and voice from env, and the web page shows both sources.
- The settings page (#35) can later edit the row without an env change. #92 prepares the source. The edit form is a follow-up.

## Decisions by the owner (AskUserQuestion, 2026-12-04)
- D1. Scope: the existing columns of the `settings` row: `language`, `voice`, `system_prompt`, `volume`, `retention_days`, `memory_retention_days`, `speech_cap_s`. Secrets, URLs and flags stay in env.
- D2. Reload: restart. The server reads the row once at startup. A changed row applies after a restart.
- D3. Migration: no env support for the moved keys. The database holds the defaults, keeps them, and the owner changes them later. Env values for moved keys are ignored.

## Technical Constraints
1. Moved keys leave `Settings`: `language`, `volume`, `tts_voice` (becomes column `voice`). Env vars `OTA_LANGUAGE`, `OTA_VOLUME`, `OTA_TTS_VOICE` stop having an effect.
2. Stay in env: device id and token hash, `pipeline`, `turns_per_minute`, `turn_burst`, `history_turns`, MCP keys, web keys, admin hash, database URLs, model keys and endpoints.
3. Column defaults in `0001_initial.py` are the defaults. Volume default is 50 (env default was 60).
4. The server reads the row as the app role, with `ota_server.db` helpers. The app role already has SELECT on `settings` (the retention job reads it).
5. No `OTA_DATABASE_URL` (echo mode, tests, first run): the server uses built-in defaults equal to the column defaults, held in one place.
6. `system_prompt` is limited to 2000 characters at load time (the column has no CHECK). A write path for the row is not in scope. No new dependency.
7. `gate.sh` stays green without Docker. Integration tests skip without `OTA_TEST_DATABASE_URL`.
8. Logs hold counts and key names only. They never hold `system_prompt` text or a URL.

## Scope by column
- `language`, `voice`, `volume`: used by the voice path and the `hello` frame. They come from the row.
- `system_prompt`: the voice chat adds it to the system prompt when it is not empty.
- `retention_days`: already used by the retention job. No change.
- `memory_retention_days`, `speech_cap_s`: no consumer exists in the code. The page keeps the label "not used yet". Wiring them is out of scope.

## Open design questions (answered in decision.md, open to override at G1)
- How does `system_prompt` combine with the generated prompt in `agent.py`: append after it, or replace it?
- Is a missing `settings` row at startup an error or a fall back to built-in defaults?

## Self-answered
- Self-answered: when `OTA_DATABASE_URL` is set and the database is down at startup, the server stops with a clear error. The row is the source of truth, and a silent fall back would hide a wrong volume or language.
- Self-answered: the web settings page labels the moved keys "db" only. The "env" block shows only keys that remain in env.
- Self-answered: the deploy files (`.env.example`, `compose.yaml`, guides) drop the moved env vars, with a note in the docs about the ignored vars.
- Self-answered: the seed row from `0001_initial.py` exists, so no new migration is needed.

## Edge Cases
- No `OTA_DATABASE_URL`: built-in defaults apply. Echo and tests work as before.
- Row present with a non-default value: the voice path and the device `hello` frame use it.
- `OTA_LANGUAGE`, `OTA_VOLUME` or `OTA_TTS_VOICE` still set in an old `.env`: ignored, no startup error.
- Row value fails the Python model (a CHECK in the database blocks this, but the code validates again): startup stops with the key name.
- Row changed while the server runs: no effect until restart (D2).
- `system_prompt` empty: the generated prompt is unchanged.

## Failure Modes
- Database down at startup with a URL set: startup fails with the exception class name only.
- Settings row missing: startup stops with "settings row missing" (decision at G1 if a default is better).

## Success Metrics
- With a row `language=pl, volume=30, voice=x`, the `hello` frame carries `pl` and 30, and the pipeline uses `pl` and `x`.
- With no database URL, behaviour equals today's defaults except volume 50.
- The settings page shows no moved key under "env".
- Coverage stays at or above the project `fail_under`. `gate.sh` green without Docker. Integration test green on Postgres 16.
