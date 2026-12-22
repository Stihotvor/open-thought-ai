"""Tests of the logging setup (issue #85), one per scenario of spec T1."""

import asyncio
import json
import logging
import re
import sys
import traceback

import pytest
from test_session import new_session

from ota_server.hub.hub import McpHub
from ota_server.hub.types import CallCtx, ToolCall
from ota_server.logsetup import (
    Format,
    LogHandler,
    LogSettings,
    configure_logging,
    load_log_settings,
    safe_traceback,
)

SECRET = "hunter2-secret"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTA_LOG_LEVEL", raising=False)
    monkeypatch.delenv("OTA_LOG_FORMAT", raising=False)


def _setup(log_format: Format = "text") -> None:
    configure_logging(LogSettings(log_format=log_format))


def _marked() -> list[LogHandler]:
    return [h for h in logging.getLogger().handlers if isinstance(h, LogHandler)]


def _level(name: str) -> int:
    return logging.getLogger(name).level


def test_levels_and_library_floors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_LOG_LEVEL", "debug")
    configure_logging(load_log_settings(None))
    assert _level("ota_server") == logging.DEBUG
    assert _level("") == logging.INFO
    for name in ("httpx", "httpcore", "mcp"):
        assert _level(name) == logging.WARNING


def test_library_floor_warning() -> None:
    configure_logging(LogSettings(), library_floor=logging.WARNING)
    assert _level("") == logging.WARNING
    assert _level("ota_server") == logging.INFO


def test_text_line(capsys: pytest.CaptureFixture[str]) -> None:
    _setup()
    logging.getLogger("ota_server.demo").info("hello %s", "world")
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \S+ INFO ota_server\.demo hello world", lines[0])


def test_every_record_is_json(capsys: pytest.CaptureFixture[str]) -> None:
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).addHandler(logging.StreamHandler())
        logging.getLogger(name).propagate = False
    _setup("json")
    message = 'first "quoted" żółć\nsecond\nthird'
    for name in ("ota_server.demo", "uvicorn", "uvicorn.error"):
        logging.getLogger(name).info(message)
    records = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert [r["logger"] for r in records] == ["ota_server.demo", "uvicorn", "uvicorn.error"]
    for record in records:
        assert set(record) == {"ts", "level", "logger", "msg"}
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", record["ts"])
        assert record["level"] == "INFO"
    assert records[0]["msg"] == message
    assert records[1]["msg"] == 'first "quoted" żółć [+2 lines cut]'
    assert records[2]["msg"] == records[1]["msg"]


def test_library_message_with_outer_newlines_only(capsys: pytest.CaptureFixture[str]) -> None:
    _setup("json")
    logging.getLogger("somelib").warning("\n\nonly line\n")
    assert json.loads(capsys.readouterr().err)["msg"] == "only line"


def _fail_inner() -> None:
    raise KeyError(SECRET)


def _fail_outer() -> None:
    try:
        _fail_inner()
    except KeyError as cause:
        error = RuntimeError(SECRET)
        error.add_note(SECRET)
        raise error from cause


@pytest.mark.parametrize("log_format", ["text", "json"])
def test_traceback_without_the_exception_message(
    log_format: Format, capsys: pytest.CaptureFixture[str]
) -> None:
    _setup(log_format)
    try:
        _fail_outer()
    except RuntimeError:
        logging.getLogger("ota_server.demo").exception("failed")
    output = capsys.readouterr().err
    if log_format == "json":
        assert len(output.splitlines()) == 1
        output = json.loads(output)["exc"]
    for part in ("KeyError", "RuntimeError", "test_logsetup.py", "raise KeyError(SECRET)"):
        assert part in output
    assert "raise error from cause" in output
    assert "direct cause" in output
    assert SECRET not in output


def _group() -> BaseException:
    return ExceptionGroup(SECRET, [ValueError(SECRET), TypeError(SECRET)])


def _context_chain() -> BaseException:
    error = ValueError(SECRET)
    error.__context__ = KeyError(SECRET)
    return error


def _cycle() -> BaseException:
    first, second = ValueError(SECRET), KeyError(SECRET)
    first.__cause__, second.__cause__ = second, first
    return first


def _long_chain() -> BaseException:
    error: BaseException = ValueError(SECRET)
    for _ in range(30):
        newer = ValueError(SECRET)
        newer.__cause__ = error
        error = newer
    return error


def test_chains_and_groups() -> None:
    group = safe_traceback(_group())
    assert "ExceptionGroup" in group
    assert re.search(r"^ +member 1:\n +ValueError$", group, re.MULTILINE)
    assert re.search(r"^ +member 2:\n +TypeError$", group, re.MULTILINE)
    context = safe_traceback(_context_chain())
    assert context.index("KeyError") < context.index("During handling") < context.index("Value")
    cycle = safe_traceback(_cycle())
    assert "(exception chain has a cycle)" in cycle
    long_chain = safe_traceback(_long_chain())
    assert "(more exceptions not shown)" in long_chain
    assert long_chain.splitlines().count("ValueError") == 20
    for text in (group, context, cycle, long_chain):
        assert SECRET not in text


