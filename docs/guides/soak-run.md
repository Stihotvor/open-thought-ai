# 24 hour soak (owner, by hand)

This guide runs the board and the server for 24 hours and makes a report (issue #41).
The script records the run by itself. You make the voice turns, because nothing else can press the button.

The script has tests with a simulated serial port. Nobody has run it with a real board yet.

## What the report checks

| Check | Target |
|---|---|
| Run time | 24 h |
| Round trips | At least 100 voice turns that end with `ok` in the server log |
| Board crashes and restarts | 0. A power cut or a pulled cable also counts |
| Reconnect after a server restart | At most 60 s from the end of the restart command |
| Minimum free heap | At least 40 KB, logged after the 100 turns |
| Button press to silence | 10 barge-ins, each 260 ms or less. See [abort-timing.md](abort-timing.md) |
| Server restarts that the script did not make | 0 |

The result is `PASS` only when every check passes. `INCOMPLETE` means that something was not measured.

## Before the start

1. Flash the current firmware and set up the device. See the [user guide](user-guide.md#flash-the-device).
2. Set `OTA_PIPELINE=voice` in `.env`. In echo mode the server logs no turns.
3. Keep `OTA_LOG_LEVEL=INFO`. See [logging.md](logging.md).
4. Start the stack with `docker compose up -d` and make one voice turn.
5. Connect the board by USB to the Linux host that runs the stack. Turn off sleep on this host.
6. Install the server tools: `uv sync --locked --directory server`.
7. Find the port with `ls /dev/serial/by-id/`. This name stays the same when the board connects again. `/dev/ttyACM0` can change.
8. Close every other serial monitor. Two readers take lines from each other.

If the port gives "Permission denied", add your user to the group of the port (often `dialout`) and log in again.

## Trial run

Run 15 minutes first and make two turns:

```bash
server/.venv/bin/python -m ota_server.soak_run --port /dev/serial/by-id/<board> --hours 0.25
```

The result is `INCOMPLETE`, because the run is short. Check that the report counts your two turns, one reconnect and a heap value.

## The run

Run it from the repo root, in `tmux` or `screen`, so a closed terminal does not stop it:

```bash
server/.venv/bin/python -m ota_server.soak_run --port /dev/serial/by-id/<board>
```

- Opening the port can restart the board. The first minute does not count as a crash.
- Make at least 100 turns, spread over the day. The server allows 6 turns per minute.
- In 10 or more of them, press the button while you hear the reply. Such a turn can end as `closed`, so make more than 100 turns.
- The script runs `docker compose restart server` after 12 hours and 10 minutes before the end. A reply that plays at that time stops. `--no-restart` turns this off, but then the reconnect is not measured.
- The board logs its lowest free heap only when a session starts. The last restart gives the value for the whole run. Make the 100 turns before it.
- Do not run `docker compose up` or `down` during the run. A new container loses the server log.
- Ctrl+C ends the run early, with a report.

## The result

The script prints the report and writes a folder `soak/<start time>/`:

| File | Content |
|---|---|
| `report.md` | The checks and the details |
| `soak.jsonl` | Each line of the board and each event, with its time |
| `server.log` | The server log of the run |

The exit code is 0 for pass, 1 for fail, 2 for an error and 3 for incomplete.

Git ignores `soak/`. The records can hold your Wi-Fi name. To keep the result, copy only the report to `docs/research/m6-soak-<date>.md`.

To make the report again, for example after a power cut of the host:

```bash
server/.venv/bin/python -m ota_server.soak_report soak/<start time>
```

If `server.log` is missing, save it first. Use the start time of the run:

```bash
docker compose logs --no-color --no-log-prefix --timestamps --since <start time> server > soak/<start time>/server.log
```
