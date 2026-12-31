"""Soak report (issue #41): each check passes, fails or stays open for the right reason."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ota_server import soak_report as sr
from ota_server.timing import format_line

T0 = datetime(2026, 12, 31, 10, tzinfo=UTC).timestamp()
DAY = 24 * sr.HOUR
RESTART_AT = DAY - 600
Row = tuple[float, str, str]


def esp(at: float, text: str, booted: float = 0.0, level: str = "I") -> Row:
    """A board line at `at` seconds, from a board that started at `booted`."""
    return at, sr.LINE, f"{level} ({round((at - booted) * 1000)}) {text}"


def heap(at: float, minimum: int = 44_000) -> Row:
    return esp(at, f"app: free heap 51000, largest block 40000, minimum ever {minimum}")


def silence(at: float, ms: int) -> Row:
    return esp(at, f"app: barge-in: press to silence {ms} ms (+ debounce)")


GOOD: list[Row] = [
    (0, sr.START, ""),
    (0, sr.PORT_OPEN, ""),
    (2, sr.LINE, "rst:0x15 (USB_UART_CHIP_RESET),boot:0xd (SPI_FAST_FLASH_BOOT)"),
    esp(3, "app: started, provisioned", booted=2),
    esp(5, "app: free heap 51000, largest block 40000, minimum ever 45000", booted=2),
    *[silence(3600 + 60 * n, 95 + n) for n in range(10)],
    (RESTART_AT, sr.RESTART, ""),
    (RESTART_AT + 8, sr.RESTARTED, ""),
    heap(RESTART_AT + 20),
    (DAY, sr.END, ""),
]


def events_text(rows: list[Row]) -> str:
    ordered = sorted(rows, key=lambda row: row[0])
    return "".join(json.dumps({"t": T0 + t, "kind": k, "text": x}) + "\n" for t, k, x in ordered)


def server_line(at: float, message: str, level: str = "INFO", as_json: bool = False) -> str:
    stamp = datetime.fromtimestamp(T0 + at, UTC).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
    if as_json:
        body = json.dumps({"ts": "x", "level": level, "logger": "l", "msg": message})
    else:
        body = f"2026-12-31 10:00:00,000 {level} ota_server.pipeline {message}"
    return f"{stamp} {body}\n"


def server_text(ok: int = 100, as_json: bool = False) -> str:
    turns = [
        server_line(600 + 60 * n, format_line(n, "ok", 1000 + n, {"stt": 5}), as_json=as_json)
        for n in range(ok)
    ]
    return "".join(turns) + server_line(
        RESTART_AT + 9, "Started server process [1]", as_json=as_json
    )


def results(rows: list[Row], server: str | None = None) -> dict[str, tuple[str, str]]:
    events = sr.parse_events(events_text(rows))
    text = server_text() if server is None else server
    log = sr.read_server(text, events[0].t, events[-1].t)
    checks = sr.run_checks(events, sr.read_board(events), log)
    return {c.name: (c.result, c.measured) for c in checks}


CRASHES = "Board crashes and restarts"
RECONNECT = "Reconnect after a server restart"
HEAP = "Minimum free heap"
ABORT = "Button press to silence"
SERVER = "Server restarts that the script did not make"


@pytest.mark.parametrize("as_json", [False, True])
def test_a_good_day_passes(as_json: bool) -> None:
    text, verdict = sr.build_report(events_text(GOOD), server_text(as_json=as_json))
    assert verdict == sr.PASS, text
    assert text.startswith("# Soak report: PASS\n")
    assert "From 2026-12-31 10:00:00 to 2027-01-01 10:00:00 UTC." in text
    assert "| Round trips | at least 100 ok turns | 100 ok | PASS |" in text
    assert "| Minimum free heap | at least 40 KB | 43.0 KB | PASS |" in text
    assert "| Reconnect after a server restart | at most 60 s | 12 s | PASS |" in text


def test_a_short_run_is_incomplete() -> None:
    rows = [row for row in GOOD if row[0] < 7200] + [(7200.0, sr.END, "")]
    text, verdict = sr.build_report(events_text(rows), server_text())
    assert verdict == "INCOMPLETE"
    assert "| Run time | 24 h | 2.00 h | NOT MEASURED |" in text


def test_too_few_turns_leave_turns_and_heap_open() -> None:
    found = results(GOOD, server_text(ok=99))
    assert found["Round trips"] == (sr.OPEN, "99 ok")
    assert found[HEAP][0] == sr.OPEN


def test_only_ok_turns_count() -> None:
    failed = server_line(9000, format_line(7, "llm_failed", None, {}))
    text, verdict = sr.build_report(events_text(GOOD), server_text(ok=99) + failed)
    assert verdict == "INCOMPLETE"
    assert "Turns that did not end with ok: llm_failed 1." in text


def test_a_reset_line_after_the_start_fails() -> None:
    reset = (40_000.0, sr.LINE, "rst:0xc (RTC_SW_CPU_RST),boot:0xd (SPI_FAST_FLASH_BOOT)")
    after = esp(40_001, "app: started, provisioned", booted=40_000)
    text, verdict = sr.build_report(events_text([*GOOD, reset, after]), server_text())
    assert verdict == sr.FAIL
    assert "1 restarts, 0 crash messages" in text  # the uptime does not count it again
    assert "2026-12-31 21:06:40 board restart: 0xc (RTC_SW_CPU_RST)." in text


def test_an_uptime_that_starts_again_is_a_restart() -> None:
    rows = [row for row in GOOD if row[0] < RESTART_AT]
    rows += [esp(50_000, "app: started, provisioned", booted=49_999), (DAY, sr.END, "")]
    assert results(rows)[CRASHES] == (sr.FAIL, "1 restarts, 0 crash messages")


def test_a_line_that_comes_a_little_late_is_no_restart() -> None:
    late = esp(20_000, "link: connected", booted=sr.UPTIME_SLACK_S - 1)
    assert results([*GOOD, late])[CRASHES][0] == sr.PASS


def test_a_crash_message_fails() -> None:
    panic = (30_000.0, sr.LINE, "Guru Meditation Error: Core  0 panic'ed (Load access fault).")
    assert results([*GOOD, panic])[CRASHES] == (sr.FAIL, "0 restarts, 1 crash messages")


def test_a_silent_board_is_not_a_pass() -> None:
    rows = [row for row in GOOD if row[1] != sr.LINE]
    found = results(rows)
    assert found[CRASHES][0] == sr.OPEN
    assert found[HEAP][0] == sr.OPEN
    assert found[RECONNECT] == (sr.FAIL, "no reconnect")


@pytest.mark.parametrize(
    ("after", "result"), [(4.0, (sr.PASS, "0 s")), (68.0, (sr.PASS, "60 s")), (69.0, None)]
)
def test_reconnect_limit(after: float, result: tuple[str, str] | None) -> None:
    """The restart command ends 8 s after its start: the time counts from there."""
    rows = [row for row in GOOD if row[0] != RESTART_AT + 20]
    found = results([*rows, heap(RESTART_AT + after)])[RECONNECT]
    assert found == (result or (sr.FAIL, "61 s"))


def test_a_run_that_stops_right_after_a_restart_does_not_fail() -> None:
    rows = [row for row in GOOD if row[0] <= RESTART_AT + 8]
    found = results([*rows, (RESTART_AT + 30, sr.END, "")])
    assert found[RECONNECT][0] == sr.OPEN


def test_no_restart_leaves_the_reconnect_open() -> None:
    rows = [row for row in GOOD if row[1] not in (sr.RESTART, sr.RESTARTED)]
    failed = (RESTART_AT, sr.RESTART_FAILED, "server restart failed (exit code 1)")
    assert results([*rows, failed])[RECONNECT] == (
        sr.OPEN,
        "no server restart with enough time after it",
    )
    assert (
        "server restart failed (exit code 1)."
        in sr.build_report(events_text([*rows, failed]), None)[0]
    )


@pytest.mark.parametrize(("minimum", "result"), [(40_960, sr.PASS), (40_959, sr.FAIL)])
def test_heap_limit(minimum: int, result: str) -> None:
    assert results([*GOOD, heap(RESTART_AT + 100, minimum)])[HEAP][0] == result


@pytest.mark.parametrize(
    ("extra", "result"),
    [(silence(9000, 260), sr.PASS), (silence(9000, 261), sr.FAIL), (silence(9000, 11), sr.PASS)],
)
def test_abort_limit(extra: Row, result: str) -> None:
    assert results([*GOOD, extra])[ABORT][0] == result


def test_an_audio_gap_is_not_a_valid_abort() -> None:
    rows = [row for row in GOOD if "press to silence 95 ms" not in row[2]]
    assert results([*rows, silence(9000, 11)])[ABORT] == (sr.OPEN, "9 valid, highest 104 ms")


def test_a_reply_that_goes_on_after_the_press_fails() -> None:
    late = esp(9000, "app: barge-in: still playing after 500 ms", level="W")
    assert results([*GOOD, late])[ABORT][0] == sr.FAIL


def test_a_server_start_that_nobody_planned_fails() -> None:
    extra = server_line(5000, "Started server process [1]")
    assert results(GOOD, server_text() + extra)[SERVER] == (sr.FAIL, "1")


def test_server_lines_outside_the_run_do_not_count() -> None:
    old = server_line(-10, format_line(1, "ok", 5, {})) + "no timestamp\n\n"
    late = server_line(DAY + 10, "Started server process [1]")
    found = results(GOOD, old + server_text(ok=99) + late)
    assert found["Round trips"][1] == "99 ok"
    assert found[SERVER][0] == sr.PASS


def test_without_a_server_log_nothing_about_it_passes() -> None:
    text, verdict = sr.build_report(events_text(GOOD), None)
    assert verdict == "INCOMPLETE"
    assert text.count("no server log | NOT MEASURED") == 2


def test_details_show_errors_and_port_gaps() -> None:
    rows = [*GOOD, (100.0, sr.PORT_LOST, ""), (130.0, sr.PORT_OPEN, ""), (DAY, sr.PORT_LOST, "")]
    errors = server_line(700, "reply failed", "ERROR") + server_line(701, "x", "ERROR", True)
    text, _ = sr.build_report(events_text(rows), server_text() + errors)
    assert "Error lines in the server log: 2." in text
    assert "2026-12-31 10:01:40 no serial port for 30 s." in text
    assert "no serial port for 0 s." in text  # still lost at the end


def test_a_cut_last_line_is_dropped_and_a_damaged_middle_is_not() -> None:
    good = events_text(GOOD)
    assert len(sr.parse_events(good + '{"t": 1')) == len(GOOD)
    with pytest.raises(json.JSONDecodeError):
        sr.parse_events('{"t": 1\n' + good)


def test_main_reads_a_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert sr.main([str(tmp_path)]) == 2
    (tmp_path / sr.EVENTS_FILE).write_text("")
    assert sr.main([str(tmp_path)]) == 2
    (tmp_path / sr.EVENTS_FILE).write_text(events_text(GOOD))
    (tmp_path / sr.SERVER_FILE).write_text(server_text())
    assert sr.main([str(tmp_path)]) == 0
    assert "# Soak report: PASS" in capsys.readouterr().out


def test_the_report_reads_the_lines_that_the_firmware_writes() -> None:
    """A changed log text in the firmware would make a check silently empty."""
    source = (Path(__file__).resolve().parents[2] / "firmware/main/main.c").read_text()
    for text in (
        '"free heap %u, largest block %u, minimum ever %u"',
        '"barge-in: press to silence %d ms (+ debounce)"',
        '"barge-in: still playing after 500 ms"',
    ):
        assert text in source, text
