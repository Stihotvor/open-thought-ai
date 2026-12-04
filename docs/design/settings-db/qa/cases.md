# QA cases: settings-db (issue #92)

### QA-001 Row values reach the hello frame
- Covers: Success Metric 1
- Type: functional
- Given the settings row has language=pl, volume=30, voice=x and the server starts with a database URL
- When a device connects and receives its hello frame
- Then the hello frame carries language "pl" and volume 30

### QA-002 Row values reach the pipeline
- Covers: Success Metric 1
- Type: functional
- Given the settings row has language=pl, volume=30, voice=x and the server has started
- When the device sends one spoken turn
- Then speech output uses voice "x" and the reply language is "pl"

### QA-003 Confirm texts use the row language
- Covers: Technical Constraint 1, decision step 3
- Type: functional
- Given the row has language=pl and a tool call needs confirmation
- When the device session asks for confirmation
- Then the confirm text is in Polish, the same language as the hello frame

### QA-004 No database URL gives built-in defaults
- Covers: Success Metric 2, Edge Case 1
- Type: functional
- Given no database URL is set and the column defaults are language=en, voice=default from the first migration
- When the server starts and a device connects
- Then the hello frame carries the column default language and volume 50

### QA-005 Default volume is 50, not 60
- Covers: Success Metric 2, Risks
- Type: edge
- Given no database URL and no OTA_VOLUME set
- When a device connects
- Then the hello frame volume is 50

### QA-006 Old env vars are ignored
- Covers: Edge Case 3, D3
- Type: edge
- Given the environment has OTA_LANGUAGE=de, OTA_VOLUME=90, OTA_TTS_VOICE=old and the row has language=pl, volume=30, voice=x
- When the server starts and a device connects
- Then startup succeeds and the hello frame carries pl and 30, not de and 90

### QA-007 Old env vars ignored without database
- Covers: Edge Case 3, Technical Constraint 1
- Type: edge
- Given no database URL and OTA_VOLUME=90
- When a device connects
- Then the hello frame volume is 50

### QA-008 Row change needs a restart
- Covers: Edge Case 5, D2
- Type: edge
- Given the server runs with row volume=30 and the owner then sets volume=70 in the database
- When a new device connects without a restart
- Then the hello frame still carries volume 30

### QA-009 Restart applies the changed row
- Covers: Edge Case 5, D2
- Type: functional
- Given the row was changed from volume=30 to volume=70 while the server ran
- When the server restarts and a device connects
- Then the hello frame carries volume 70

### QA-010 Empty system prompt leaves prompt unchanged
- Covers: Edge Case 6
- Type: edge
- Given the row system_prompt is an empty string
- When the voice chat builds its system prompt
- Then the text equals the generated prompt and holds no "Additional instructions from the owner:" heading

### QA-011 Non-empty system prompt is appended
- Covers: Scope by column, decision step 4
- Type: functional
- Given the row system_prompt is "Always answer in one sentence."
- When the voice chat builds its system prompt
- Then the generated prompt and its safety rules remain, followed by the heading "Additional instructions from the owner:" and that text

### QA-012 System prompt of exactly 2000 characters loads
- Covers: Technical Constraint 6
- Type: edge
- Given the row system_prompt is 2000 characters long
- When the server starts
- Then startup succeeds

### QA-013 System prompt of 2001 characters stops startup
- Covers: Technical Constraint 6
- Type: failure
- Given the row system_prompt is 2001 characters long
- When the server starts
- Then startup stops with an error that names the key system_prompt and does not show the prompt text

### QA-014 Invalid row value stops startup with key name
- Covers: Edge Case 4
- Type: failure
- Given the row holds volume=150, which the code model rejects (database CHECK bypassed in the test)
- When the server starts
- Then startup stops and the error names the key volume

### QA-015 Database down at startup
- Covers: Failure Mode 1
- Type: failure
- Given a database URL is set and the database refuses connections
- When the server starts
- Then startup fails and the error shows the exception class name only, with no URL and no password

### QA-016 Missing settings row
- Covers: Failure Mode 2
- Type: failure
- Given a database URL is set and the settings table has 0 rows
- When the server starts
- Then startup stops with the message "settings row missing"

### QA-017 Server does not silently fall back when database is down
- Covers: Self-answered 1
- Type: failure
- Given a database URL is set and the database is down
- When the server starts
- Then the server does not serve devices with default values

