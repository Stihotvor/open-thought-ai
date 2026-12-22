# Decision: one logging setup for the server and the CLIs (issue #85)

## Overview
One module, `ota_server.logsetup`, configures logging for every entry point that runs code which logs.
`OTA_LOG_FORMAT` selects `text` or `json`. `OTA_LOG_LEVEL` sets the level of our loggers.
Grafana Alloy collects the container output. The console shows the same output.

## Goals and Non-Goals
Goals:
- One setup, one record format per process, for `ota_server` and uvicorn lines.
- Logs that a person can read and that Alloy can parse.
- No secret in a log line, also in a traceback.

Non-Goals:
- No Alloy, Loki or Grafana service in `compose.yaml`.
- No new log messages and no request or turn ids. `DEBUG` adds no lines today.
- No access log. No log rotation. No logs of the other containers.

## Choices for the reviewer
These choices are mine. Change them at this review if you do not agree.
1. **Tracebacks lose the exception message**, in both formats. They keep the type names, the file, the line and the code line. A message can hold a transcript, a tool argument or a database URL. The cost: a fault is harder to read.
2. **`httpx` and `httpcore` log at `WARNING` or higher.** At `INFO`, `httpx` writes full URLs, and a webhook URL can hold a secret in its path. The cost: no "HTTP Request" lines.
3. **A bad `OTA_LOG_*` value stops the process.** There is no silent fallback.

## Technical Plan
```mermaid
flowchart LR
  E[env and .env] --> S[LogSettings]
  S --> C[configure_logging]
  C --> H[one root handler on stderr]
  A[ota_server loggers] --> H
  U[uvicorn loggers] --> H
  L[library loggers and warnings] --> H
  H --> F{format}
  F --> T[text line]
  F --> J[one JSON object per line]
```

### Module `logsetup`
- `LogSettings`: prefix `OTA_`, fields `log_level` (`DEBUG`, `INFO`, `WARNING`, `ERROR`) and `log_format` (`text`, `json`). Any letter case. The input value is hidden in validation errors.
- `load_log_settings(env_file)`: returns the settings, or raises an error that names the variable and the allowed values. The error never holds the input value.
- `configure_logging(settings, library_floor=INFO)`:
  - Installs one marked handler on the root logger. A second call replaces only that handler.
  - `ota_server` gets the level. The root logger gets `max(library_floor, level)`.
  - `httpx` and `httpcore` get `max(WARNING, library_floor, level)`.
  - `uvicorn` and `uvicorn.error` lose their handlers and propagate to the root. Their level is `max(INFO, level)`.
  - `uvicorn.access` is taken over only when it has handlers. So `--no-access-log` stays in force.
  - Turns on `logging.captureWarnings`.
- The handler overrides `handleError`. A record that cannot be formatted gives a fixed line with the logger name. It never prints the message or the arguments.

### Startup and shutdown failures
Starlette sends `traceback.format_exc()` as a plain string, and uvicorn logs that string. The safe traceback cannot clean it.
So `lifespan` in `main.py` catches `Exception` around its whole body. It logs the failure with `exc_info` through our logger.
It then raises `RuntimeError("lifespan failed (<type name>)") from None`. Cancellation passes through.
The cost: the uvicorn lines show only the type name. The frames are in our line before them.

### Formats
- Text: `%(asctime)s %(levelname)s %(name)s %(message)s`, as today, then the safe traceback.
- JSON: the keys `ts` (UTC, RFC 3339 with milliseconds), `level`, `logger`, `msg`, and `exc` for a traceback. Other record fields are not written.

### Not covered by JSON
A crash before the setup runs, `print` output of the CLIs, the output of MCP stdio child processes, and the uvicorn reload parent stay plain text. The Alloy example keeps lines that are not JSON.

## Alternatives Considered
- **A `dictConfig` file for uvicorn `--log-config`.** Standard and editable without code. It still needs code for the level and for the JSON formatter. It fails when a developer starts uvicorn without the flag. Rejected.
- **`structlog` or `python-json-logger`.** Less formatter code. It adds a dependency, and third-party records need a bridge. Rejected for one device. Look again if we add context ids.
- **One logfmt line for both uses.** No switch. The owner chose the text or JSON switch.

## Detailed Implementation
| File | Change and reason |
|---|---|
| `server/src/ota_server/logsetup.py` | New. Settings, formatters, handler and `configure_logging`. |
| `server/src/ota_server/main.py` | `create_app` calls the setup first, before it reads other settings. Remove `basicConfig`. |
| `server/src/ota_server/db/cli.py` | Use the setup. A bad value gives exit code 1. |
| `server/src/ota_server/db/setup_cli.py` | Use the setup with `env_file=None`, because this command never reads `.env`. |
| `server/src/ota_server/db/retention_cli.py` | Use the setup, so that library lines have a time and a name. Keep `print` for the result. New `INFO` lines appear on stderr. |
| `server/src/ota_server/latency_run.py` | Use the setup with `library_floor=WARNING`. Name the logger `ota_server.latency_run`, because `-m` gives `__main__`. |
| `server/src/ota_server/config.py`, `db/settings.py`, `db/check.py`, `db/setup_settings.py` | Hide the input value in validation errors, so that a bad setting cannot put a secret into a log. |
| `compose.yaml` | Pass `OTA_LOG_LEVEL` and `OTA_LOG_FORMAT` to `server`, `migrate` and `db-setup`, so that one value in `.env` serves all three. |
| `.env.example` | Document both variables. |
| `docs/guides/logging.md` | New. The two settings, the limits above, an Alloy example, and the rule to keep `INFO` for the soak (#41). |
| `docs/guides/user-guide.md` | One link to the new guide. |
| `server/tests/conftest.py` | New. A fixture that restores logger levels and handlers after each test, so that one test cannot weaken another. |
| `server/tests/test_logsetup.py` | New. Levels, formats, uvicorn takeover, access log, repeat call, bad values, `handleError`. |
| `server/tests/test_log_secrets.py` | New. The failure paths of each entry point and the `log.exception` sites, with secret values, in both formats at `DEBUG`. |
| `server/tests/test_compose.py` | Assert that the three services get both variables. |

No alternative changes the data model. No DBA review is necessary.
