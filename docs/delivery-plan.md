# Delivery plan

No deadline. Milestones run in order. Each task becomes one GitHub issue with a "Done when" check.
Hours are human hours with AI help (estimates).

| # | Milestone | Done when | Hours |
|---|---|---|---|
| M0 | Repo, docs, protocol v1 spec | Docs reviewed and merged | 3–5 |
| M0.5 | Hardware review (EDA agent) | `docs/hardware.md` approved, pins fixed | 3–6 |
| M1 | Firmware bring-up | Wi-Fi via SoftAP, tone plays, face shows, mic level logged | 8–15 |
| M2 | Link + echo | Speech goes to server and plays back | 6–10 |
| M3 | Voice pipeline | EN/PL/UK round trip in code and tests (live run moved to M6) | 10–20 |
| M4 | MCP hub | Device tool + one n8n MCP tool work, risky tool asks to confirm | 10–18 |
| M5 | Web UI + Postgres | Settings, MCP servers, tools, history, retention in UI | 6–12 |
| M6 | Hardening | Abort ≤ 300 ms, 24 h soak, CI green, heap ≥ 40 KB, live latency p50 ≤ 5 s | 8–15 |
| M6.5 | First manual test | Compose stack, forms, flasher and local models built. The owner runs the manual tests | 4–8 |
| M7 | Later | Qdrant memory (built, see [guide](guides/memory.md)), server wake word, public `wss://` | 6–12 |

Total M0–M6: 54–101 h.

## Tasks
### M0
- Repo skeleton, MIT license, README, docs.
- Protocol v1 spec: turn ids, flow control, abort, confirm, error codes, close codes.
- Security doc and data model doc.
- ADRs for key decisions.

### M0.5
- EDA review of wiring: pins, capacitors, power. Update `docs/hardware.md`.

### M1 Firmware bring-up
- ESP-IDF project, partition table without OTA, `board_pins.h`.
- SoftAP provisioning: button gesture, WPA2 + OLED PIN, 5 min timeout, NVS encryption hook (off; decision in docs/security.md).
- OLED faces for all states.
- I2S out: test tone and volume.
- I2S in: mic capture and level log.
- Button with debounce.

### M2 Link + echo
Status (2026-11-16): device link, push-to-talk and echo work on the board, with smooth playback. The 2 dBm radio stalls the link for up to 1.2 s, so the mic and the reply each have a 1.5 s buffer (protocol v1: 48 KB credit). Free heap with the link up: 50.5 KB (largest block 40 KB, minimum 43.5 KB). `wss://` waits for M7 ([ADR 0003](adr/0003-wss-heap.md)): TLS works but leaves 29 KB minimum heap. Button to silence: 95–98 ms from the press event, plus 30–40 ms debounce, so about 135 ms (target ≤ 300 ms). Send stalls up to 1.35 s seen: the 1.5 s buffers still cover them. M2 has no open items.

- Firmware `link`: connect, hello, ping, backoff reconnect.
- Server skeleton: FastAPI, settings, gateway with token auth and session replace.
- Echo mode: server returns captured PCM with `audio.credit` pacing.
- Measure free heap with WS + audio buffers (target ≥ 40 KB).
- Spike: `wss://` with mbedTLS, measure heap. Record result in an ADR.
- Abort flush on the device: measure button → silence.
- Compose file with `server`.

### M3 Voice pipeline
- Probe: Mistral STT and TTS with one EN, PL and UK phrase each. Record language support and output format.
- `providers`: STT, chat (stream), TTS against an OpenAI-compatible endpoint per role.
- Rate limiter per endpoint: token bucket (rate and burst in `.env`). The rate is per API key: divide it by
  the number of server copies that share the key.
- Time limits: connect and read timeout per call, and a hard turn deadline (8 s, the p95 goal). The wait for
  a token, each retry and each `Retry-After` wait count against the deadline. A `Retry-After` longer than
  the time left ends the turn at once.
- Retry on 429 with `Retry-After` or 0.5/1 s backoff (±25% jitter, at most 2 retries), then
  `error {code: rate_limited}`. Retry only before the first token or byte arrives. Never retry a tool call.
  An abort cancels the call and any backoff wait.
- Caps per turn: 4 LLM calls (tool loop) and 20 TTS calls. Log each 429 with role, status, retry count and
  host only: no headers, no error bodies.
- TTS merge: send the first sentence alone, then merge short sentences into one call. 
- Docs example: optional external LiteLLM config with Mistral → Gemini → Ollama/LM Studio fallback.
- Pipeline: VAD, STT, agent, sentence-split TTS streaming, 60 s cap, "continue".
- Family-safe prompt.
- TTS decode + resample to 16 kHz.
- "continue" keyword handling and truncated history turns.
- Error codes to the device (`llm_failed`, `no_speech`, ...); device plays local sounds.
- Test set: 30 phrases × 3 languages; latency report.

### M4 MCP hub
- Device tools over `tool.call`/`tool.result`.
- External MCP client (Streamable HTTP, SSE, stdio).
- n8n MCP Server Trigger example workflow and docs.
- `confirm` flow enforced in the hub.
- Tool safety: namespacing, schema hash re-approval, SSRF checks, secret header allowlist, 4 calls per turn.

### M5 Web UI + storage
- Alembic migrations (per-schema version table, advisory lock, `migrate` service).
- Role and schema setup script per instance.
- Backup script (pg_dump + Qdrant snapshot) and restore test.
- Pages: status, settings, MCP servers, tools, history.
- Admin login: argon2, CSRF, rate limit, audit log, re-auth for dangerous actions.
- Retention job.

### M6 Hardening
- Abort/barge-in timing.
- Reconnect tests, server restart test.
- Unit tests (pytest), firmware build in CI (GitHub Actions).
- 24 h soak script and report ([guide](guides/soak-run.md)).
- Owner tests moved from M3 (2026-11-18): the live latency run ([guide](guides/latency-run.md), p50 ≤ 5 s for EN, PL and UK) and the board test of the device error sounds (#25).

### M6.5 First manual test
Status (2026-12-16): the code and the docs are built and tested without a live run. Start with the [user guide](guides/user-guide.md).
Built: one compose stack (`postgres`, `db-setup`, `migrate`, `firmware`, `server`, and `speaches` and `llm` in the profile `local`), the secret split in three env files, the setup script, the settings, token and tool forms, the trusted proxy setting, the break-glass unlock, local models and the web flasher.

Not verified live. The owner confirms these in the first manual test:
- The local chat model loads in llama.cpp and calls tools with thinking off.
- The web flasher opens and flashes in Chrome or Edge.
- The firmware builds in Docker.
- The resource use matches the budget: 5.3 CPU and 5632 MB with the profile `local`. Without it: 0.8 CPU and 512 MB. The old budget was 1.2 CPU and 1800 MB.

Manual tests of the owner:
- Board test of the confirm flow ([guide](guides/confirm-test.md)).
- Board test of the device error sounds.
- Live latency run ([guide](guides/latency-run.md)).
- Fallback run ([guide](guides/litellm-fallback.md)).
- 24 hour soak ([guide](guides/soak-run.md)).
- Reconnect test.
- Server restart test.
- Abort timing run ([guide](guides/abort-timing.md)).
