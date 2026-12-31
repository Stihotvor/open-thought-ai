# Security

Threat model: a home LAN with guests and IoT devices, family members including children, and external MCP tools that may return attacker-controlled text.

## Device and provisioning
- Provisioning AP starts only after a 5 s button hold, runs at most 5 minutes, then stops.
- AP is WPA2 with a per-device password shown on the OLED. The form also needs a per-boot PIN shown on the OLED.
- AP password: 12 random characters, new on each AP start and never stored, not derived from the MAC (the MAC is public in every beacon). PIN: 6 digits, new on each AP start, compared in constant time. 5 wrong PINs stop the AP. Form body ≤ 1 KB, one AP client. Leaving setup (save, timeout, PIN failures) reboots the device.
- The form shows no saved values. After a wrong PIN or a field error, it shows again only what the user typed for the Wi-Fi name and the server URL. Joining the open network that copies the home SSID is blocked: with a saved password the station accepts only WPA2 or better. Logs never print the token, the Wi-Fi password, the AP password or the PIN.
- The token is never shown again after it is saved.
- NVS encryption: OFF in M1 and M2 (owner decision via the architect, 2026-11-15: a dev board, and no irreversible eFuse burn without owner approval). The Wi-Fi password and the device token are in plain NVS. Anyone with USB access can read them with `esptool read_flash`. Mitigation: "regenerate token" in the UI, then reprovision. The `nvs_keys` partition is reserved for it.
- Release gate: before any non-dev use, decide HMAC-based NVS encryption (eFuse key burn), flash encryption and USB-JTAG disable together, and document the residual risk.
- Erase the flash (`idf.py erase-flash`) before the first flash of this firmware and before you flash other firmware on a shared dev board: other firmware can read our NVS.
- The web flasher (`/flasher`) writes the firmware over USB from the browser. It does not use the network to the device. Tick "Erase first" and choose "Erase device" for the first flash. The saved Wi-Fi password and token are in plain NVS, so other firmware can read them.
- No OTA. The device runs only what was flashed by USB.

## Transport
- MVP: LAN only. Compose binds ports to the LAN interface, never `0.0.0.0` on a public host.
- `ws://` exposes the token and voice audio on the LAN. Accepted for the MVP. `wss://` (with a RAM spike test in M2) is required before any non-LAN use.
  - Known effect (M2 review): a LAN attacker who sniffs the token can connect as the device. The server then replaces the real session with close 4000, and the device stops until it is set up again. A forged close frame can do the same without the token. `wss://` with server certificate checks closes both gaps.
- Device input limits (M2): the device refuses JSON deeper than 4 levels before it parses, text frames over 1 KB, and messages with a bad turn id. It echoes a tool call id only when it needs no JSON escape. It logs server strings cut to 32 characters.
- Token: ≥ 32 random bytes, hash stored on the server. "Regenerate token" on the Device page needs a re-auth. The new token shows once and is never stored or logged. The server stores only its hash, in the same transaction as the audit row. The live device socket closes. Then reprovision by the button gesture.
- Auth failures throttled per IP (5 per minute) and logged.
- Limits: text frame 1 KB, audio frame 3.2 KB, 30 s audio per turn, 5 s pre-auth and hello deadlines.

