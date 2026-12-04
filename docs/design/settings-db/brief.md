# Brief: settings source moves to the database (issue #92)

## Overview
The voice path reads `language`, `volume` and `tts_voice` from env through `config.Settings`. The `settings` row holds the same keys plus `system_prompt`, but only `retention_days` is used. The owner decided (see `requirements.md` D1-D3): the existing row columns become the source, the server reads them once at startup, and env stops supporting the moved keys.

## Analysis
- Fact: `Settings` is built once (`get_settings`, `lru_cache`). `main.py` builds `VoicePipeline(language, tts_voice)` once. `gateway.py` sends `language` and `volume` in the device `hello` frame from `Settings`.
- Fact: the retention loop already reads the row with the app role. The DB helpers (`db/engine.py`, `db/settings.py`) exist.
- Fact: seed row from `0001_initial.py` exists, so no migration is needed.
- Fact: `system_prompt(language)` in `agent.py` builds the prompt from the language only. Nothing reads the `system_prompt` column.
- Guess: `latency_run.py` and some tests read the env names. The spec step lists each user.

## Goals vs. Non-Goals
Goals:
- One source for `language`, `voice`, `system_prompt`, `volume`: the row.
- The voice path and the `hello` frame use the row.
- The web page shows the moved keys as "db" only.

Non-Goals:
- An edit form or a write route (needs a write engine, CSRF, re-auth and audit: follow-up).
- Reload without restart (decision D2).
- Wiring `memory_retention_days` and `speech_cap_s`.
- Moving secrets, URLs, flags, rate limits or `history_turns`.

## Alternatives Weighed
1. **Snapshot at startup (chosen).** A new `load_voice_settings` reads the row once in `lifespan` and stores a frozen `VoiceSettings` in `app.state`. The pipeline and the gateway read it from there. Trade-off: a changed row needs a restart, which matches D2. Fails when the row is wrong at startup: the server stops, which is the intended fail-fast.
2. **Loader object with a cache (TTL).** A small class reads the row on demand with a time-to-live. Trade-off: edits apply without restart, but it adds time-based behaviour and a query on the connect path. Fails under a database outage during a connect: it needs a stale-value rule. Rejected: D2 chose restart.
3. **Env as a fallback layer.** The row wins when set, env fills gaps. Trade-off: easy upgrade for old `.env` files, but two sources stay and the page cannot say which value is in force. Fails the goal "one source". Rejected: D3 says no env support.

## Key Decisions
- K1. The row is read as the app role, through one function in `ota_server/db/`, not in `config.py`. `Settings` stays env-only.
- K2. Built-in defaults live in one constant that equals the column defaults. A test compares the constant with the migration defaults.
- K3. `system_prompt` text is appended after the generated prompt under a fixed heading, so the safety rules stay first.
- K4. With a database URL, a missing row or an unreadable database stops startup. Without a URL, the defaults apply.
- K5. Old env vars are ignored with no warning. The docs say so.
