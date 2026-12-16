# QA cases: first manual test

Source: requirements.md, decision.md. Kind: pytest (automatic) or manual (owner, live or hardware).

### QA-001 Setup writes three env files
- Covers: Scope 1, D1
- Type: functional
- Kind: pytest
- Given an empty output folder
- When the setup script runs without options
- Then three files exist (.env, .env.migrate, .env.setup), each with mode 0600, and each holds generated secrets of at least 32 characters

### QA-002 Setup refuses to overwrite
- Covers: Edge Case ".env exists"
- Type: failure
- Kind: pytest
- Given a folder with an .env file that holds the text "KEEP=1"
- When the setup script runs without --force
- Then the script exits with an error and the .env file still holds "KEEP=1"

### QA-003 Setup overwrites with --force
- Covers: Edge Case ".env exists"
- Type: edge
- Kind: pytest
- Given a folder with an .env file that holds "KEEP=1"
- When the setup script runs with --force
- Then the .env file no longer holds "KEEP=1" and has mode 0600

### QA-004 Setup prints only the token and the password
- Covers: Self-answered (print once), D1
- Type: security
- Kind: pytest
- Given an empty output folder
- When the setup script runs and its stdout is captured
- Then stdout shows the device token and the admin password once, and shows none of the three database passwords

### QA-005 Server env has no owner or admin URL
- Covers: Constraint 1, D1, D2
- Type: security
- Kind: pytest
- Given the generated .env file
- When the test reads all keys of .env
- Then no key holds the owner URL or the admin URL, and the app URL uses the DML role

### QA-006 Setup defaults for local models
- Covers: Scope 2, D7
- Type: functional
- Kind: pytest
- Given an empty output folder
- When the setup script runs
- Then .env holds OTA_PIPELINE=voice, COMPOSE_PROFILES=local, OTA_TURN_DEADLINE_S=30, and model addresses 172.29.77.10 and 172.29.77.11

### QA-007 Compose config is valid on a clean checkout
- Covers: Success Metric 1, review amendment 6
- Type: functional
- Kind: pytest
- Given a clean checkout with no .env files
- When the test runs "docker compose config"
- Then the command exits with code 0

### QA-008 Every service keeps hardening and limits
- Covers: Constraint 1, D2
- Type: security
- Kind: pytest
- Given compose.yaml with services postgres, db-setup, migrate, firmware, server, speaches, llm
- When the lint test reads each service
- Then each service has read_only true, cap_drop ALL, no-new-privileges, a CPU limit, a memory limit and pids_limit

### QA-009 Postgres publishes no port and server has no owner URL
- Covers: Constraint 1, D2
- Type: security
- Kind: pytest
- Given compose.yaml
- When the lint test reads the postgres and server entries
- Then postgres has no published port and the server env_file list holds neither .env.migrate nor .env.setup

### QA-010 Llama server has a context limit
- Covers: Review amendment 16
- Type: edge
- Kind: pytest
- Given the llm service command in compose.yaml
- When the lint test reads the command
- Then it holds "-c 8192" and "--parallel 1"

### QA-011 Full stack starts with one command
- Covers: Business Goal 1
- Type: functional
- Kind: manual (owner)
- Given a fresh checkout, the setup script run once, and network access
- When the owner runs "docker compose up"
- Then postgres, db-setup, migrate, firmware, server, speaches and llm reach healthy or completed state and the login page answers on the configured port

### QA-012 Local models fit the budget
- Covers: Success Metric (budget), Failure Mode "exceed 1.8 GB"
- Type: performance
- Kind: manual (owner)
- Given the stack runs with local models on the 4-core, 6 GB host
- When the owner runs "docker stats" for 5 minutes during one voice turn
- Then the total memory stays below 5.6 GB and the owner records the numbers in the report

### QA-013 Model download fails
- Covers: Edge Case "model download fails"
- Type: failure
- Kind: manual (owner)
- Given the host has no network and no cached model
- When the owner runs "docker compose up"
- Then the llm service stays unhealthy, the server still starts, and a voice turn ends with an error code

