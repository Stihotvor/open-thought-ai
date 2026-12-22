# Decision: one logging setup for the server and the CLIs (issue #85)

## Overview
One module, `ota_server.logsetup`, configures logging for every entry point that runs code which logs.
`OTA_LOG_FORMAT` selects `text` or `json`. `OTA_LOG_LEVEL` sets the level of our loggers.
Grafana Alloy collects the container output. The console shows the same output.

## Problem Statement
- Four modules repeat `basicConfig`.
- uvicorn has its own format.
- Tracebacks can print secrets.

## Goals and Non-Goals
Goals:
- One setup, one record format per process, for `ota_server` and uvicorn lines.
- Logs that a person can read and that Alloy can parse.
- No secret in `ota_server` lines on the tested paths, and no exception message in a traceback of any logger. The first line of a library message is not cleaned.

Non-Goals:
- No Alloy, Loki or Grafana service in `compose.yaml`.
- No new log messages for normal operation and no request or turn ids. `DEBUG` adds no lines today.
- No access log. No log rotation. No logs of the other containers.

## Choices for the reviewer
These choices are mine. Change them at this review if you do not agree.
1. **Tracebacks lose the exception message**, in both formats. They keep the type names, the file, the line and the code line. A message can hold a transcript, a tool argument or a database URL. The cost: a fault is harder to read.
2. **`httpx`, `httpcore` and `mcp` log at `WARNING` or higher.** At `INFO`, `httpx` writes full URLs, and a webhook URL can hold a secret in its path. The cost: no "HTTP Request" lines.
3. **A message of a logger outside `ota_server` keeps its first line only.** The cost: the other lines are lost.
4. **A bad `OTA_LOG_*` value stops the process.** There is no silent fallback.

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
- `LogSettings`: prefix `OTA_`, fields `log_level` (`DEBUG`, `INFO`, `WARNING`, `ERROR`) and `log_format` (`text`, `json`). Any letter case. `env_ignore_empty=True`. The input value is hidden in validation errors.
- `load_log_settings(env_file)`: returns the settings, or raises a plain `ValueError` `from None` that names each bad variable and its allowed values. The error never holds the input value.
- `configure_logging(settings, library_floor=INFO)`:
  - Installs one marked handler on the root logger. A second call replaces only that handler.
  - `ota_server` gets the level. The root logger gets `max(library_floor, level)`.
  - `httpx`, `httpcore` and `mcp` get `max(WARNING, library_floor, level)`.
  - `uvicorn` and `uvicorn.error` lose their handlers and propagate to the root. Their level is `max(INFO, level)`.
  - `uvicorn.access` is taken over only when it has handlers. So `--no-access-log` stays in force.
  - Turns on `logging.captureWarnings`.
- The handler overrides `handleError`. A record that cannot be formatted gives a fixed line with the logger name. It never prints the message or the arguments. The write inside `handleError` does not raise.

### Messages
For a logger that is not `ota_server` or `ota_server.*`, both formats do these steps:
1. Strip the outer newlines of the message.
2. Keep the first line only.
3. Add ` [+N lines cut]` if lines were cut.

### Safe traceback
One function, `safe_traceback(exc) -> str`, serves both formats.
- Frames come from `traceback.extract_tb(tb).format()`. The qualified type name follows them.
- It writes no message, no notes and no `SyntaxError` text.
- It follows the cause first. Else it follows the context when `__suppress_context__` is false. It writes the standard connector lines.
- Exception group members are indented and numbered.
- It keeps a set of seen `id()`s and stops at 20 exceptions. Each case gives a fixed line.
- `exc_info == (None, None, None)` gives no `exc`.
- The formatters never read or set `exc_text`.
- The formatters drop `stack_info`.

### Startup and shutdown failures
Starlette sends `traceback.format_exc()` as a plain string, and uvicorn logs that string. The first-line rule cuts it.
`lifespan` in `main.py` logs the failure through our logger, then uses a bare `raise`:
- `except (ConfigError, VoiceSettingsError, RevisionMismatchError) as exc`: `log.error("startup refused: %s", exc)`, then `raise`.
- `except Exception`: `log.exception("lifespan failed")`, then `raise`.

`logsetup` has no allowlist. Cancellation passes through.

### Entry points
Each entry point calls `configure_logging(load_log_settings(env_file))` before other work.

