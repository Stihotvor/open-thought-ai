"""QA cases of the logging setup (issue #85), see docs/design/logging-setup/qa/cases.md."""

import asyncio
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from uvicorn import Config
from uvicorn.lifespan.on import LifespanOn

from ota_server import latency_run, main
from ota_server.audio import pcm_to_wav
from ota_server.config import get_settings
from ota_server.db import check, cli, retention_cli, setup_cli
from ota_server.db.settings import DbSettings
from ota_server.logsetup import configure_logging, load_log_settings

SRC = Path(__file__).resolve().parent.parent / "src"
TEXT = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} (DEBUG|INFO|WARNING|ERROR) (\S+) .*")


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """No OTA_ variable from the caller, valid required fields, an empty working directory."""
    for name in list(os.environ):
        if name.startswith("OTA_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "0" * 64)
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def command(*extra: str) -> list[str]:
    target = ["ota_server.main:create_app", "--factory", "--host", "127.0.0.1", "--port", "0"]
    return [sys.executable, "-m", "uvicorn", *target, *extra]


def child_env() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(SRC)}


@contextmanager
def server(tmp_path: Path, *extra: str) -> Iterator[tuple[str, dict[str, str]]]:
    """A real server on loopback. After the block, `output` holds stdout and stderr."""
    out, err = tmp_path / "stdout", tmp_path / "stderr"
    output: dict[str, str] = {}
    with out.open("w") as out_file, err.open("w") as err_file:
        process = subprocess.Popen(  # noqa: S603
            command(*extra), stdout=out_file, stderr=err_file, env=child_env()
        )
        try:
            deadline = time.monotonic() + 30
            found = None
            while found is None:
                assert process.poll() is None, err.read_text()
                assert time.monotonic() < deadline, err.read_text()
                time.sleep(0.05)
                found = re.search(r"running on (http://127\.0\.0\.1:\d+)", err.read_text())
            yield found.group(1), output
        finally:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=20)
            finally:
                process.kill()
    output["stdout"], output["stderr"] = out.read_text(), err.read_text()


def refused_start() -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        command(), capture_output=True, text=True, env=child_env(), timeout=30, check=False
    )


@pytest.mark.parametrize("value", [None, ""], ids=["qa_001_unset", "qa_009_empty"])
def test_qa_001_009_server_default_text_lines(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None
) -> None:
    if value is not None:
        monkeypatch.setenv("OTA_LOG_LEVEL", value)
        monkeypatch.setenv("OTA_LOG_FORMAT", value)
    with server(tmp_path) as (url, output):
        urllib.request.urlopen(f"{url}/healthz", timeout=10).close()  # noqa: S310
    assert output["stdout"].count("uvicorn.access") == 0
    # The access log goes to stdout unless uvicorn's takeover moves it: nothing may stay there.
    assert output["stdout"] == ""
    lines = output["stderr"].splitlines()
    matches = [TEXT.fullmatch(line) for line in lines]
    assert lines and all(matches), lines
    assert {"uvicorn.error", "ota_server.main"} <= {m.group(2) for m in matches if m}
    assert "DEBUG" not in {m.group(1) for m in matches if m}


def test_qa_002_level_any_case_with_library_floors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OTA_LOG_LEVEL", "dEbUg")
    configure_logging(load_log_settings(None))
    names = ("ota_server.qa", "somelib", "httpx", "httpcore", "mcp")
    for name in names:
        for level in (logging.DEBUG, logging.INFO, logging.WARNING):
            logging.getLogger(name).log(level, "x")
    seen = [line.split()[2:4] for line in capsys.readouterr().err.splitlines()]
    shown = {name: [level for level, logger in seen if logger == name] for name in names}
    assert shown == {
        "ota_server.qa": ["DEBUG", "INFO", "WARNING"],
        "somelib": ["INFO", "WARNING"],
        "httpx": ["WARNING"],
        "httpcore": ["WARNING"],
        "mcp": ["WARNING"],
    }