def test_wide_group_stops_with_one_fixed_line() -> None:
    text = safe_traceback(ExceptionGroup("g", [ValueError(SECRET) for _ in range(50)]))
    assert text.count("ValueError") == 19
    assert text.count("(more exceptions not shown)") == 1


def test_suppressed_context_and_syntax_error_text() -> None:
    try:
        try:
            raise KeyError(SECRET)
        except KeyError:
            compile(f"{SECRET} =", "settings.py", "exec")
    except SyntaxError as error:
        text = safe_traceback(error)
        assert SECRET not in text
        error.__suppress_context__ = True
        assert "KeyError" not in safe_traceback(error).splitlines()


@pytest.mark.parametrize("log_format", ["text", "json"])
def test_empty_exc_info(log_format: Format, capsys: pytest.CaptureFixture[str]) -> None:
    _setup(log_format)
    logging.getLogger("ota_server.demo").info("plain", exc_info=True)
    output = capsys.readouterr().err
    assert len(output.splitlines()) == 1
    assert "Traceback" not in output
    assert '"exc"' not in output


def test_cached_exc_text_and_stack_info_are_not_written(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _setup()
    try:
        raise ValueError(SECRET)
    except ValueError:
        record = logging.LogRecord("ota_server", 40, "f.py", 1, "failed", None, sys.exc_info())
    record.exc_text = SECRET
    record.stack_info = SECRET
    _marked()[0].handle(record)
    assert SECRET not in capsys.readouterr().err
    assert record.exc_text == SECRET


def test_access_log_stays_off(capsys: pytest.CaptureFixture[str]) -> None:
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    _setup()
    access.info("GET /")
    assert capsys.readouterr().err == ""


def test_access_log_with_handlers_is_taken_over(capsys: pytest.CaptureFixture[str]) -> None:
    access = logging.getLogger("uvicorn.access")
    access.addHandler(logging.NullHandler())
    access.propagate = False
    _setup()
    access.warning("GET /")
    assert access.handlers == []
    assert "uvicorn.access GET /" in capsys.readouterr().err


def test_repeat_call() -> None:
    other = logging.NullHandler()
    root = logging.getLogger()
    root.addHandler(other)
    try:
        _setup()
        _setup()
        assert len(_marked()) == 1
        assert other in root.handlers
    finally:
        root.removeHandler(other)


def test_bad_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_LOG_LEVEL", "secret-value")
    monkeypatch.setenv("OTA_LOG_FORMAT", "secret-value")
    with pytest.raises(ValueError) as caught:
        load_log_settings(None)
    assert type(caught.value) is ValueError
    message = str(caught.value)
    for part in ("OTA_LOG_LEVEL", "DEBUG, INFO, WARNING, ERROR", "OTA_LOG_FORMAT", "text, json"):
        assert part in message
    formatted = "".join(traceback.format_exception(caught.value))
    assert "secret-value" not in formatted.lower()


def test_empty_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_LOG_LEVEL", "")
    monkeypatch.setenv("OTA_LOG_FORMAT", "")
    settings = load_log_settings(None)
    assert (settings.log_level, settings.log_format) == ("INFO", "text")


@pytest.mark.parametrize("log_format", ["text", "json"])
def test_record_that_cannot_be_formatted(
    log_format: Format, capsys: pytest.CaptureFixture[str]
) -> None:
    _setup(log_format)
    record = logging.LogRecord("ota_server.demo", 20, "f.py", 1, "n=%d", (SECRET,), None)
    _marked()[0].handle(record)
    output = capsys.readouterr().err
    assert len(output.splitlines()) == 1
    assert "ota_server.demo" in output
    assert SECRET not in output
    if log_format == "json":
        assert json.loads(output)["logger"] == "ota_server.demo"


def test_handle_error_survives_a_broken_stream() -> None:
    _setup()
    handler = _marked()[0]
    handler.stream = object()  # type: ignore[assignment]
    handler.handle(logging.LogRecord("ota_server", 20, "f.py", 1, "hi", None, None))


@pytest.mark.parametrize("char", ["\n", "\r", "\x0b", "\x1b", "\x85", "\u2028", "\u2029"])
def test_text_message_cannot_start_a_line(char: str, capsys: pytest.CaptureFixture[str]) -> None:
    _setup()
    logging.getLogger("ota_server.demo").info("a%s\tb", char)
    output = capsys.readouterr().err
    assert len(output.splitlines()) == 1
    assert output.endswith(f"ota_server.demo a{repr(char)[1:-1]}\tb\n")


FORGED = "x\n2026-01-01 00:00:00,000 ERROR ota_server.gateway forged"


def test_message_type_from_the_device_gives_one_line(capsys: pytest.CaptureFixture[str]) -> None:
    _setup()
    asyncio.run(new_session().handle_text({"type": FORGED}))
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert r"ignored message type x\n2026" in lines[0]


def test_tool_name_from_the_model_gives_one_line(capsys: pytest.CaptureFixture[str]) -> None:
    _setup()
    asyncio.run(McpHub([]).run(ToolCall("c1", FORGED, {}), CallCtx()))
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert r"tool call x\n2026" in lines[0]
