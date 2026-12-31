"""Soak run: record the board and the server for 24 hours, then write the report (issue #41).

Usage (from the repo root; see docs/guides/soak-run.md):
    python -m ota_server.soak_run --port /dev/serial/by-id/<board> [--hours 24] [--out <dir>]

- Reads the serial log of the board and stores each line with its time in soak.jsonl.
  It never writes to the board. When the port goes away, it opens it again.
- Restarts the server twice, at half time and 10 minutes before the end: the board must
  reconnect, and it logs its lowest free heap at each new session. --no-restart turns it off.
- At the end, or after Ctrl+C, it saves the server log and writes report.md.

Exit code: 0 pass, 1 fail, 2 error, 3 incomplete (something was not measured).
"""

import argparse
import contextlib
import json
import os
import re
import select
import signal
import subprocess  # nosec B404  # fixed commands, no shell
import sys
import termios
import time
import tty
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from . import soak_report as sr

COMPOSE = ("docker", "compose")
TICK_S = 1.0  # the longest wait for serial data
REOPEN_S = 1.0  # the wait between two tries to open the port
MAX_LINE = 2000  # noise without a line end is cut here
LAST_RESTART_S = 600.0  # the last restart is this long before the end
REPORT_FILE = "report.md"
EXIT_CODES = {sr.PASS: 0, sr.FAIL: 1}
EXIT_ERROR = 2
EXIT_INCOMPLETE = 3

# Terminal colors, then all other control characters.
_CONTROL = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|[\x00-\x08\x0b-\x1f\x7f]")

Clock = Callable[[], float]


@dataclass(frozen=True)
class RunConfig:
    port: str
    out: Path
    seconds: float
    restarts: tuple[float, ...]  # seconds after the start
    compose: tuple[str, ...] = COMPOSE


def steady_clock() -> Clock:
    """Unix time that does not jump when the host sets its clock."""
    offset = time.time() - time.monotonic()
    return lambda: offset + time.monotonic()


def restart_times(seconds: float) -> tuple[float, ...]:
    """Half time and LAST_RESTART_S before the end. A short trial run gets half time only."""
    half, last = seconds / 2, seconds - LAST_RESTART_S
    return (half, last) if last > half else (half,)


class EventLog:
    """Appends events to soak.jsonl, each flushed: a crash of the host loses nothing before."""

    def __init__(self, file: TextIO, clock: Clock) -> None:
        self._file = file
        self.clock = clock

    def add(self, kind: str, text: str = "") -> None:
        entry = {"t": round(self.clock(), 3), "kind": kind, "text": text}
        self._file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._file.flush()


class LineSplitter:
    """Turns serial bytes into clean text lines."""

    def __init__(self) -> None:
        self._rest = b""

    def feed(self, data: bytes) -> list[str]:
        *full, self._rest = (self._rest + data).split(b"\n")
        if len(self._rest) > MAX_LINE:
            full.append(self._rest)
            self._rest = b""
        return [text for line in full if (text := self._clean(line))]

    def flush(self) -> list[str]:
        """The unfinished line, when the port goes away."""
        return self.feed(b"\n")

    @staticmethod
    def _clean(line: bytes) -> str:
        return _CONTROL.sub("", line.decode("utf-8", errors="replace")).strip()


