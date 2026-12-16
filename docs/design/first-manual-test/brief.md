# Brief: finish the product for the first manual test

## Overview
The server, the pages and the firmware exist. The owner cannot yet start them with one command, cannot write settings in the UI, and cannot flash from a page. This work closes those gaps in one PR. Most parts follow patterns already in the repo (env files, one-shot compose services, `web/*` dependencies, the audit writer).

## Analysis
- Compose today: `server` and `migrate` only. Postgres is a host service. `ota-db-setup` reads the shell environment only, never a file. A host browser reaches the server through the Docker bridge gateway, which the allowlist rejects by default.
- Web today: read pages, login, re-auth, CSRF helpers, audit writer that never raises. No write route. `docs/security.md` lists the write rules for later.
- Settings: read once at startup (`load_voice_settings`, owner decision D2 of #92: restart applies). `VoiceSettings.updated_at` exists, so the page can show "restart needed".
- Device token: only `OTA_DEVICE_TOKEN_SHA256` in env. Regenerate needs a place for the new hash.
- Model endpoints: `http://` to a hostname is refused. Only loopback or a private IP with `OTA_ALLOW_INSECURE_MODEL_ENDPOINT=1` passes. The turn deadline is a constant of 8 s.
- Research (secondary sources, unverified live): Nanbeige4.3-3B has an official GGUF repo (Q4_K_M 2.79 GB). llama.cpp merged Nanbeige support (4.2) in July 2026. The model thinks by default. speaches has a `latest-cpu` image and the version 0.8.3. ESP Web Tools 10.5.2 (Apache-2.0). The IDF image has `v5.5.x` tags.

## Goals vs. Non-Goals
Goals: the five scope items of `requirements.md`. Every security rule of #98, #99, #100. A budget check on paper.
Non-goals: live reload of settings, tool or MCP forms, OTA, NVS encryption, live model tests, measuring the budget on real hardware.

## Alternatives Weighed
1. Chat runtime. (a) llama.cpp server with `-hf`: one process, pulls the official GGUF, OpenAI-compatible, new enough builds load Nanbeige. Fails if the pinned build lacks the architecture. (b) Ollama: needs a pull step and a second init service, and bundles an older llama.cpp. Fails the same way and adds moving parts. Choice: (a).
2. Where the new token hash lives. (a) A column on the `settings` row, loaded at startup into an in-memory holder that the gateway reads on each connect. Survives restarts, live effect. Fails if the row is missing (then env stays the source). (b) Rewrite `.env` from the web: the app has no write access to the host, and a container with a writable env file is a risk. (c) A new table: more schema for one value. Choice: (a).
3. Break-glass unlock. (a) A trigger file in a tmpfs directory, made by `docker compose exec server ota-admin-unlock`. The server checks it while locked. No listener. Fails if the server container is gone (then a restart clears the lock). (b) A Unix socket: a listener and more code. (c) A loopback endpoint with a token: a network page. (d) A database marker: any SQL writer could clear the lock. Choice: (a).
4. Firmware delivery to the server. (a) A one-shot compose service builds and copies the files into a named volume. The server mounts it read-only. (b) `additional_contexts` copies the build into the server image: ties the server image to a 10-minute firmware build and breaks `read_only` reuse. (c) The owner builds by hand: fails the one-command goal. Choice: (a).
5. Flasher. (a) ESP Web Tools vendored, own page. Fails if it needs inline style under the CSP. (b) `esptool-js` with an own page: more code, strict CSP safe. Choice: (a), fallback (b).
6. Setup script. (a) A Python console script in the server image (`ota-setup-env`), started by a small shell wrapper through `docker run`. Needs only Docker on the host, can import the argon2 helper, testable with pytest. (b) Pure bash plus `openssl`: no argon2 on most hosts. Choice: (a).
7. Model endpoints by hostname. (a) Fixed IPs on a fixed compose subnet. Keeps the endpoint check as is. (b) Allow compose service names: relaxes a control. Choice: (a).

## Key Decisions
See `decision.md`. Each choice above is the recommended one. G1 can override.