### QA-014 Firmware build fails
- Covers: Edge Case "firmware build fails"
- Type: failure
- Kind: manual (owner)
- Given a firmware source file with a deliberate syntax error
- When the owner runs "docker compose up"
- Then the server does not start and the user guide step to skip the build works

### QA-015 Settings form saves valid values
- Covers: D5 settings
- Type: functional
- Kind: pytest
- Given a logged-in session with a valid CSRF token and a database
- When the client posts language "pl", volume 40, retention_days 90, speech_cap_s 60
- Then the answer is 303 to the settings page, the stored row holds these values, and one audit row "settings_changed" exists listing only the key names

### QA-016 Settings form rejects bad values
- Covers: D5, amendment 12
- Type: edge
- Kind: pytest
- Given a logged-in session with a valid CSRF token
- When the client posts volume 101, then retention_days 0, then speech_cap_s 4, then language "de", then a system_prompt of 2001 characters
- Then each post is rejected with a validation error and no row changes and no audit row is written

### QA-017 Write without CSRF token
- Covers: Constraint 3
- Type: security
- Kind: pytest
- Given a logged-in session
- When the client posts to the settings form with no CSRF token
- Then the answer is 403 and no data changes

### QA-018 Write with wrong CSRF token
- Covers: Constraint 3
- Type: security
- Kind: pytest
- Given a logged-in session
- When the client posts with the CSRF token "abc123" that does not match the session
- Then the answer is 403 and no data changes

### QA-019 Write from a foreign origin
- Covers: Constraint 3, amendment 11
- Type: security
- Kind: pytest
- Given a logged-in session and a valid CSRF token
- When the client posts with the header Origin "https://evil.example"
- Then the answer is 403 and no data changes

### QA-020 Write without a session
- Covers: Constraint 3
- Type: security
- Kind: pytest
- Given no login cookie
- When the client posts to the settings form
- Then the client is redirected to login (or gets 401) and no data changes

### QA-021 Route list test
- Covers: Constraint 3, D4, amendment 4
- Type: security
- Kind: pytest
- Given the full route table of the app
- When the test lists every POST, PUT, PATCH and DELETE route
- Then every route requires CSRF, and the token regeneration and stale tool deletion routes also require recent re-auth

### QA-022 Audit failure rolls back the settings change
- Covers: Constraint 3, Edge Case "audit insert fails", amendment 13
- Type: failure
- Kind: pytest
- Given a Postgres 16 database and an audit insert forced to fail
- When the client posts a valid settings change (volume 55)
- Then the answer is 503, the stored volume is unchanged, and no value appears in the logs

### QA-023 Audit failure rolls back token and tool changes
- Covers: Constraint 3, amendment 13
- Type: failure
- Kind: pytest
- Given a Postgres 16 database, a stored token hash H1, a stale tool, and an audit insert forced to fail
- When the client regenerates the token, then deletes the stale tool
- Then both answers are 503, the token hash is still H1 and the tool row still exists

### QA-024 Database down on write
- Covers: Edge Case "database is down"
- Type: failure
- Kind: pytest
- Given the database is unreachable
- When the client posts a valid settings change, and then opens a read page
- Then the write answers 503 with a fixed text and the read page answers as before

### QA-025 Regenerate token needs re-auth
- Covers: D5, Constraint 3
- Type: security
- Kind: pytest
- Given a logged-in session older than the re-auth window
- When the client posts the token regeneration
- Then the client is sent to the password prompt and the token hash does not change

### QA-026 Regenerate token shows plaintext once
- Covers: Edge Case "token is regenerated", D5
- Type: functional
- Kind: pytest
- Given a fresh re-auth and a valid CSRF token
- When the client regenerates the token
- Then the page shows one URL-safe token of 43 characters, the response has Cache-Control no-store, the database holds only the 64-hex hash, one audit row "token_regenerated" exists, and the token appears in no log line

