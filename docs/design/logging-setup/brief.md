# Brief: logging setup (issue #85)

## Overview
The server and the CLIs get one logging setup. Two environment variables select the level and the format. JSON output is for Grafana Alloy. Text output is for the console.

## Analysis
- `main.py`, `db/cli.py`, `db/setup_cli.py` and `latency_run.py` each call `basicConfig`.
- `ota-retention` configures nothing. Python then shows only warnings and errors, without a time or a name.
- All modules use `getLogger(__name__)`, so the hierarchy exists. `latency_run` under `-m` is the exception.
- uvicorn keeps its own handler on the `uvicorn` logger. A root handler alone leaves those lines in another format.
- `server/src` has no `log.debug` call. `DEBUG` adds no lines today.

## Goals vs. Non-Goals
- In scope: the setup module, two settings, uvicorn handlers, the CLIs that run code that logs, secret tests, a short guide with an Alloy example.
- Out of scope: an Alloy, Loki or Grafana service in `compose.yaml`; new log messages; request or turn ids; access logs; a redaction filter; logs of `postgres`, `speaches`, `llm` and `firmware`.

## Alternatives Weighed
### A. A small module in the standard library (chosen)
- Mechanism: `configure_logging` installs one root handler with a text or a JSON formatter.
- Trade-off: we own about 60 lines of formatter code.
- Fails when: we need context fields on every record, or many processes.

### B. A `dictConfig` file passed to uvicorn with `--log-config`
- Mechanism: one YAML or JSON file per format. The CLIs load the same file.
- Trade-off: standard and editable without code. The level from the environment still needs code. It needs a formatter class for JSON anyway.
- Fails when: a developer starts uvicorn without the flag.

### C. `structlog` or `python-json-logger`
- Mechanism: the library renders the records.
- Trade-off: less formatter code and ready context fields. One more dependency to pin and audit.
- Fails when: third-party records need their own bridge setup (`structlog`).

## Key Decisions & Staging for Next Steps
- Text or JSON switch (owner).
- Level for our code only (owner).
- Keep `print` for command results in the CLIs.
