# QA cases: device error codes (issue #25)

Mode is host-test (firmware/test, no device) or manual-device (ESP32-C3 SuperMini, serial log).

### QA-001 Map no_speech
- Covers: Success Metrics (map test), Technical Constraints 3
- Type: functional
- Mode: host-test
- Given the code string "no_speech"
- When the code-to-sound map runs
- Then it returns the no_speech sound, not the fallback

### QA-002 Map stt_failed
- Covers: Success Metrics (map test)
- Type: functional
- Mode: host-test
- Given the code string "stt_failed"
- When the map runs
- Then it returns the stt_failed sound

### QA-003 Map llm_failed
- Covers: Success Metrics (map test)
- Type: functional
- Mode: host-test
- Given the code string "llm_failed"
- When the map runs
- Then it returns the llm_failed sound

### QA-004 Map rate_limited
- Covers: Success Metrics (map test)
- Type: functional
- Mode: host-test
- Given the code string "rate_limited"
- When the map runs
- Then it returns the rate_limited sound

### QA-005 Map tts_failed
- Covers: Success Metrics (map test)
- Type: functional
- Mode: host-test
- Given the code string "tts_failed"
- When the map runs
- Then it returns the tts_failed sound

### QA-006 Map too_many_turns
- Covers: Success Metrics (map test)
- Type: functional
- Mode: host-test
- Given the code string "too_many_turns"
- When the map runs
- Then it returns the too_many_turns sound

### QA-007 Map tool_timeout
- Covers: Success Metrics (map test)
- Type: functional
- Mode: host-test
- Given the code string "tool_timeout"
- When the map runs
- Then it returns the tool_timeout sound

### QA-008 Map confirm_timeout
- Covers: Success Metrics (map test)
- Type: functional
- Mode: host-test
- Given the code string "confirm_timeout"
- When the map runs
- Then it returns the confirm_timeout sound

### QA-009 Map internal
- Covers: Success Metrics (map test)
- Type: functional
- Mode: host-test
- Given the code string "internal"
- When the map runs
- Then it returns the internal sound

### QA-010 The 9 codes map to 9 different sounds
- Covers: Business Goals (distinct sound per code), Success Metrics (9 distinct clips)
- Type: functional
- Mode: host-test
- Given the 9 code strings from the protocol
- When the map runs for each one
- Then it returns 9 different values, and none is the fallback

### QA-011 Unknown code gets the fallback
- Covers: Edge Cases (unknown code)
- Type: edge
- Mode: host-test
- Given the code string "disk_on_fire" from a newer server
- When the map runs
- Then it returns the fallback sound

### QA-012 Missing code gets the fallback
- Covers: Edge Cases (error without code field)
- Type: edge
- Mode: host-test
- Given a NULL code (the error message has no "code" field)
- When the map runs
- Then it returns the fallback sound and does not crash

### QA-013 Non-string code gets the fallback
- Covers: Edge Cases (code is not a string)
- Type: edge
- Mode: host-test
- Given an error message {"type":"error","turn":3,"code":42}
- When the device parses it
- Then the device treats the code as missing and the sound is the fallback

### QA-014 Code with wrong case or spaces
- Covers: Edge Cases (unknown code), negative case
- Type: edge
- Mode: host-test
- Given the strings "NO_SPEECH", "no_speech " and an empty string ""
- When the map runs for each
- Then each returns the fallback sound

### QA-015 Very long code
- Covers: Edge Cases (code longer than log limit)
- Type: edge
- Mode: host-test
- Given a code string of 300 characters starting with "no_speech"
- When the map runs
- Then it returns the fallback sound and does not crash

### QA-016 Long code is truncated in the log
- Covers: Edge Cases (code longer than log limit)
- Type: edge
- Mode: manual-device
- Given a test server that sends error {turn 2, code of 300 "x" characters}
- When the device receives it
- Then the serial log shows one warning line with the turn, a truncated code and the fallback sound, and the fallback clip plays

### QA-017 Clip files: names, format, length
- Covers: Success Metrics (10 clips, 0.5 s or shorter), Failure Modes (generator changes a clip)
- Type: functional
- Mode: host-test
- Given the sounds folder
- When the clip test runs
- Then exactly 10 files exist (9 codes plus unknown), each has an even byte count and is 16000 bytes or less

### QA-018 Total clip size under 200 KB
- Covers: Success Metrics (flash under 200 KB), Technical Constraints 5
- Type: performance
- Mode: host-test
- Given the 10 clip files
- When the clip test adds their sizes
- Then the total is under 204800 bytes

### QA-019 Odd-size clip is rejected
- Covers: Failure Modes (generator changes a clip), negative case
- Type: failure
- Mode: host-test
- Given a clip file of 9001 bytes (odd)
- When the clip test runs
- Then the test fails

### QA-020 Clip of 8001 samples is rejected by the generator
- Covers: Failure Modes (generator changes a clip), Technical Constraints 5
- Type: failure
- Mode: host-test
- Given a clip of 8001 samples (0.50006 s)
- When the generator checks it
- Then the check fails and no file is written

### QA-021 Generator is repeatable
- Covers: Technical Constraints 4, Failure Modes (generator changes a clip)
- Type: functional
- Mode: host-test
- Given the committed generator script and the committed clip files
- When the script runs twice into a clean folder
- Then both runs give byte-identical files, equal to the committed ones