## Web UI
- Admin password stored as an argon2id hash in `.env` (`OTA_ADMIN_PASSWORD_HASH`, made by `ota-admin-hash`). The server refuses to start with the web on and no valid hash.
- Login rate limit and lockout: 5 failures per client IP in 5 minutes lock that IP for 15 minutes. 20 failures in 15 minutes lock all logins for 15 minutes. State is in memory and resets on restart.
- Trusted proxies: `OTA_WEB_TRUSTED_PROXIES` lists proxy IPs or ranges. The default is empty. The server reads `X-Forwarded-For`, the scheme and the host only when the TCP peer is in the list. It takes the right-most address that is not trusted. The allowlist, the throttle, the cookie `Secure` flag and the Origin check use that address. A bad entry stops the start.
- Gateway address: the setup script puts the Docker gateway `172.29.77.1` in `OTA_WEB_ALLOWED_CLIENTS`. With standard Docker, a remote LAN client keeps its own address and cannot reach the admin pages. With rootless Docker or Docker Desktop, every client can look like the gateway. Then the admin pages are open to the LAN with only the password over plain http. Publish the port on `127.0.0.1` or put a TLS proxy in front and set `OTA_WEB_TRUSTED_PROXIES`.
- Global login lock: `OTA_WEB_LOGIN_GLOBAL_LIMIT` sets the failures in 15 minutes that lock all logins. The default is 20. The value 0 turns the global lock off.
- Break-glass unlock: `docker compose exec server ota-admin-unlock` writes a file in a private memory directory (`/run/ota`). The next login attempt clears the locks and deletes the file. There is no route and no listener. Only someone with Docker access can do it. The server writes the audit event `admin_unlocked`. This one event does not block the unlock when the audit insert fails.
- Session in memory, 256-bit id. Cookie `HttpOnly`, `SameSite=Strict`, `Secure` when `OTA_WEB_COOKIE_SECURE=true`. Idle 30 minutes, absolute 8 hours. A new id on login and on re-auth.
- CSRF token on every state-changing route, plus `Origin` check. The login form uses a double-submit cookie.
- Jinja autoescape on, no `|safe`. CSP and security headers (`form-action 'self'`). `Referrer-Policy` is `same-origin`: with `no-referrer` a browser sends `Origin: null` on a form post, and the Origin check refuses every login.
- Re-enter the password for dangerous actions (`require_recent_auth`, valid 5 minutes). Today this covers regenerate token, delete stale tool, forget everything and every form of the MCP server pages.
- Write routes: the settings form, regenerate token, delete stale tool, forget everything and the MCP server forms. Each needs a session, a CSRF token and a matching `Origin`. A test fails when a write route lacks CSRF. Each write and its audit row share one transaction. When the audit insert fails, the write rolls back and the page answers 503.
- Audit log table `admin_audit` for login, logout, lockout, re-auth, CSRF rejections, `settings_changed`, `token_regenerated`, `tool_deleted`, `admin_unlocked`, `history_deleted`, `mcp_server_added`, `mcp_server_changed`, `mcp_server_deleted` and `mcp_tools_changed`. The detail holds fixed keys only (changed column names, tool id, number of deleted conversations, MCP server name, allowed tool names; `!` marks a tool that runs without a yes), never a URL, a header or a setting value. Without a database, login events go to the server log. Write forms fail closed when the audit insert fails. Failed logins, failed re-auths and per-address lockouts get at most 20 rows each per 15 minutes. The server counts the rest and writes one summary row with the count, so a flood cannot fill the table and stays visible.
- Flasher page: `/flasher` needs a login and has its own CSP (`default-src 'none'`, `script-src 'self'`, `style-src 'self'`, `connect-src 'self'`). `/firmware/<name>` serves only `manifest.json` and `merged.bin` after login. The vendored flasher script needs no `unsafe-inline` in Chrome and Edge. Its log console may lose some styling. We have not run it in a real browser.
- The peer allowlist from #35 stays the first check.

## MCP hub and tools
- Remote MCP servers can be managed on the web page. The rows are in `mcp_server` and `tool`. The rules of the servers file apply to them too: names, URLs, secret names, address check and pins.
  - The page takes no `stdio` server: a command from a web form would run on the server host.
  - The page takes the name of a secret, never its value. It shows the host of a URL, not the path, because a webhook path can be a secret.
  - "Check tools" connects with the policy of the hub, only to checked addresses, lists the tools and calls none. The admin allows a tool by the pin of the text that the page showed.
  - A new URL removes the allowed tools of the server.
  - Changes apply after a restart. A server that you turn off or remove keeps running until then.
- New tools start `enabled=false`, `confirm=true`. Tools are namespaced `<server>__<tool>`.
- Device tool schemas are fixed in the server. The device cannot declare tools.
- Each MCP tool is pinned by a SHA-256 hash in the `tools` map of the servers file (example: `docs/examples/mcp/servers.json`). The map is tool name to `"sha256:<64 hex>"`. A tool with a missing or different hash is not admitted. The server then logs the tool name and the current hash at WARNING.
  - To approve a tool, check its description and schema. Then copy the hash from the WARNING log into `tools` and restart the server.
