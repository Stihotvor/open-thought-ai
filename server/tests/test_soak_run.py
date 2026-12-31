"""Soak run (issue #41): a pseudo terminal plays the board, a small script plays docker."""

import json
import os
import pty
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from ota_server import soak_report as sr
from ota_server import soak_run
from ota_server.soak_run import BoardReader, EventLog, LineSplitter, RunConfig, record

HEAP_LINE = b"\x1b[0;32mI (900) app: free heap 1, largest block 1, minimum ever 50000\x1b[0m\r\n"
DOCKER = """
import sys
from pathlib import Path
with Path(__file__).with_name("calls").open("a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "logs":
    print("2099-01-01T00:00:00.000000000Z hello")
sys.exit(int(Path(__file__).with_name("code").read_text()))
"""


@dataclass
class Board:
    """The board's end of the serial line, behind a path that can vanish and come back."""

    path: Path
    fd: int = -1

    def plug(self) -> None:
        self.fd, device = pty.openpty()
        self.path.unlink(missing_ok=True)
        self.path.symlink_to(os.ttyname(device))
        self._device = device

    def unplug(self) -> None:
        self.path.unlink()
        os.close(self._device)
        os.close(self.fd)
        self.fd = -1

    def write(self, data: bytes) -> None:
        os.write(self.fd, data)


@pytest.fixture
def board(tmp_path: Path) -> Iterator[Board]:
    made = Board(tmp_path / "ttyBoard")
    made.plug()
    yield made
    if made.fd >= 0:
        made.unplug()


@pytest.fixture
def cfg(tmp_path: Path, board: Board) -> RunConfig:
    script = tmp_path / "docker.py"
    script.write_text(DOCKER)
    (tmp_path / "code").write_text("0")
    out = tmp_path / "out"
    out.mkdir()
    return RunConfig(str(board.path), out, 1.0, (), (sys.executable, str(script)))


def events(folder: Path) -> list[tuple[str, str]]:
    lines = (folder / sr.EVENTS_FILE).read_text().splitlines()
    return [(e["kind"], e["text"]) for e in map(json.loads, lines)]


def poll_until(reader: BoardReader, done: Callable[[], bool]) -> None:
    limit = time.monotonic() + 10
    while not done():
        assert time.monotonic() < limit, "the reader did not get there"
        reader.poll(0.05)


def test_lines_are_joined_and_cleaned() -> None:
    lines = LineSplitter()
    assert lines.feed(b"\x1b[0;32mI (12) app: st") == []
    assert lines.feed(b"arted\x1b[0m\r\n\r\nnext\xff\x07\nres") == [
        "I (12) app: started",
        "next\ufffd",
    ]
    assert lines.flush() == ["res"]
    assert lines.flush() == []


def test_noise_without_a_line_end_is_cut() -> None:
    assert LineSplitter().feed(b"x" * 2001) == ["x" * 2001]


def test_restart_times() -> None:
    assert soak_run.restart_times(24 * 3600) == (12 * 3600, 24 * 3600 - 600)
    assert soak_run.restart_times(600) == (300,)


