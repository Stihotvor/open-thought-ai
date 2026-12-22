# Requirements: one logging setup for the server and the CLIs (issue #85)

## Business Goals
- The owner reads the logs in the console and collects the same logs with Grafana Alloy (owner answer, 2026-12-22).
- The first manual test and the 24 h soak (#41) need consistent logs that can be collected.
- One module holds the logging setup. Today four modules repeat it.

## Technical Constraints
- Python 3.12 or newer, standard library `logging`. No new dependency.
- `OTA_LOG_FORMAT`: `text` (default) or `json` (owner answer).
- `OTA_LOG_LEVEL`: `DEBUG`, `INFO` (default), `WARNING`, `ERROR`. Case does not matter.
- The level applies to the `ota_server` loggers. Library loggers never go below `INFO` (owner answer). `httpx`, `httpcore` and `mcp` never go below `WARNING`, because their `INFO` lines can hold full URLs.
- The default text line stays `%(asctime)s %(levelname)s %(name)s %(message)s`.
- Logs go to stderr.
- uvicorn configures its own handlers before it imports the app. The server must take them over, so that one format applies.
- No secret in `ota_server` lines on the tested paths, and no exception message in a traceback of any logger. The first line of a library message is not cleaned.

## Edge Cases
- `python -m ota_server.latency_run` names its logger `__main__`, which is outside `ota_server`.
- `latency_run` keeps library loggers at `WARNING`.
- The setup runs twice in one process (`create_app` in tests). It must not add a second handler or remove the handlers of others.
- A message holds a newline, a quote or non-ASCII text. A JSON record stays on one line.
- A library message has more than one line. Only the first line stays, with a note of the cut lines.
- A record has a traceback. In JSON it stays in the same record.
- An `OTA_LOG_*` variable is empty. The default applies.

## Failure Modes
- A bad level or format stops the server or the CLI with an error that names the variable. It does not fall back in silence.
- A message that cannot be formatted gives a fixed line without the message and the arguments. It does not stop a turn.
- `ota-db-setup` never reads `.env`.

## Success Metrics
- 1 logging setup module. 0 other `basicConfig` calls in `server/src`.
- 100 % of records from `ota_server` and uvicorn loggers after the setup parse as JSON when `OTA_LOG_FORMAT=json`. Crashes before the setup, `print` output and child processes stay plain text.
- 0 secrets in captured log output for the tested failure paths, in both formats, at `DEBUG`.
- The gate passes. Coverage stays at 90 % or more.