def open_port(path: str) -> int:
    """Open the serial port for reading only. Raises OSError when it is not there."""
    fd = os.open(path, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        tty.setraw(fd, termios.TCSANOW)  # the default would drop lines that wait
    except termios.error as exc:
        os.close(fd)
        raise OSError(f"{path} is not a serial port") from exc
    return fd


class BoardReader:
    """Reads the port into the log. Opens it again after a loss."""

    def __init__(self, path: str, log: EventLog) -> None:
        self._path = path
        self._log = log
        self._fd: int | None = open_port(path)  # a wrong path must stop the run at once
        self._lines = LineSplitter()
        log.add(sr.PORT_OPEN)

    def poll(self, wait: float) -> None:
        """Wait up to `wait` seconds for data and store the complete lines."""
        if self._fd is None:
            time.sleep(min(wait, REOPEN_S))
            self._reopen()
            return
        try:
            if not select.select([self._fd], [], [], wait)[0]:
                return
            data = os.read(self._fd, 4096)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if data:
            self._store(self._lines.feed(data))
        else:  # end of file or an I/O error: the port is gone
            self.close()
            self._log.add(sr.PORT_LOST)

    def _reopen(self) -> None:
        with contextlib.suppress(OSError):
            self._fd = open_port(self._path)
            self._log.add(sr.PORT_OPEN)

    def _store(self, lines: Sequence[str]) -> None:
        for line in lines:
            self._log.add(sr.LINE, line)

    def close(self) -> None:
        self._store(self._lines.flush())
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


class Restarter:
    """Restarts the server at the planned times. The command runs beside the serial reads,
    so the time of a board line stays right. It has its own session, so Ctrl+C does not cut it."""

    def __init__(self, cfg: RunConfig, log: EventLog, start: float) -> None:
        self._command = [*cfg.compose, "restart", "server"]
        self._due = [start + after for after in cfg.restarts]
        self._log = log
        self._process: subprocess.Popen[bytes] | None = None

    def poll(self) -> None:
        if self._process is not None:
            self._finish(self._process.poll())
        elif self._due and self._log.clock() >= self._due[0]:
            self._due.pop(0)
            self._begin()

    def _begin(self) -> None:
        self._log.add(sr.RESTART)
        try:
            self._process = subprocess.Popen(  # nosec B603  # no shell
                self._command, stdin=subprocess.DEVNULL, start_new_session=True
            )
        except OSError as exc:
            self._log.add(sr.RESTART_FAILED, f"server restart failed ({type(exc).__name__})")

    def _finish(self, code: int | None) -> None:
        if code is None:
            return
        self._process = None
        if code == 0:
            self._log.add(sr.RESTARTED)
        else:
            self._log.add(sr.RESTART_FAILED, f"server restart failed (exit code {code})")

    def close(self) -> None:
        """Let a running restart end: a killed command could leave the server down."""
        if self._process is not None:
            self._finish(self._process.wait())


def record(cfg: RunConfig, clock: Clock) -> float:
    """Record until the time is over or the user stops it. Returns the start time."""
    with (cfg.out / sr.EVENTS_FILE).open("x", encoding="utf-8") as file:
        log = EventLog(file, clock)
        start = clock()
        log.add(sr.START)
        reader = BoardReader(cfg.port, log)
        restarter = Restarter(cfg, log, start)
        try:
            while (left := start + cfg.seconds - clock()) > 0:
                reader.poll(min(TICK_S, left))
                restarter.poll()
        except KeyboardInterrupt:
            print("stopped: the report covers the time until now", file=sys.stderr)
        finally:
            reader.close()
            restarter.close()
            log.add(sr.END)
    return start


def save_server_log(cfg: RunConfig, start: float) -> bool:
    """Write server.log. On a failure the file is removed: no log is not an empty log."""
    since = datetime.fromtimestamp(start, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    options = ("--no-color", "--no-log-prefix", "--timestamps", "--since", since)
    command = [*cfg.compose, "logs", *options, "server"]
    path = cfg.out / sr.SERVER_FILE
    try:
        with path.open("wb") as file:
            done = subprocess.run(command, stdout=file, check=False)  # nosec B603  # no shell
        ok = done.returncode == 0
    except OSError:
        ok = False
    if not ok:
        path.unlink(missing_ok=True)
        print("cannot read the server log. By hand:", " ".join(command), file=sys.stderr)
    return ok


def run(cfg: RunConfig) -> int:
    cfg.out.mkdir(parents=True, exist_ok=True)
    start = record(cfg, steady_clock())
    save_server_log(cfg, start)
    text, result = sr.report_folder(cfg.out)
    (cfg.out / REPORT_FILE).write_text(text, encoding="utf-8")
    print(text)
    return EXIT_CODES.get(result, EXIT_INCOMPLETE)


def _hours(text: str) -> float:
    hours = float(text)
    if not 0 < hours <= 24 * 7:
        raise argparse.ArgumentTypeError("must be more than 0 and at most 168")
    return hours


def parse_args(argv: Sequence[str] | None) -> RunConfig:
    parser = argparse.ArgumentParser(prog="python -m ota_server.soak_run")
    parser.add_argument("--port", required=True, help="serial port of the board")
    parser.add_argument("--hours", type=_hours, default=float(sr.SOAK_HOURS))
    parser.add_argument("--out", type=Path, help="default: soak/<start time>")
    parser.add_argument("--no-restart", action="store_true", help="do not restart the server")
    args = parser.parse_args(argv)
    out = args.out or Path("soak") / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    seconds = args.hours * sr.HOUR
    return RunConfig(args.port, out, seconds, () if args.no_restart else restart_times(seconds))


def _stop(_signal: int, _frame: object) -> None:
    raise KeyboardInterrupt


def main(argv: Sequence[str] | None = None) -> int:
    cfg = parse_args(argv)
    signal.signal(signal.SIGTERM, _stop)  # `kill` also ends with a report
    try:
        return run(cfg)
    except FileExistsError:
        print(f"{cfg.out} already holds a run: use another --out", file=sys.stderr)
    except OSError as exc:
        print(f"soak run stopped: {exc}", file=sys.stderr)
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