def test_the_reader_opens_a_lost_port_again(
    cfg: RunConfig, board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(soak_run, "REOPEN_S", 0.01)
    with (cfg.out / sr.EVENTS_FILE).open("w") as file:
        reader = BoardReader(cfg.port, EventLog(file, time.time))
        board.write(b"one\ntw")
        poll_until(reader, lambda: (sr.LINE, "one") in events(cfg.out))
        board.unplug()
        poll_until(reader, lambda: (sr.PORT_LOST, "") in events(cfg.out))
        reader.poll(0.01)  # still away: no event
        board.plug()
        poll_until(reader, lambda: events(cfg.out)[-1] == (sr.PORT_OPEN, ""))
        board.write(b"three\n")
        poll_until(reader, lambda: (sr.LINE, "three") in events(cfg.out))
        reader.close()
    assert events(cfg.out) == [
        (sr.PORT_OPEN, ""),
        (sr.LINE, "one"),
        (sr.LINE, "tw"),
        (sr.PORT_LOST, ""),
        (sr.PORT_OPEN, ""),
        (sr.LINE, "three"),
    ]


def test_a_run_restarts_the_server_and_writes_the_report(
    cfg: RunConfig, board: Board, capsys: pytest.CaptureFixture[str]
) -> None:
    board.write(HEAP_LINE)
    assert soak_run.run(replace(cfg, restarts=(0.1,))) == soak_run.EXIT_INCOMPLETE
    kinds = [kind for kind, _ in events(cfg.out)]
    assert kinds == [sr.START, sr.PORT_OPEN, sr.LINE, sr.RESTART, sr.RESTARTED, sr.END]
    calls = (cfg.out.parent / "calls").read_text().splitlines()
    assert calls[0] == "restart server"
    assert calls[1].startswith("logs --no-color --no-log-prefix --timestamps --since 20")
    assert calls[1].endswith("Z server")
    assert "hello" in (cfg.out / sr.SERVER_FILE).read_text()
    report = (cfg.out / soak_run.REPORT_FILE).read_text()
    assert report.startswith("# Soak report: INCOMPLETE")
    assert report in capsys.readouterr().out


def test_a_failed_docker_command_is_recorded(
    cfg: RunConfig, capsys: pytest.CaptureFixture[str]
) -> None:
    (cfg.out.parent / "code").write_text("3")
    soak_run.run(replace(cfg, restarts=(0.0,)))
    assert (sr.RESTART_FAILED, "server restart failed (exit code 3)") in events(cfg.out)
    assert not (cfg.out / sr.SERVER_FILE).exists()
    assert "cannot read the server log" in capsys.readouterr().err


def test_a_missing_docker_command_is_recorded(cfg: RunConfig) -> None:
    soak_run.run(replace(cfg, seconds=0.2, restarts=(0.0,), compose=("/no/docker",)))
    assert (sr.RESTART_FAILED, "server restart failed (FileNotFoundError)") in events(cfg.out)
    assert not (cfg.out / sr.SERVER_FILE).exists()


def test_the_end_waits_for_a_running_restart(cfg: RunConfig) -> None:
    slow = (sys.executable, "-c", "import time; time.sleep(0.5)")
    record(replace(cfg, seconds=0.2, restarts=(0.0,), compose=slow), time.time)
    assert [kind for kind, _ in events(cfg.out)][-2:] == [sr.RESTARTED, sr.END]


def test_a_stop_signal_still_gives_a_report(cfg: RunConfig, board: Board) -> None:
    """A real process: SIGTERM ends it with a report and the exit code of an open run."""
    out = cfg.out.parent / "stopped"
    env = {**os.environ, "PATH": "/nonexistent"}  # no docker
    command = [sys.executable, "-m", "ota_server.soak_run", "--port", cfg.port, "--out", str(out)]
    process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL)
    limit = time.monotonic() + 20
    while not (out / sr.EVENTS_FILE).exists() or len(events(out)) < 2:
        assert time.monotonic() < limit and process.poll() is None
        time.sleep(0.05)
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=20) == soak_run.EXIT_INCOMPLETE
    assert events(out)[-1] == (sr.END, "")
    assert (out / soak_run.REPORT_FILE).exists()


def test_main_errors(cfg: RunConfig, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old = signal.getsignal(signal.SIGTERM)
    try:
        assert soak_run.main(["--port", str(tmp_path / "none"), "--out", str(tmp_path / "a")]) == 2
        plain = tmp_path / "plain"
        plain.write_text("")
        assert soak_run.main(["--port", str(plain), "--out", str(tmp_path / "b")]) == 2
        assert "is not a serial port" in capsys.readouterr().err
        (cfg.out / sr.EVENTS_FILE).write_text("keep")
        assert soak_run.main(["--port", cfg.port, "--out", str(cfg.out)]) == 2
        assert (cfg.out / sr.EVENTS_FILE).read_text() == "keep"
    finally:
        signal.signal(signal.SIGTERM, old)


def test_arguments() -> None:
    cfg = soak_run.parse_args(["--port", "p"])
    assert (cfg.seconds, cfg.restarts) == (86400, (43200, 85800))
    assert cfg.out.parent == Path("soak")
    assert soak_run.parse_args(["--port", "p", "--no-restart"]).restarts == ()
    for bad in ("0", "169", "nan"):
        with pytest.raises(SystemExit):
            soak_run.parse_args(["--port", "p", "--hours", bad])
