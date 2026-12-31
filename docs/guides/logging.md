# Logging

The server and the CLIs write their logs to stderr. Read them with `docker compose logs server`.

## Settings

| Variable | Values | Default |
|---|---|---|
| `OTA_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |
| `OTA_LOG_FORMAT` | `text`, `json` | `text` |

The letter case does not matter. An empty value means the default. A bad value stops the process with an error that names the variable.

Set both in `.env`. Compose passes them to `server`, `migrate` and `db-setup`. Then run `docker compose up -d`. A plain `restart` does not read `.env` again.

Outside compose, `ota-db-setup` reads the two variables from the shell environment only.

Keep `INFO` for the 24 hour soak. `WARNING` hides the turn latency lines.

## Levels

The level applies to the loggers of this project (`ota_server`).
- Library loggers stay at `INFO` or higher.
- `httpx`, `httpcore` and `mcp` stay at `WARNING` or higher, because their `INFO` lines can hold secrets.
- `DEBUG` adds no lines today.

## Formats

`text`:

```
2026-12-22 10:15:02,000 INFO ota_server.gateway session started
```

`json`, one object per line, with the keys `ts`, `level`, `logger`, `msg`, and `exc` for a traceback:

```
{"ts": "2026-12-22T10:15:02.000Z", "level": "INFO", "logger": "ota_server.gateway", "msg": "session started"}
```

These lines stay plain text with `json`:
- A crash before the logging setup.
- The `print` output of the CLIs.
- The output of MCP stdio child processes.
- The uvicorn reload parent.
- The service `backup`. Read it with `docker compose logs backup`.

## What a log line does not hold

- A traceback holds the exception type, the files and the lines. It holds no exception message.
- A message of a library logger keeps its first line only. ` [+N lines cut]` marks the cut.
- There is no stack information, no access log and no log rotation.

## Limits

A secret can still reach the output in these cases. Check the logs before you share them.
- The first line of a library message is not cleaned. Examples: `mcp` `streamable_http.py` lines 222-224 and 611, and the asyncio "Exception in callback ..." line.
- A crash in `create_app` before the server runs prints a raw Python traceback.
- An unexpected error of `latency_run` prints a raw traceback.

## Grafana Alloy

This is an example. Nobody has run it live. Replace the Loki URL.

Alloy needs access to the Docker socket. This access equals root on the host, so give it only to a host that you trust.

```alloy
discovery.docker "local" {
  host = "unix:///var/run/docker.sock"
}

discovery.relabel "ota" {
  targets = discovery.docker.local.targets

  rule {
    source_labels = ["__meta_docker_container_label_com_docker_compose_service"]
    regex         = "server|migrate|db-setup"
    action        = "keep"
  }

  rule {
    source_labels = ["__meta_docker_container_label_com_docker_compose_service"]
    target_label  = "service"
  }
}

loki.source.docker "ota" {
  host       = "unix:///var/run/docker.sock"
  targets    = discovery.relabel.ota.output
  forward_to = [loki.process.ota.receiver]
}

// A line that is not JSON passes through unchanged, without the level label.
loki.process "ota" {
  stage.json {
    expressions = { level = "level" }
  }

  stage.labels {
    values = { level = "" }
  }

  forward_to = [loki.write.default.receiver]
}

loki.write "default" {
  endpoint {
    url = "http://loki.example:3100/loki/api/v1/push"
  }
}
```