### QA-027 Token plaintext is not shown again
- Covers: Edge Case "token is regenerated"
- Type: edge
- Kind: pytest
- Given the token was just regenerated
- When the client reloads the device page with a GET
- Then the plaintext is absent from the page

### QA-028 Old token refused, new token accepted
- Covers: D5 token holder
- Type: functional
- Kind: pytest
- Given a device socket connected with token T1
- When the token is regenerated to T2
- Then the live socket closes with a normal close, a new connect with T1 is refused, and a connect with T2 is accepted

### QA-029 Regenerate token without a database
- Covers: D5
- Type: failure
- Kind: pytest
- Given the server runs without a database
- When the client posts the token regeneration
- Then the answer is 503

### QA-030 Repeated regeneration
- Covers: repeated action
- Type: edge
- Kind: pytest
- Given a fresh re-auth
- When the client posts the token regeneration twice in a row
- Then two different tokens are issued, only the second works, and two audit rows exist

### QA-031 Delete stale tool
- Covers: D5, amendment 3
- Type: functional
- Kind: pytest
- Given a tool seen 31 days ago, not live, and a fresh re-auth
- When the client posts the delete for its UUID
- Then the tool row is gone, the answer is 303, and one audit row "tool_deleted" holds the tool id

### QA-032 Delete recent tool
- Covers: D5
- Type: edge
- Kind: pytest
- Given a tool seen 29 days ago
- When the client posts the delete
- Then the answer is 404, the row remains and no audit row is written

### QA-033 Delete live tool
- Covers: amendment 3
- Type: edge
- Kind: pytest
- Given a stale-looking tool that the registry reports as live
- When the client posts the delete
- Then the answer is 409 and the row remains

### QA-034 Delete device server row and bad id
- Covers: amendment 3
- Type: failure
- Kind: pytest
- Given a tool that belongs to the device server and the id "not-a-uuid"
- When the client posts the delete for each
- Then the device tool answers 404 and remains, and the bad id answers 404 or 422 with no database error shown

### QA-035 Forged forwarded header from an untrusted peer
- Covers: Constraint 4, D6
- Type: security
- Kind: pytest
- Given OTA_WEB_TRUSTED_PROXIES is empty and the TCP peer is 203.0.113.9
- When the client sends X-Forwarded-For "10.0.0.5"
- Then the effective client IP is 203.0.113.9 and the allowlist and throttle use that address

### QA-036 Forwarded header from a trusted peer
- Covers: Constraint 4, amendment 9
- Type: functional
- Kind: pytest
- Given OTA_WEB_TRUSTED_PROXIES is "172.29.77.2" and the peer is 172.29.77.2
- When the client sends X-Forwarded-For "198.51.100.7, 172.29.77.2"
- Then the effective client IP is 198.51.100.7 (right-most untrusted entry) and the throttle keys on it

### QA-037 Bad forwarded header and CIDR
- Covers: amendment 9
- Type: edge
- Kind: pytest
- Given OTA_WEB_TRUSTED_PROXIES is "172.29.77.0/24, fd00::/8"
- When a trusted peer sends X-Forwarded-For that is empty, then "garbage", then lists only trusted addresses
- Then each case falls back to the TCP peer address

### QA-038 Bad trusted proxy value stops startup
- Covers: D6
- Type: failure
- Kind: pytest
- Given OTA_WEB_TRUSTED_PROXIES is "999.1.1.1"
- When the server loads its configuration
- Then startup stops with a clear error

### QA-039 Secure cookie behind a TLS proxy
- Covers: amendment 9
- Type: functional
- Kind: pytest
- Given a trusted proxy that sends X-Forwarded-Proto "https"
- When the client logs in
- Then the session cookie has the Secure flag

