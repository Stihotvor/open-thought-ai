"""Soak report: check a recorded soak run against the M6 targets (issue #41).

Usage: python -m ota_server.soak_report <run folder> > report.md

The folder is the output of ota_server.soak_run:
- soak.jsonl: one event per line, {"t": <unix seconds>, "kind": <kind>, "text": <str>}.
  The kinds are the constants below. A LINE event is one line of the board's serial log.
- server.log: `docker compose logs --timestamps` of the server, in text or JSON format.

Each check is PASS, FAIL or NOT MEASURED. A run passes only when every check passes, so a
short or incomplete run never looks like a good one.

How a board restart is found: the ROM prints `rst:` at each start, and each ESP-IDF log line
holds the uptime in ms. The uptime also shows a restart whose `rst:` line got lost.
"""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .timing import parse_line

EVENTS_FILE = "soak.jsonl"
SERVER_FILE = "server.log"

START = "start"
END = "end"
LINE = "line"
PORT_OPEN = "port_open"
PORT_LOST = "port_lost"
RESTART = "restart"  # the script starts `docker compose restart server`
RESTARTED = "restarted"  # that command ended well
RESTART_FAILED = "restart_failed"

HOUR = 3600.0
SOAK_HOURS = 24
MIN_TURNS = 100
MAX_RECONNECT_S = 60
MIN_HEAP = 40 * 1024
# The limits of docs/guides/abort-timing.md.
MIN_ABORTS = 10
MAX_ABORT_MS = 260
MIN_VALID_ABORT_MS = 70

START_GRACE_S = 60.0  # opening the port can restart the board (firmware/README.md)
UPTIME_SLACK_S = 5.0  # a later boot time than this is a restart, not a delayed line

PASS, FAIL, OPEN = "PASS", "FAIL", "NOT MEASURED"

_UPTIME = re.compile(r"^[EWIDV] \((\d+)\) ")
_RESET = re.compile(r"\brst:(0x[0-9a-fA-F]+ ?\([^)]*\))")
_HEAP = re.compile(r"free heap (\d+), largest block (\d+), minimum ever (\d+)")
_SILENCE = re.compile(r"barge-in: press to silence (\d+) ms")
_STILL_PLAYING = "barge-in: still playing"
_CRASH = re.compile(
    r"Guru Meditation|abort\(\) was called|assert failed|Stack canary|stack overflow"
    r"|Task watchdog got triggered|Interrupt wdt timeout|Brownout detector"
)
_SERVER_LEVEL = re.compile(r"^\S+ \S+ (ERROR|CRITICAL) ")
_SERVER_START = "Started server process"


@dataclass(frozen=True)
class Event:
    t: float
    kind: str
    text: str = ""


@dataclass(frozen=True)
class Boot:
    t: float
    reason: str


@dataclass(frozen=True)
class Heap:
    t: float
    free: int
    minimum: int


@dataclass
class Board:
    boots: list[Boot] = field(default_factory=list)  # after START_GRACE_S
    crashes: list[Event] = field(default_factory=list)
    heaps: list[Heap] = field(default_factory=list)  # one per session: the board logs it there
    aborts_ms: list[int] = field(default_factory=list)
    aborts_late: int = 0  # still playing after 500 ms


@dataclass
class Server:
    turns: list[tuple[float, str]] = field(default_factory=list)  # time and code
    latencies_ms: list[int] = field(default_factory=list)
    starts: list[float] = field(default_factory=list)
    errors: int = 0


@dataclass(frozen=True)
class Check:
    name: str
    target: str
    measured: str
    result: str


def parse_events(text: str) -> list[Event]:
    """Read soak.jsonl. A last line that a crash of the host cut off is dropped."""
    lines = [line for line in text.splitlines() if line.strip()]
    events: list[Event] = []
    for number, line in enumerate(lines, start=1):
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            if number == len(lines):
                break
            raise
        events.append(Event(float(data["t"]), str(data["kind"]), str(data.get("text", ""))))
    return events


class _BootTracker:
    """Finds each start of the board from `rst:` lines and from the uptime."""

    def __init__(self) -> None:
        self.boots: list[Boot] = []
        self._booted_at: float | None = None
        self._reset_seen = False  # the next uptime belongs to a boot that is already counted

    def line(self, event: Event) -> None:
        reset = _RESET.search(event.text)
        if reset is not None:
            self.boots.append(Boot(event.t, reset[1]))
            self._reset_seen = True
            return
        uptime = _UPTIME.match(event.text)
        if uptime is None:
            return
        booted_at = event.t - int(uptime[1]) / 1000
        known = self._booted_at
        if known is not None and not self._reset_seen and booted_at > known + UPTIME_SLACK_S:
            self.boots.append(Boot(event.t, "reason not logged"))
        self._booted_at = booted_at
        self._reset_seen = False