### QA-018 Startup log line holds no prompt text
- Covers: Technical Constraint 8
- Type: security
- Given the row system_prompt is "SECRET-PROMPT-TEXT-123" and a database URL is set
- When the server starts and logs are collected
- Then one INFO line shows source db, updated_at, language and volume, and no log line contains "SECRET-PROMPT-TEXT-123" or the database URL

### QA-019 Log source shows default without database
- Covers: decision step 2
- Type: functional
- Given no database URL is set
- When the server starts
- Then the INFO line shows source "default"

### QA-020 Echo mode reads the row
- Covers: decision step 2
- Type: functional
- Given echo mode is on, a database URL is set and the row has language=pl
- When a device connects
- Then the hello frame carries "pl"

### QA-021 Gateway without lifespan uses defaults
- Covers: decision step 3
- Type: edge
- Given a test client is created without running startup
- When a device connects
- Then the hello frame carries the built-in default language and volume 50

### QA-022 Page shows no moved key under env
- Covers: Success Metric 3
- Type: functional
- Given the admin is logged in
- When the admin opens the settings page
- Then the "env" block lists only "pipeline" and does not list language, volume or tts_voice

### QA-023 Page labels moved keys as db
- Covers: Self-answered 2, decision step 5
- Type: functional
- Given the admin is logged in
- When the admin opens the settings page
- Then language, voice, system_prompt, volume and retention_days show source "db"

### QA-024 Page marks unused keys
- Covers: Scope by column
- Type: functional
- Given the admin is logged in
- When the admin opens the settings page
- Then memory_retention_days and speech_cap_s show "not used yet" and the other five keys do not

### QA-025 Page shows system prompt length only
- Covers: decision step 5, Technical Constraint 8
- Type: security
- Given the row system_prompt is "SECRET-PROMPT-TEXT-123" (22 characters)
- When the admin opens the settings page
- Then the page shows length 22 and not the text

### QA-026 Page shows restart note
- Covers: decision step 5
- Type: functional
- Given the admin is logged in
- When the admin opens the settings page
- Then the page contains "Changes apply after a server restart."

### QA-027 Page not shown to anonymous user
- Covers: Success Metric 3 (negative)
- Type: security
- Given no login session
- When a caller requests the settings page
- Then the caller does not receive the settings values

### QA-028 Retention job unchanged
- Covers: Scope by column (retention_days)
- Type: functional
- Given the row retention_days=7 and a record older than 8 days
- When the retention job runs
- Then the old record is deleted as before

### QA-029 Deploy files drop moved vars
- Covers: Self-answered 3, decision step 6
- Type: functional
- Given the repository deploy files
- When a reader searches the example env file and the compose file for OTA_LANGUAGE, OTA_VOLUME and OTA_TTS_VOICE
- Then there are 0 matches

### QA-030 Docs note about ignored vars
- Covers: Self-answered 3, Risks
- Type: functional
- Given the settings documentation
- When a reader looks for old env vars
- Then a note says the 3 vars are ignored, changes need a restart, and default volume moved from 60 to 50

### QA-031 Gate passes without Docker
- Covers: Success Metric 4, Technical Constraint 7
- Type: performance
- Given no OTA_TEST_DATABASE_URL and no Docker
- When the project gate runs
- Then it passes, integration tests show as skipped, and coverage is at or above the project fail_under value

### QA-032 Integration test on Postgres 16
- Covers: Success Metric 4
- Type: functional
- Given Postgres 16 with the row language=pl, volume=30, voice=x
- When the integration test starts the server and reads the hello frame
- Then the frame carries pl and 30 and the test passes

### QA-033 Repeated restart is stable
- Covers: Edge Case 5 (repeat)
- Type: edge
- Given a row with volume=30
- When the server restarts 3 times in a row
- Then each hello frame carries volume 30 and the row is not modified

### QA-034 App role can only read the row
- Covers: Technical Constraint 4
- Type: security
- Given the server connects as the app role
- When the server starts
- Then the settings read succeeds and the server issues no write to the settings row

### QA-035 Latency tool keeps own voice env
- Covers: Non-Goals (decision)
- Type: edge
- Given OTA_TTS_VOICE=v1 is set for the standalone latency tool
- When the latency tool runs
- Then it uses voice "v1"

### QA-036 Memory and speech cap values do not change behavior
- Covers: Scope by column
- Type: edge
- Given the row speech_cap_s=5 and memory_retention_days=1
- When the server runs a 30 second turn
- Then speech is not cut at 5 seconds