| File | env_file | Change | Bad `OTA_LOG_*` |
|---|---|---|---|
| `main.py` | `ENV_FILE` | First lines of `create_app`, before `get_settings()`. Remove `basicConfig`. | The `ValueError` propagates and stops the start. |
| `db/cli.py` | `ENV_FILE` | Replace `basicConfig`. | Print the message to stderr, return 1. |
| `db/setup_cli.py` | `None` (never read `.env`) | Replace `basicConfig`. | Print to stderr, return 1. |
| `db/retention_cli.py` | `ENV_FILE` | Add the setup. Keep `print` for results. New `INFO` lines on stderr are expected. | Use `_error`, return 1. |
| `latency_run.py` | `ENV_FILE` | `library_floor=logging.WARNING`. Use `logging.getLogger("ota_server.latency_run")`. Remove `basicConfig` and the forced `INFO` (`log.setLevel`, line 252). `capture()` keeps the pipeline logger at `INFO` during a run. Call the setup after `parse_args`. | Print to stderr, return 2 (its config error code). |

### Formats
- Text: `%(asctime)s %(levelname)s %(name)s %(message)s`, as today, then the safe traceback.
- JSON: the keys `ts` (UTC, RFC 3339 with milliseconds), `level`, `logger`, `msg`, and `exc` for a traceback. Other record fields are not written.

### Not covered by JSON
A crash before the setup runs, `print` output of the CLIs, the output of MCP stdio child processes, and the uvicorn reload parent stay plain text. The Alloy example keeps lines that are not JSON.

### Limits
- The first line of a library message is not cleaned. Examples: `mcp` `streamable_http.py` lines 222-224 and 611, and the asyncio "Exception in callback ..." line.
- A crash in `create_app` before the server runs prints a raw Python traceback. There is no wrapper.
- An unexpected error of `latency_run` stays a raw traceback.
- The log records have no stack information (`stack_info`).

## Risks
- A fault is harder to diagnose without the exception message.
- Library messages lose all lines after the first.
- The first line of a library message can hold a secret (see Limits).
- The takeover depends on the uvicorn logger names.

## Cut from this delivery
The compose, example and guide task is deferred, because a secrets hook refused its edits. These are not in this change: `compose.yaml`, the env example file, `docs/guides/logging.md`, the user guide link and the two compose tests.
The two log variables in the main env file reach only the `server` service. For `migrate` and `db-setup`, set them in the env file of each service.
The rows for these files in the table below describe the deferred work.

## Alternatives Considered
- **A `dictConfig` file for uvicorn `--log-config`.** Standard and editable without code. It still needs code for the level and for the JSON formatter. It fails when a developer starts uvicorn without the flag. Rejected.
- **`structlog` or `python-json-logger`.** Less formatter code. It adds a dependency, and third-party records need a bridge. Rejected for one device. Look again if we add context ids.
- **One logfmt line for both uses.** No switch. The owner chose the text or JSON switch.

## Detailed Implementation
| File | Change and reason |
|---|---|
| `server/src/ota_server/logsetup.py` | New. Settings, formatters, safe traceback, handler and `configure_logging`. |
| `server/src/ota_server/main.py` | `create_app` calls the setup first, before it reads other settings. Remove `basicConfig`. `lifespan` logs its failures. |
| `server/src/ota_server/db/cli.py` | Use the setup. A bad value gives exit code 1. |
| `server/src/ota_server/db/setup_cli.py` | Use the setup with `env_file=None`, because this command never reads `.env`. |
| `server/src/ota_server/db/retention_cli.py` | Use the setup, so that library lines have a time and a name. Keep `print` for the result. New `INFO` lines appear on stderr. |
| `server/src/ota_server/latency_run.py` | Use the setup with `library_floor=WARNING`. Name the logger `ota_server.latency_run`, because `-m` gives `__main__`. Remove the forced `INFO`. |
| `server/src/ota_server/config.py`, `db/settings.py`, `db/check.py`, `db/setup_settings.py` | Hide the input value in validation errors, so that a bad setting cannot put a secret into a log. |
| `compose.yaml` | Pass `OTA_LOG_LEVEL` and `OTA_LOG_FORMAT` to `server`, `migrate` and `db-setup`, so that one value in `.env` serves all three. Update the `db-setup` comment. |
| `.env.example` | Document both variables. |
| `docs/guides/logging.md` | New. The two settings, the limits above, an Alloy example, and the rule to keep `INFO` for the soak (#41). |
| `docs/guides/user-guide.md` | One link to the new guide. |
| `server/tests/conftest.py` | New. A fixture that restores logger levels and handlers after each test, so that one test cannot weaken another. |
| `server/tests/test_logsetup.py` | New. Levels, formats, uvicorn takeover, access log, repeat call, bad and empty values, safe traceback, `handleError`. |
| `server/tests/test_log_secrets.py` | New. The failure paths of each entry point and the `log.exception` sites, with secret values, in both formats at `DEBUG`. |
| `server/tests/test_compose.py` | Assert that the three services get both variables. |

No alternative changes the data model. No DBA review is necessary.