def read_board(events: Sequence[Event]) -> Board:
    board, tracker = Board(), _BootTracker()
    for event in events:
        if event.kind != LINE:
            continue
        tracker.line(event)
        if _CRASH.search(event.text):
            board.crashes.append(event)
        elif heap := _HEAP.search(event.text):
            board.heaps.append(Heap(event.t, int(heap[1]), int(heap[3])))
        elif silence := _SILENCE.search(event.text):
            board.aborts_ms.append(int(silence[1]))
        elif _STILL_PLAYING in event.text:
            board.aborts_late += 1
    if events:
        limit = events[0].t + START_GRACE_S
        board.boots = [boot for boot in tracker.boots if boot.t > limit]
    return board


def _server_line(line: str) -> tuple[float, bool, str] | None:
    """Time, "is an error" and message of a line with the Docker timestamp in front."""
    stamp, _, rest = line.partition(" ")
    try:
        t = datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return None
    if rest.startswith("{"):
        try:
            entry = json.loads(rest)
        except json.JSONDecodeError:
            return t, False, rest
        return t, entry.get("level") in ("ERROR", "CRITICAL"), str(entry.get("msg", ""))
    return t, _SERVER_LEVEL.match(rest) is not None, rest


def read_server(text: str, start: float, end: float) -> Server:
    """The turns, starts and errors between start and end."""
    server = Server()
    for line in text.splitlines():
        parsed = _server_line(line)
        if parsed is None or not start <= parsed[0] <= end:
            continue
        t, is_error, message = parsed
        server.errors += is_error
        if _SERVER_START in message:
            server.starts.append(t)
        timing = parse_line(message)
        if timing is not None:
            server.turns.append((t, timing.code))
            if timing.code == "ok" and timing.latency_ms is not None:
                server.latencies_ms.append(timing.latency_ms)
    return server