- A tool with a description over 1 000 chars, or an input schema over 4 000 chars of canonical JSON, is not admitted.
- Tool args and results are validated against the JSON Schema. Results are wrapped as untrusted data.
- At most 4 tool calls per turn.
- Confirmation is enforced by the hub, bound to the tool name, args and turn, single use. The rules and the fixed texts are in [protocol](protocol.md#confirm-flow-risky-tools).
  - Every MCP tool needs a spoken yes by default.
  - `no_confirm` in a servers file entry is an optional list of bare tool names. Each name must be a key of `tools`. An unknown name rejects the entry. The default is empty, so all MCP tools of the entry confirm. Add only read-only tools, for example `"no_confirm": ["get_current_time"]`.
  - Device tools: `set_volume` needs a spoken yes. `set_face` and `get_status` do not.
  - The yes match is exact and has no LLM. The LLM cannot answer for the user.
  - Accepted risk: anyone in earshot can say "yes".
- SSRF: MCP URLs only `http`/`https`. The hub resolves DNS and checks the IP on connect and on each reconnect. It blocks loopback, link-local, private, metadata and other non-public addresses and compose service names, except hosts on an explicit allowlist (for example the n8n host).
  - The allowlist is `OTA_MCP_ALLOWED_HOSTS`. It is a comma-separated list of hosts. The default is empty.
  - `http` is allowed only to a loopback host or an allowlisted host. Other hosts must use `https`.
  - No redirects. A redirect makes the connect or the call fail.
  - DNS rebinding: the HTTP client connects only to the addresses that passed the check, and does not look the name up again. TLS still checks the certificate against the name in the URL. An allowlisted host has no IP check, so its name must come from a DNS you trust.
  - The rules are in `server/src/ota_server/mcp/ssrf.py`. Code that saves an MCP server must call `check_url` from there.
- Secret headers reference only `MCP_SECRET_*` env names, each bound to one host. The `headers` map in the servers file is header name to env name, for example `"Authorization": "MCP_SECRET_N8N"`. The file never holds the secret value.
  - One `MCP_SECRET_*` name is in one entry only. A second entry with the same name is rejected.
  - If the variable is not set, the server is denied. Other servers still start.
  - A stdio entry with a secret-like `env` key or a `MCP_SECRET_` value is rejected.
- The source name `device` is reserved. A servers file entry with that name is rejected.
- Raw error bodies from MCP servers are not shown in the UI.

## Models and data
- Model keys and base URLs are in `.env` only, never in logs or the UI. Use a key per role with the least scope the provider allows.
- A key is bound to the base URL of its role. A role with its own base URL needs its own key, or the server does not start. Base URLs with embedded credentials are rejected.
- A model endpoint that carries a key must use `https://`, unless it is on loopback. `OTA_ALLOW_INSECURE_MODEL_ENDPOINT=1` allows `http://` to a private LAN IP only. The server then logs a warning at startup.
- Base URLs are never editable in the web UI. If that changes, apply the same re-auth and IP checks as for MCP URLs.
- Child processes (stdio MCP servers) get a clean environment with only the variables they declare, never the model keys or `MCP_SECRET_*`.
- No settings export, debug or `/env` endpoint shows model keys or base URLs.
- With the optional external LiteLLM: the server uses a virtual key with a rate limit, limited to the model routes it needs. Never give it the master key.
- No moderation layer (owner decision, 2026-11-26): the server does not moderate text. It relies on the safety filters of the model gateway or provider in front of chat, STT and TTS. Check that your gateway has them on before you give the device to a child. The server cannot show that they work.
- The system prompt refuses violence, weapons, self-harm, drugs and crime, and forbids asking for personal data and giving medicine doses. With no moderation layer, the prompt and the gateway filters are the only controls.
- Accepted risk: a reply with medicine doses or a request for personal data can pass when a user talks the model past its prompt.
- Owner decision (2026-11-14): the MVP is not for children. No LLM judge: the system prompt, the gateway filters and a safe chat model are the controls.
- Chat memory: the last `OTA_HISTORY_TURNS` turns (default 15) of one device connection, in server memory only. A reconnect or a restart clears it. It keeps only the reply chunks the device played in full, and the tool calls of the turn with a fixed result word (`ok` or an error code). The text that a tool returned is never kept. At most 8 000 characters of it go to the chat provider with every turn (the newest turns first).
- The history in Postgres holds the names of the tools that a turn called, with a fixed result word. It never holds the arguments or the text that a tool returned.
- Residual risk: a slow jailbreak over several harmless-looking turns can steer later replies. The system prompt applies to every turn. Gateway filters may check each call alone.
- Long-term memory (off without `OTA_QDRANT_URL`) is written only from user turns, never from replies or tool output. The chat model is told to leave out passwords, PINs and bank details, but nothing enforces it. All speakers share one memory: a guest can hear and add facts.
- What the user says goes to the chat provider a second time (to find facts), and each question goes to the embeddings provider. Facts are stored as plain text in Qdrant. The Qdrant URL and key follow the rules of the model endpoints. Facts are never logged.
- Data that leaves the LAN: with a cloud provider (the default is the Mistral API), the voice audio, transcripts, replies and memory facts in the prompt go to that provider. Free tiers may keep this data or train on it. For a child-use device, prefer local providers (Parakeet STT and Piper TTS, see research/m3-audio-probe.md). The web UI shows which provider each role uses.
- Logs never contain the token, `Authorization`, secret header values, model keys, or provider error bodies. Transcripts are logged only at DEBUG.
- `.env`, `.env.migrate` and `.env.setup` are mode 600 and git-ignored. The server gets only `.env` (the app database role). The owner and admin URLs never reach it. The local model services run on a fixed private subnet with plain `http`, and the insecure flag allows it.
- `.env` is mode 600 and git-ignored. CI runs a secret scan. `.env.example` has placeholders only.
- Security events are logged: auth failures, session replacements, admin changes, tool calls, confirmations.