def test_qa_003_error_level_filters(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OTA_LOG_LEVEL", "ERROR")
    configure_logging(load_log_settings(None))
    logging.getLogger("ota_server.qa").warning("w1")
    logging.getLogger("ota_server.qa").error("e1")
    err = capsys.readouterr().err
    assert "e1" in err and "w1" not in err


def test_qa_004_fifty_records_parse_as_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OTA_LOG_FORMAT", "json")
    configure_logging(load_log_settings(None))
    names = ("ota_server.qa", "uvicorn", "uvicorn.error")
    messages = ("line1\nline2", 'say "hi"', "Привіт 世界")
    sent = [(names[i % 3], messages[(i // 3) % 3]) for i in range(50)]
    for name, message in sent:
        logging.getLogger(name).info(message)
    lines = capsys.readouterr().err.splitlines()
    records = [json.loads(line) for line in lines]
    assert len(records) == 50
    for record, (name, message) in zip(records, sent, strict=True):
        assert set(record) == {"ts", "level", "logger", "msg"}
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", record["ts"])
        assert record["logger"] == name
        if name == "ota_server.qa" or "\n" not in message:
            assert record["msg"] == message


def test_qa_006_long_chain_and_cycle_in_text(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(load_log_settings(None))
    chain: BaseException = ValueError("sk-SECRET-3")
    for _ in range(24):
        newer = ValueError("sk-SECRET-3")
        newer.__cause__ = chain
        chain = newer
    first, second = ValueError("sk-SECRET-3"), KeyError("sk-SECRET-3")
    first.__cause__, second.__cause__ = second, first
    for error, fixed, shown in (
        (chain, "(more exceptions not shown)", 20),
        (first, "(exception chain has a cycle)", 2),
    ):
        logging.getLogger("ota_server.qa").error("failed", exc_info=error)
        lines = capsys.readouterr().err.splitlines()
        assert lines.count(fixed) == 1
        assert sum(line in ("ValueError", "KeyError") for line in lines) == shown
        assert "sk-SECRET-3" not in "\n".join(lines)


def test_qa_007_multi_line_library_message(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(load_log_settings(None))
    logging.getLogger("somelib").warning("\nfirst\nsecond sk-SECRET-4\nthird\n")
    err = capsys.readouterr().err
    assert err.endswith(" WARNING somelib first [+2 lines cut]\n")
    assert "sk-SECRET-4" not in err


class ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def test_qa_008_app_created_twice(capsys: pytest.CaptureFixture[str]) -> None:
    other = ListHandler()
    logging.getLogger().addHandler(other)
    try:
        main.create_app()
        main.create_app()
        logging.getLogger("ota_server.qa").info("once")
    finally:
        logging.getLogger().removeHandler(other)
    assert capsys.readouterr().err.count("once") == 1
    assert other.messages == ["once"]


@pytest.mark.parametrize(
    ("start", "code"),
    [
        (lambda: cli.main([]), 1),
        (lambda: setup_cli.main([]), 1),
        (lambda: retention_cli.main([]), 1),
        (lambda: latency_run.main(["--audio", "a", "--lang", "en", "--out", "o"]), 2),
    ],
    ids=["migrate", "db_setup", "retention", "latency_run"],
)
def test_qa_010_bad_value_stops_a_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    start: Callable[[], int],
    code: int,
) -> None:
    monkeypatch.setenv("OTA_LOG_FORMAT", "xml-sk-SECRET-5")
    assert start() == code
    out = capsys.readouterr()
    assert "OTA_LOG_FORMAT must be one of text, json" in out.err
    assert "sk-secret-5" not in (out.out + out.err).lower()


def test_qa_010_bad_value_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_LOG_FORMAT", "xml-sk-SECRET-5")
    result = refused_start()
    assert result.returncode != 0
    assert "OTA_LOG_FORMAT must be one of text, json" in result.stderr
    assert "sk-secret-5" not in (result.stdout + result.stderr).lower()


def test_qa_011_record_that_cannot_be_formatted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OTA_LOG_FORMAT", "json")
    configure_logging(load_log_settings(None))
    logger = logging.getLogger("ota_server.qa")
    # pytest's own capture handlers raise on a bad record, so keep it on our handler only.
    root = logging.getLogger()
    others = [h for h in root.handlers if type(h).__name__ != "LogHandler"]
    for handler in others:
        root.removeHandler(handler)
    try:
        logger.error("%d", "sk-SECRET-6")
        logger.error("next")
    finally:
        for handler in others:
            root.addHandler(handler)
    err = capsys.readouterr().err
    assert "sk-SECRET-6" not in err
    first, second = [json.loads(line) for line in err.splitlines()]
    assert (first["logger"], first["msg"]) == ("ota_server.qa", "log record could not be formatted")
    assert second["msg"] == "next"


LATENCY_CHILD = """
import logging, runpy, sys
import ota_server.endpoints, ota_server.pipeline, ota_server.providers

def turn(self, *args, **kwargs):
    logging.getLogger("somelib").info("library-info-line")
    raise RuntimeError("x")

ota_server.endpoints.voice_roles = lambda env, language: {}
ota_server.providers.ModelClient = lambda *args: None
ota_server.pipeline.VoicePipeline.__call__ = turn
ota_server.pipeline.VoicePipeline.__init__ = lambda self, *args: setattr(self, "turns", 1)
sys.argv = ["latency_run", "--audio", "audio", "--lang", "en", "--out", "out"]
runpy.run_module("ota_server.latency_run", run_name="__main__")
"""


def test_qa_013_latency_run_as_module(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OTA_LOG_LEVEL", "INFO")
    wav = tmp_path / "audio" / "en" / "p01.wav"
    wav.parent.mkdir(parents=True)
    wav.write_bytes(pcm_to_wav(b"\x00\x00" * 1600))
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", LATENCY_CHILD],
        capture_output=True,
        text=True,
        env=child_env(),
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert " INFO ota_server.latency_run en p01: internal" in result.stderr
    assert "__main__" not in result.stderr
    assert "library-info-line" not in result.stderr


def test_qa_015_bad_proxy_list_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_WEB_TRUSTED_PROXIES", "10.0.0.0/8,sk-SECRET-8")
    result = refused_start()
    assert result.returncode != 0
    assert "must be a comma list of IP addresses or CIDR ranges" in result.stderr
    assert "sk-SECRET-8" not in result.stdout + result.stderr


class OldDatabase:
    """A connection to a database at another revision."""

    def execute(self, *_args: object) -> "OldDatabase":
        return self

    def scalar(self) -> str:
        return "0000_old"

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_qa_016_schema_mismatch_is_logged(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def startup() -> None:
        url = "postgresql+psycopg://user:pw@db.invalid:5432/ota"
        check.check_revision(
            DbSettings(database_url=url),  # type: ignore[call-arg, arg-type]
            connect=lambda _settings: OldDatabase(),  # type: ignore[arg-type, return-value]
        )

    monkeypatch.setattr(main, "check_startup", startup)

    async def scenario() -> None:
        lifespan = LifespanOn(Config(main.create_app(), log_config=None))
        await lifespan.startup()
        assert lifespan.should_exit and lifespan.startup_failed

    asyncio.run(scenario())
    lines = [TEXT.fullmatch(line) for line in capsys.readouterr().err.splitlines()]
    assert any(
        m and m.group(1) == "ERROR" and "ota_server.main startup refused:" in m.group(0)
        for m in lines
    ), lines


def test_qa_017_access_log_stays_off(tmp_path: Path) -> None:
    with server(tmp_path, "--no-access-log") as (url, output):
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"{url}/does-not-exist?token=sk-SECRET-9", timeout=10)  # noqa: S310
        assert caught.value.code == 404
    everything = output["stdout"] + output["stderr"]
    assert "sk-SECRET-9" not in everything
    assert "does-not-exist" not in everything
    assert "uvicorn.access" not in everything