def _clock(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M:%S")


def check_duration(events: Sequence[Event]) -> Check:
    hours = (events[-1].t - events[0].t) / HOUR
    ok = hours >= SOAK_HOURS
    return Check("Run time", f"{SOAK_HOURS} h", f"{hours:.2f} h", PASS if ok else OPEN)


def check_turns(server: Server | None) -> Check:
    name, target = "Round trips", f"at least {MIN_TURNS} ok turns"
    if server is None:
        return Check(name, target, "no server log", OPEN)
    done = sum(code == "ok" for _, code in server.turns)
    return Check(name, target, f"{done} ok", PASS if done >= MIN_TURNS else OPEN)


def check_crashes(events: Sequence[Event], board: Board) -> Check:
    name, target = "Board crashes and restarts", "0"
    count = len(board.boots) + len(board.crashes)
    if count:
        text = f"{len(board.boots)} restarts, {len(board.crashes)} crash messages"
        return Check(name, target, text, FAIL)
    if not any(e.kind == LINE for e in events):
        return Check(name, target, "no line from the board", OPEN)
    return Check(name, target, "0", PASS)


def reconnect_times(events: Sequence[Event], board: Board) -> list[float | None]:
    """Seconds from the end of each server restart to the next session, None if none came.
    A restart too close to the end of the run is left out when no session followed."""
    times: list[float | None] = []
    begun = 0.0
    for event in events:
        if event.kind == RESTART:
            begun = event.t
        elif event.kind == RESTARTED:
            # The board can be back before the command returns: that counts as 0 s.
            back = next((h.t for h in board.heaps if h.t > begun), None)
            if back is not None:
                times.append(max(0.0, back - event.t))
            elif events[-1].t - event.t > MAX_RECONNECT_S:
                times.append(None)
    return times


def check_reconnect(events: Sequence[Event], board: Board) -> Check:
    name, target = "Reconnect after a server restart", f"at most {MAX_RECONNECT_S} s"
    times = reconnect_times(events, board)
    if not times:
        return Check(name, target, "no server restart with enough time after it", OPEN)
    text = ", ".join("no reconnect" if t is None else f"{t:.0f} s" for t in times)
    ok = all(t is not None and t <= MAX_RECONNECT_S for t in times)
    return Check(name, target, text, PASS if ok else FAIL)


def check_heap(board: Board, server: Server | None) -> Check:
    """The minimum counts only when the board logged it after the round trips."""
    name, target = "Minimum free heap", f"at least {MIN_HEAP // 1024} KB"
    if not board.heaps:
        return Check(name, target, "no heap line", OPEN)
    lowest = min(h.minimum for h in board.heaps)
    text = f"{lowest / 1024:.1f} KB"
    if lowest < MIN_HEAP:
        return Check(name, target, text, FAIL)
    done = [t for t, code in server.turns if code == "ok"] if server is not None else []
    if len(done) < MIN_TURNS or board.heaps[-1].t < done[MIN_TURNS - 1]:
        return Check(name, target, f"{text}, not logged after {MIN_TURNS} ok turns", OPEN)
    return Check(name, target, text, PASS)


def check_aborts(board: Board) -> Check:
    name = "Button press to silence"
    target = f"at most {MAX_ABORT_MS} ms, {MIN_ABORTS} times"
    valid = [ms for ms in board.aborts_ms if ms >= MIN_VALID_ABORT_MS]
    text = f"{len(valid)} valid"
    if valid:
        text += f", highest {max(valid)} ms"
    if board.aborts_late:
        text += f", {board.aborts_late} still playing after 500 ms"
    if board.aborts_late or any(ms > MAX_ABORT_MS for ms in valid):
        return Check(name, target, text, FAIL)
    return Check(name, target, text, PASS if len(valid) >= MIN_ABORTS else OPEN)


def check_server(events: Sequence[Event], server: Server | None) -> Check:
    name, target = "Server restarts that the script did not make", "0"
    if server is None:
        return Check(name, target, "no server log", OPEN)
    planned = sum(e.kind == RESTARTED for e in events)
    extra = max(0, len(server.starts) - planned)
    return Check(name, target, str(extra), FAIL if extra else PASS)


def run_checks(events: Sequence[Event], board: Board, server: Server | None) -> list[Check]:
    return [
        check_duration(events),
        check_turns(server),
        check_crashes(events, board),
        check_reconnect(events, board),
        check_heap(board, server),
        check_aborts(board),
        check_server(events, server),
    ]


def verdict(checks: Sequence[Check]) -> str:
    results = {check.result for check in checks}
    return FAIL if FAIL in results else "INCOMPLETE" if OPEN in results else PASS


def _port_gaps(events: Sequence[Event]) -> list[tuple[float, float]]:
    """Start and end of each time without the serial port."""
    gaps: list[tuple[float, float]] = []
    lost: float | None = None
    for event in events:
        if event.kind == PORT_LOST and lost is None:
            lost = event.t
        elif event.kind == PORT_OPEN and lost is not None:
            gaps.append((lost, event.t))
            lost = None
    if lost is not None:
        gaps.append((lost, events[-1].t))
    return gaps


def _details(events: Sequence[Event], board: Board, server: Server | None) -> list[str]:
    lines = [f"- Board sessions with the server: {len(board.heaps)}."]
    if board.heaps:
        first, last = board.heaps[0], board.heaps[-1]
        lines.append(f"- Free heap at the first session: {first.free} bytes, last: {last.free}.")
    discarded = sum(ms < MIN_VALID_ABORT_MS for ms in board.aborts_ms)
    if discarded:
        lines.append(f"- Press to silence below {MIN_VALID_ABORT_MS} ms, not used: {discarded}.")
    if server is not None:
        failed = Counter(code for _, code in server.turns if code != "ok")
        codes = ", ".join(f"{code} {n}" for code, n in sorted(failed.items())) or "none"
        lines.append(f"- Turns that did not end with ok: {codes}.")
        if server.latencies_ms:
            middle = sorted(server.latencies_ms)[len(server.latencies_ms) // 2]
            lines.append(f"- Time to the first sound on the server, median: {middle} ms.")
        lines.append(f"- Error lines in the server log: {server.errors}.")
    lines += [f"- {_clock(b.t)} board restart: {b.reason}." for b in board.boots]
    lines += [f"- {_clock(c.t)} crash message: `{c.text}`." for c in board.crashes]
    lines += [f"- {_clock(a)} no serial port for {b - a:.0f} s." for a, b in _port_gaps(events)]
    lines += [f"- {_clock(e.t)} {e.text}." for e in events if e.kind == RESTART_FAILED]
    return lines


def build_report(events_text: str, server_text: str | None) -> tuple[str, str]:
    """The Markdown report and its verdict. server_text None means that there is no log."""
    events = parse_events(events_text)
    if not events:
        raise ValueError(f"{EVENTS_FILE} holds no events")
    start, end = events[0].t, events[-1].t
    board = read_board(events)
    server = None if server_text is None else read_server(server_text, start, end)
    checks = run_checks(events, board, server)
    result = verdict(checks)
    rows = [f"| {c.name} | {c.target} | {c.measured} | {c.result} |" for c in checks]
    lines = [
        f"# Soak report: {result}",
        "",
        f"From {_clock(start)} to {_clock(end)} UTC.",
        "",
        "| Check | Target | Measured | Result |",
        "|---|---|---|---|",
        *rows,
        "",
        "## Details",
        "",
        *_details(events, board, server),
    ]
    return "\n".join(lines) + "\n", result


def report_folder(folder: Path) -> tuple[str, str]:
    server = folder / SERVER_FILE
    return build_report(
        (folder / EVENTS_FILE).read_text(encoding="utf-8"),
        server.read_text(encoding="utf-8", errors="replace") if server.exists() else None,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ota_server.soak_report")
    parser.add_argument("folder", type=Path, help="output folder of ota_server.soak_run")
    args = parser.parse_args(argv)
    try:
        text, _ = report_folder(args.folder)
    except (OSError, ValueError) as exc:
        print(f"cannot read the run: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