### QA-040 Global login lock
- Covers: D6 (#100)
- Type: functional
- Kind: pytest
- Given OTA_WEB_LOGIN_GLOBAL_LIMIT is 20
- When 21 wrong passwords come from 21 different IPs
- Then the 22nd login, with the right password, is refused as locked

### QA-041 Global lock off
- Covers: D6
- Type: edge
- Kind: pytest
- Given OTA_WEB_LOGIN_GLOBAL_LIMIT is 0
- When 50 wrong passwords come from 50 IPs and then the right password is sent
- Then the login succeeds

### QA-042 Break-glass unlock clears the lock
- Covers: Constraint 5, D6
- Type: functional
- Kind: pytest
- Given a global lock holds and the unlock file exists in the run folder
- When the client sends a login attempt
- Then the file is removed, the lock state is cleared, one audit row "admin_unlocked" with the client IP exists, and the next correct login succeeds

### QA-043 Unlock file without a lock
- Covers: Constraint 5
- Type: negative
- Kind: pytest
- Given no lock holds and an unlock file exists
- When the client sends a wrong password
- Then the file is not consumed by that attempt and the wrong password is refused

### QA-044 Unlock works when the audit fails
- Covers: D6 (fail-open for this event)
- Type: failure
- Kind: pytest
- Given a lock, an unlock file, and an audit insert forced to fail
- When the client sends a login attempt
- Then the lock is cleared and no error is shown

### QA-045 No network route for unlock
- Covers: Constraint 5
- Type: security
- Kind: pytest
- Given the full route table
- When the test searches for a path or name that contains "unlock"
- Then no route exists

### QA-046 Unlock command in the live stack
- Covers: Constraint 5
- Type: functional
- Kind: manual (owner)
- Given the owner caused a lock with 20 wrong logins on the live stack
- When the owner runs "docker compose exec server ota-admin-unlock" and then logs in
- Then the login succeeds and the audit view shows "admin_unlocked"

### QA-047 Local config uses the default voice per language
- Covers: D7
- Type: functional
- Kind: pytest
- Given an empty voice setting and OTA_TTS_VOICE_PL set to "pl-test-voice"
- When a turn runs in language "pl"
- Then the speech request uses "pl-test-voice", and a set voice setting "custom-1" wins over it

### QA-048 Turn deadline setting
- Covers: Failure Mode "slower than 8 s"
- Type: edge
- Kind: pytest
- Given OTA_TURN_DEADLINE_S is unset, then set to 30
- When the server loads its configuration
- Then the deadline is 8 seconds, then 30 seconds

### QA-049 Tool call round trip with a fake chat endpoint
- Covers: amendment 18
- Type: functional
- Kind: pytest
- Given a fake chat endpoint that returns one tool call for a known tool
- When a turn runs
- Then the tool runs once and its result goes back to the chat endpoint

### QA-050 Local model answers a real turn
- Covers: Constraint 10, amendment 19
- Type: functional
- Kind: manual (owner)
- Given the stack runs and the owner speaks "What time is it?" to the board
- When the turn ends
- Then the board plays an answer, or the owner records that Nanbeige4.3 fails to load and applies the Qwen fallback

### QA-051 Local turn latency
- Covers: Failure Mode (turn deadline), Success Metric p50
- Type: performance
- Kind: manual (owner)
- Given the local stack and OTA_TURN_DEADLINE_S 30
- When the owner runs 20 voice turns
- Then no turn hits the 30 s deadline and the owner records p50 and p95 (the 5 s p50 goal applies to cloud only)

### QA-052 Flasher page needs login
- Covers: Scope 4, D8
- Type: security
- Kind: pytest
- Given no login cookie
- When the client requests the flasher page and the manifest file
- Then both are refused (redirect to login or 401)

### QA-053 Flasher page CSP
- Covers: Constraint 2, D8
- Type: security
- Kind: pytest
- Given a logged-in session
- When the client requests the flasher page
- Then the CSP has script-src 'self' and connect-src 'self', has no 'unsafe-inline', and no other page gets script-src 'self'

### QA-054 Flasher page has no inline code
- Covers: Constraint 2
- Type: security
- Kind: pytest
- Given the flasher page HTML and the vendored script
- When the test scans for inline script, inline style and CDN links
- Then none are found

### QA-055 Firmware file serving allowlist
- Covers: D8
- Type: security
- Kind: pytest
- Given a logged-in session
- When the client requests manifest.json, merged.bin, "../../etc/passwd", and "other.bin"
- Then the first two answer 200 and the last two answer 404

### QA-056 Flasher page text
- Covers: Constraint 6, D8
- Type: functional
- Kind: pytest
- Given a logged-in session
- When the client requests the flasher page
- Then the page says update is by USB only, names Chrome or Edge, and warns that NVS is plain text

### QA-057 Web Serial missing
- Covers: Edge Case "Web Serial is missing"
- Type: edge
- Kind: manual (owner)
- Given a Firefox browser, or Chrome on a plain http LAN address
- When the owner opens the flasher page
- Then the page shows a clear message and the USB fallback steps

### QA-058 Flash a real board
- Covers: Business Goal 2, Constraint 6
- Type: functional
- Kind: manual (owner, hardware)
- Given an ESP32-C3 board on USB and Chrome on https or localhost
- When the owner clicks install with "erase first" checked
- Then the flash completes and the board boots into SoftAP setup

### QA-059 Manifest content
- Covers: D8
- Type: functional
- Kind: pytest
- Given a sample flasher_args file with a bootloader, a partition table and an app
- When the manifest tool runs
- Then manifest.json has chip family ESP32-C3, one part at offset 0, and new_install_prompt_erase set

### QA-060 Strict CSP stays on other pages
- Covers: Constraint 2
- Type: security
- Kind: pytest
- Given a logged-in session
- When the client requests the settings page and the login page
- Then the CSP has no script-src 'self' relaxation and no 'unsafe-inline'

### QA-061 Migration 0006 allows new events
- Covers: D3
- Type: functional
- Kind: pytest
- Given a Postgres 16 database at migration 0005
- When migration 0006 runs and the test inserts audit events "settings_changed", "token_regenerated", "tool_deleted", "admin_unlocked", "audit_purge"
- Then all inserts succeed and an unknown event "bogus" fails

### QA-062 Token hash column check
- Covers: D3
- Type: edge
- Kind: pytest
- Given migration 0006 applied
- When the test writes the token hash "ZZ" and then 64 lowercase hex characters
- Then the first write fails the check and the second succeeds

### QA-063 Audit grants hold
- Covers: D3, amendment 5
- Type: security
- Kind: pytest
- Given migration 0006 applied and the database setup run twice
- When the app role inserts, selects, updates and deletes on the audit table
- Then insert and select succeed, update and delete fail, also after the second setup run

### QA-064 Downgrade guard
- Covers: D3, amendment 5
- Type: failure
- Kind: pytest
- Given audit rows with event "token_regenerated" exist
- When the downgrade of 0006 runs
- Then it refuses and the rows stay

### QA-065 Settings edit shows restart banner
- Covers: Risks (restart)
- Type: functional
- Kind: pytest
- Given the server loaded settings at startup
- When a settings change is saved
- Then the settings page shows "restart needed", and after a token regeneration alone the banner does not appear

### QA-066 Gate and integration tests pass
- Covers: Success Metric 2
- Type: functional
- Kind: pytest
- Given the branch and the postgres-test service running
- When the owner runs the gate script and the integration tests
- Then ruff, format, mypy, bandit, pylint and all tests pass

### QA-067 User guide matches the stack
- Covers: Scope 5, Constraint 8
- Type: functional
- Kind: manual (owner)
- Given the user guide as the only instruction
- When the owner follows install, first login, flashing and the cloud switch
- Then each step works without outside help and the guide names the Nanbeige check and the Qwen fallback

### QA-068 Soak, reconnect and restart
- Covers: Business Goal 3
- Type: performance
- Kind: manual (owner, hardware)
- Given the board is connected to the local stack
- When the owner runs 1 hour of turns, drops Wi-Fi once, and restarts the server once
- Then the board reconnects each time within 60 seconds and no turn is lost without an error code