### QA-022 Missing clip fails the build
- Covers: Failure Modes (clip file missing at build time)
- Type: failure
- Mode: manual-device
- Given the file for tts_failed is deleted from the sounds folder
- When the firmware build runs
- Then the build fails and gives no image

### QA-023 Each code plays its own clip
- Covers: Success Metrics (manual check), Business Goals
- Type: functional
- Mode: manual-device
- Given an idle device at volume 5 and a test server that sends error {turn n, code} during a turn
- When the server sends each of the 9 codes in turn
- Then the user hears 9 different earcons, and each serial log line shows the matching sound

### QA-024 Fallback clip is today's beep
- Covers: Success Metrics (1 fallback clip), Edge Cases (unknown code)
- Type: functional
- Mode: manual-device
- Given a test server that sends code "future_code"
- When the device receives the error
- Then the 330 Hz, 200 ms beep plays and the device goes idle

### QA-025 Each clip is 0.5 s or shorter on the device
- Covers: Success Metrics (0.5 s or shorter)
- Type: performance
- Mode: manual-device
- Given the 9 error codes sent one by one
- When each clip plays and the user times it with the serial log
- Then no clip lasts more than 0.5 s

### QA-026 too_many_turns while listening, no turn
- Covers: Edge Cases (too_many_turns with no turn)
- Type: edge
- Mode: manual-device
- Given the device is listening and has no turn, and the server sends error {code too_many_turns} without a valid turn
- When the device receives it
- Then the too_many_turns clip plays (not the generic beep) and the face goes idle

### QA-027 confirm_timeout during the confirm face
- Covers: Edge Cases (confirm_timeout during confirm face)
- Type: edge
- Mode: manual-device
- Given the device shows the confirm face and the user does not answer
- When the server sends error {code confirm_timeout}
- Then the confirm_timeout clip plays, then the idle face shows

### QA-028 reply.end with reason error plays no second sound
- Covers: Edge Cases (reply.end reason error)
- Type: edge
- Mode: manual-device
- Given the server sent error {turn 4, code llm_failed}, and the clip has played
- When the server then sends reply.end {reason error}
- Then no second sound plays

### QA-029 Error with no valid turn
- Covers: Edge Cases (error with no valid turn)
- Type: edge
- Mode: manual-device
- Given the device is idle and the server sends error {turn 99, code stt_failed} for a turn that does not exist
- When the device receives it
- Then it logs the message, plays nothing, and stays idle

### QA-030 Stale sound is not replayed
- Covers: Decision (reset rule), Edge Cases (error with no valid turn)
- Type: edge
- Mode: manual-device
- Given turn 5 ended with code rate_limited, then turn 6 starts and fails with no error message
- When turn 6 fails
- Then the fallback clip plays, not the rate_limited clip

### QA-031 Volume 0
- Covers: Edge Cases (volume 0)
- Type: edge
- Mode: manual-device
- Given the device volume is 0 and the server sends error {code internal}
- When the device receives it
- Then no sound plays and the face goes idle

### QA-032 Clip follows device volume
- Covers: Technical Constraints 6
- Type: functional
- Mode: manual-device
- Given the same code no_speech is sent at volume 2 and then at volume 8
- When each clip plays
- Then the volume 8 clip is clearly louder than the volume 2 clip

### QA-033 Button press during a clip
- Covers: Edge Cases (button press while a clip plays)
- Type: edge
- Mode: manual-device
- Given the internal clip (0.4 s) plays
- When the user presses the button 0.1 s after the clip starts
- Then the clip finishes, then a new turn starts, and the press is not lost

### QA-034 Repeated button presses during a clip
- Covers: Edge Cases (button press), negative case (repeated action)
- Type: edge
- Mode: manual-device
- Given a clip plays
- When the user presses the button 5 times in 0.3 s
- Then the device does not crash or hang, and it starts a turn after the clip

### QA-035 Two errors in a row
- Covers: Edge Cases (error handling), negative case (repeated action)
- Type: failure
- Mode: manual-device
- Given the server sends error {turn 7, code stt_failed} twice with the same turn
- When the device receives both
- Then the device does not crash and ends idle; the log shows the received error lines

### QA-036 Reply audio in the buffer when the error arrives
- Covers: Failure Modes (reply audio in the player buffer)
- Type: failure
- Mode: manual-device
- Given a reply is playing and the server sends error {code tts_failed}
- When the device receives it
- Then the reply stops, at most one 20 ms frame plays more, and then the tts_failed clip plays

### QA-037 Error without the server or network
- Covers: Business Goals (no dependency on TTS or network)
- Type: failure
- Mode: manual-device
- Given the device receives an error message, then the network link is cut
- When the clip starts after the message
- Then the clip plays fully from flash

### QA-038 Firmware host tests and build pass
- Covers: Success Metrics (host tests and build pass)
- Type: functional
- Mode: host-test
- Given the project at the final commit
- When "make -C firmware/test" and the firmware build run
- Then both finish with exit code 0

### QA-039 Docs updated
- Covers: Technical Constraints 8
- Type: functional
- Mode: host-test
- Given the final docs
- When a reviewer reads the error row in the protocol doc and the Errors bullet in the firmware README
- Then the protocol doc says "a local sound per code", and the README has a table of 10 sounds and the manual check steps

### QA-040 Flash use of the app
- Covers: Success Metrics (flash added under 200 KB), Technical Constraints 1
- Type: performance
- Mode: manual-device
- Given the app image size before this change is 0.94 MB
- When the image is built after this change
- Then the image is less than 200 KB larger and fits the 0x3F0000 partition
