# QA cases: logging setup (issue #85)

### QA-001 Default text line on stderr
- Covers: Technical Constraints (default text line, stderr, defaults INFO and text); T1
- Type: functional
- Given `OTA_LOG_LEVEL` and `OTA_LOG_FORMAT` are unset
- When the server starts with stdout and stderr captured separately
- Then every server and uvicorn log line is on stderr as time, level, logger name, message (for example `2026-12-22 10:00:00,123 INFO uvicorn.error ...`) and 0 log lines are on stdout

### QA-002 Level in any case, with library floors
- Covers: Technical Constraints (level values, library floors); T1
- Type: functional
- Given `OTA_LOG_LEVEL=dEbUg`
- When our logger, a library logger, `httpx`, `httpcore` and `mcp` each write one DEBUG, one INFO and one WARNING line
- Then our logger shows 3 lines, the library logger shows INFO and WARNING only, and `httpx`, `httpcore` and `mcp` show WARNING only

### QA-003 ERROR level filters lower records
- Covers: Technical Constraints (level applies to our loggers); T1
- Type: edge
- Given `OTA_LOG_LEVEL=ERROR`
- When our logger writes `w1` at WARNING and `e1` at ERROR
- Then stderr holds `e1` and does not hold `w1`

### QA-004 All records parse as JSON
- Covers: Success Metric "100 % of records parse as JSON"; Edge Case "newline, quote, non-ASCII"; T1
- Type: functional
- Given `OTA_LOG_FORMAT=json`
- When our logger and the uvicorn loggers write 50 records that include `line1\nline2`, `say "hi"` and `Привіт 世界`
- Then 50 of 50 stderr lines (100 %) parse as JSON with `ts` (UTC, milliseconds), `level`, `logger`, `msg`, and our messages keep both lines and the exact characters

### QA-005 Traceback stays in one JSON record without the message
- Covers: Edge Case "record with a traceback"; Technical Constraints (no exception message); T1
- Type: security
- Given `OTA_LOG_FORMAT=json` and an error `RuntimeError("sk-SECRET-1")` caused by `ValueError("sk-SECRET-2")`
- When a logger records it with its traceback
- Then stderr holds 1 JSON line whose `exc` names both error types and the code lines, and holds 0 occurrences of `sk-SECRET-1` or `sk-SECRET-2`

### QA-006 Very long error chain and cycle
- Covers: T1 (chains and groups)
- Type: edge
- Given a chain of 25 errors with message `sk-SECRET-3`, and a second pair of errors that cause each other
- When each is recorded with its traceback in text format
- Then each output ends with a fixed line, shows at most 20 errors, and does not hold `sk-SECRET-3`

### QA-007 Multi-line library message is cut
- Covers: Edge Case "library message has more than one line"; T1
- Type: edge
- Given a library logger message `\nfirst\nsecond sk-SECRET-4\nthird\n`
- When it is written in text format
- Then the message reads `first [+2 lines cut]` and `sk-SECRET-4` is absent

### QA-008 Setup runs twice
- Covers: Edge Case "setup runs twice"; T1
- Type: edge
- Given another log handler that writes to a list is already installed
- When the server app is created twice in one process and our logger writes `once`
- Then stderr holds `once` 1 time and the other list also receives it

### QA-009 Empty variables use defaults
- Covers: Edge Case "OTA_LOG_* is empty"; T1
- Type: edge
- Given `OTA_LOG_LEVEL=""` and `OTA_LOG_FORMAT=""`
- When the server starts
- Then it starts and writes text lines at INFO, with no DEBUG lines

### QA-010 Bad value stops each entry point
- Covers: Failure Mode "bad level or format"; T1, T3
- Type: failure
- Given `OTA_LOG_FORMAT=xml-sk-SECRET-5`
- When each of the server, `ota-migrate`, `ota-db-setup`, `ota-retention` and `latency_run` is started
- Then each stops (CLI exit codes 1, 1, 1 and 2 in that order after the server; server fails to start) with an error that names `OTA_LOG_FORMAT` and its allowed values and does not hold `sk-SECRET-5`

### QA-011 Record that cannot be formatted
- Covers: Failure Mode "message cannot be formatted"; T1
- Type: failure
- Given a log call with format `%d` and argument `sk-SECRET-6`, in json format
- When the call runs, followed by a normal record `next`
- Then stderr holds a fixed JSON line with the logger name and no secret, and then `next`

### QA-012 Database setup ignores .env
- Covers: Failure Mode "ota-db-setup never reads .env"; T3
- Type: failure
- Given a `.env` in the working directory with `OTA_LOG_FORMAT=json` and the variable unset in the environment
- When `ota-db-setup` runs
- Then its log lines are text

### QA-013 Latency run logger name and library floor
- Covers: Edge Cases "latency_run logger name" and "libraries at WARNING"; T3
- Type: edge
- Given `OTA_LOG_LEVEL=INFO`
- When `python -m ota_server.latency_run` runs and a library writes an INFO line during the run
- Then progress lines show logger `ota_server.latency_run` at INFO, 0 lines show `__main__`, and the library INFO line is absent

### QA-014 No secrets on failure paths
- Covers: Success Metric "0 secrets in captured output"; T3
- Type: security
- Given `OTA_LOG_LEVEL=DEBUG` and the value `sk-SECRET-7` in the raised error of: server startup, app creation, migration load and run, database setup load and run, retention load and phase, latency config and turn, and each in-turn playback or cancel failure
- When each path runs once in text and once in json
- Then the captured output holds 0 occurrences of `sk-SECRET-7`

### QA-015 Bad settings values are hidden
- Covers: T2; Technical Constraints (no secret)
- Type: security
- Given `OTA_WEB_TRUSTED_PROXIES=10.0.0.0/8,sk-SECRET-8`
- When the server starts
- Then it fails with "must be a comma list of IP addresses or CIDR ranges" and the output does not hold `sk-SECRET-8`

### QA-016 Startup refusal is logged
- Covers: T3 (startup refused)
- Type: failure
- Given a database whose schema revision does not match the server
- When the server starts
- Then stderr holds an ERROR line that starts its message with `startup refused:` and the server does not serve requests

### QA-017 Access log stays off
- Covers: T1; Technical Constraints (uvicorn takeover)
- Type: functional
- Given the server runs with `--no-access-log`
- When a client requests `/does-not-exist?token=sk-SECRET-9` one time
- Then stderr holds no access line and no `sk-SECRET-9`

### QA-018 Compose passes both variables
- Covers: T4; Business Goals (same settings for console and Alloy)
- Type: functional
- Given `.env` holds `OTA_LOG_LEVEL=DEBUG` and `OTA_LOG_FORMAT=json`
- When the operator renders the compose configuration
- Then `server`, `migrate` and `db-setup` each show `DEBUG` and `json`

### QA-019 Logging guide is complete
- Covers: T4
- Type: functional
- Given a reader opens the user guide
- When the reader follows its logging link
- Then the guide names both variables, the limits, and an Alloy example that keeps lines that are not JSON

### QA-020 One setup and coverage gate
- Covers: Success Metrics "1 module, 0 other basicConfig" and "gate passes, coverage 90 % or more"; Business Goals (one module)
- Type: performance
- Given the finished change
- When the project gate runs with coverage and a search for `basicConfig` in `server/src`
- Then the gate passes, coverage is 90 % or more, and the search finds 0 matches
