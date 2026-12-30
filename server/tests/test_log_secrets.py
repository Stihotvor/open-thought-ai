"""Logging setup (issue #85): no secret value reaches an error text or a log line."""

import asyncio
import functools
import logging
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fakes import SPEECH
from pydantic import ValidationError
from pydantic_settings import BaseSettings
from uvicorn import Config
from uvicorn.lifespan.on import LifespanOn

from ota_server import latency_run, main, pipeline
from ota_server.audio import pcm_to_wav
from ota_server.config import Settings, get_settings
from ota_server.db import cli, retention_cli, setup_cli, voice_settings
from ota_server.db.audit_retention import run_audit_retention
from ota_server.db.check import _UrlOnly, check_revision
from ota_server.db.retention import run_retention
from ota_server.db.settings import DbSettings
from ota_server.db.setup_settings import SetupSettings
from ota_server.hub import steps
from ota_server.hub.confirm import Held
from ota_server.hub.device_source import DeviceSource
from ota_server.hub.hub import McpHub
from ota_server.hub.pending import PendingCalls
from ota_server.hub.types import CallCtx, ToolCall, ToolOutcome, ToolSpec
from ota_server.logsetup import LogSettings, configure_logging, load_log_settings
from ota_server.session import DeviceSession
from ota_server.timing import StageTimer

SECRET = "S3cretValue"


@pytest.fixture(autouse=True)
def required(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Valid required fields, and an empty working directory so no env file is read."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "0" * 64)
    monkeypatch.setenv("OTA_OWNER_DB_PASSWORD", "x")
    monkeypatch.setenv("OTA_APP_DB_PASSWORD", "x")


@pytest.mark.parametrize(
    ("cls", "field", "value"),
    [
        (Settings, "device_token_sha256", SECRET),
        (DbSettings, "device_id", SECRET),
        # Any string is a valid URL here, so only a wrong type fails.
        (_UrlOnly, "database_url", [SECRET]),
        (SetupSettings, "device_id", SECRET),
    ],
)
def test_bad_value_in_a_settings_class(cls: type[BaseSettings], field: str, value: object) -> None:
    with pytest.raises(ValidationError) as caught:
        cls.model_validate({field: value})
    assert SECRET not in str(caught.value)
    assert field in str(caught.value)


@pytest.mark.parametrize(
    ("variable", "message"),
    [
        ("OTA_WEB_TRUSTED_PROXIES", "must be a comma list of IP addresses or CIDR ranges"),
        ("OTA_WEB_ALLOWED_CLIENTS", "must be a comma list of IP addresses"),
    ],
)
def test_bad_proxy_or_client_list(
    monkeypatch: pytest.MonkeyPatch, variable: str, message: str
) -> None:
    monkeypatch.setenv(variable, SECRET)
    with pytest.raises(ValidationError) as caught:
        Settings()  # type: ignore[call-arg]  # values come from the environment
    assert SECRET not in str(caught.value)
    assert message in str(caught.value)


# --- entry points and failure paths (T3) ---

SRC = Path(__file__).resolve().parent.parent / "src"
DB_URL = "postgresql+psycopg://user:pw@db.example:5432/ota"


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("OTA_LOG_LEVEL", "OTA_LOG_FORMAT", "OTA_DATABASE_URL", "OTA_PIPELINE"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(params=["text", "json"])
def debug(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Level DEBUG, once per format."""
    monkeypatch.setenv("OTA_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("OTA_LOG_FORMAT", request.param)
    return str(request.param)


def load_db() -> DbSettings:
    return DbSettings()  # type: ignore[call-arg]


def boom(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError(SECRET)


def check_output(capsys: pytest.CaptureFixture[str], expected: str) -> None:
    out = capsys.readouterr()
    assert expected in out.err
    assert SECRET not in out.out + out.err


def test_no_other_logging_setup() -> None:
    found = [str(p) for p in SRC.rglob("*.py") if "basicConfig" in p.read_text(encoding="utf-8")]
    assert found == []


def latency_args(tmp_path: Path) -> list[str]:
    wav = tmp_path / "audio" / "en" / "p01.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    wav.write_bytes(pcm_to_wav(SPEECH))
    return ["--audio", str(tmp_path / "audio"), "--lang", "en", "--out", str(tmp_path / "out")]


@pytest.mark.parametrize(
    ("start", "code"),
    [
        (lambda _tmp: cli.main([], migrate_fn=boom), 1),
        (lambda _tmp: setup_cli.main([], setup_fn=boom), 1),
        (lambda _tmp: retention_cli.main([], load=boom), 1),
        (lambda tmp: latency_run.main(latency_args(tmp)), 2),
    ],
    ids=["migrate", "db-setup", "retention", "latency_run"],
)
def test_bad_log_setting_stops_a_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    start: Callable[[Path], int],
    code: int,
) -> None:
    monkeypatch.setenv("OTA_LOG_FORMAT", "xml")
    assert start(tmp_path) == code
    err = capsys.readouterr().err
    assert "OTA_LOG_FORMAT" in err
    assert "xml" not in err


def test_bad_log_setting_stops_create_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_LOG_FORMAT", "xml")
    with pytest.raises(ValueError, match="OTA_LOG_FORMAT") as caught:
        main.create_app()
    assert "xml" not in str(caught.value)


def test_db_setup_reads_log_settings_from_the_environment_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str | None] = []

    def spy(env_file: str | None) -> LogSettings:
        seen.append(env_file)
        return LogSettings()

    monkeypatch.setattr(setup_cli, "load_log_settings", spy)
    assert setup_cli.main([], load=lambda: None, setup_fn=lambda _s, **_k: []) == 0  # type: ignore[arg-type, return-value]
    assert seen == [None]


def test_latency_run_logger_and_floor(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    async def fake(cfg: latency_run.RunConfig) -> int:
        latency_run.log.info("progress of %s", cfg.lang)
        return 0

    monkeypatch.setattr(latency_run, "run_from_env", fake)
    assert latency_run.main(latency_args(tmp_path)) == 0
    assert "INFO ota_server.latency_run progress of en" in capsys.readouterr().err
    assert logging.getLogger().level == logging.WARNING


def run_lifespan() -> None:
    async def scenario() -> None:
        lifespan = LifespanOn(Config(main.create_app(), log_config=None))
        await lifespan.startup()
        assert lifespan.should_exit

    asyncio.run(scenario())


def refuse_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_PIPELINE", "voice")
    roles = {"OTA_CHAT_MODEL": "m", "OTA_MODEL_BASE_URL": f"http://{SECRET}.example"}
    monkeypatch.setattr(main, "model_env", lambda: roles)


def refuse_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_DATABASE_URL", DB_URL)
    monkeypatch.setattr(voice_settings, "make_engine", boom)


def refuse_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    def check() -> None:
        check_revision(DbSettings(), connect=boom)  # type: ignore[call-arg]

    monkeypatch.setenv("OTA_DATABASE_URL", DB_URL)
    monkeypatch.setattr(main, "check_startup", check)


@pytest.mark.parametrize("refuse", [refuse_config, refuse_voice, refuse_revision])
def test_startup_refused(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    debug: str,
    refuse: Callable[[pytest.MonkeyPatch], None],
) -> None:
    monkeypatch.setattr(main, "check_startup", lambda: None)
    refuse(monkeypatch)
    run_lifespan()
    check_output(capsys, "startup refused:")


def test_other_lifespan_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], debug: str
) -> None:
    monkeypatch.setattr(main, "check_startup", boom)
    run_lifespan()
    out = capsys.readouterr().err
    assert "lifespan failed" in out
    assert "Traceback (most recent call last):" in out and "RuntimeError" in out
    assert SECRET not in out


@pytest.mark.parametrize(
    "variable",
    ["OTA_DEVICE_TOKEN_SHA256", "OTA_WEB_ALLOWED_CLIENTS", "OTA_ADMIN_PASSWORD_HASH"],
)
def test_no_secret_in_a_create_app_failure(monkeypatch: pytest.MonkeyPatch, variable: str) -> None:
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv(variable, SECRET)
    with pytest.raises(ValueError) as caught:
        main.create_app()
    assert SECRET not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize(
    ("start", "expected"),
    [
        (lambda: cli.main([], load=boom), "cannot load the database settings"),
        (lambda: cli.main([], migrate_fn=boom, load=load_db), "migration failed"),
        (lambda: setup_cli.main([], load=boom), "cannot load the setup settings"),
        (lambda: setup_cli.main([], setup_fn=boom), "setup failed"),
        (lambda: retention_cli.main([], load=boom), "cannot load the database settings"),
    ],
    ids=["migrate-load", "migrate", "setup-load", "setup", "retention-load"],
)
def test_cli_failure_has_no_secret(
    capsys: pytest.CaptureFixture[str], debug: str, start: Callable[[], int], expected: str
) -> None:
    assert start() == 1
    check_output(capsys, expected)


def test_failed_retention_phase(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], debug: str
) -> None:
    monkeypatch.setenv("OTA_DATABASE_URL", DB_URL)
    phases = {"run_retention": run_retention, "run_audit_retention": run_audit_retention}
    for name, run in phases.items():
        monkeypatch.setattr(retention_cli, name, functools.partial(run, connect=boom))
    assert retention_cli.main([]) == 1
    check_output(capsys, "cannot connect (RuntimeError)")


def test_latency_run_config_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    debug: str,
) -> None:
    env = {"OTA_CHAT_MODEL": "m", "OTA_MODEL_BASE_URL": f"http://{SECRET}.example"}
    monkeypatch.setattr(latency_run, "model_env", lambda: env)
    assert latency_run.main(latency_args(tmp_path)) == 2
    check_output(capsys, "config error:")


class FailingPipeline:
    turns = 1

    def __init__(self, *_args: Any) -> None:
        pass

    def __call__(self, *_args: Any, **_kwargs: Any) -> Any:
        boom()


def test_latency_run_turn_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    debug: str,
) -> None:
    monkeypatch.setattr(latency_run, "voice_roles", lambda _env, _language: {})
    monkeypatch.setattr(latency_run, "ModelClient", lambda *_a: None)
    monkeypatch.setattr(latency_run, "VoicePipeline", FailingPipeline)
    assert latency_run.main(latency_args(tmp_path)) == 0
    check_output(capsys, "turn failed: RuntimeError")


# --- each log.exception and exc_info site in server/src ---


def timer_that_fails_after(good_calls: int) -> StageTimer:
    ticks = iter([1.0] * good_calls)

    def clock() -> float:
        return next(ticks, None) or boom()

    return StageTimer(clock)


def timing_latency() -> None:
    timer = timer_that_fails_after(1)
    timer.start()
    timer.latency_ms()


class FakeSocket:
    async def send_json(self, _msg: dict[str, Any]) -> None:
        pass


async def session_play() -> None:
    session = DeviceSession(FakeSocket())  # type: ignore[arg-type]
    queue: asyncio.Queue[Any] = asyncio.Queue()
    queue.put_nowait(RuntimeError(SECRET))
    await session.play(1, queue, [])


async def session_cancel_reply() -> None:
    session = DeviceSession(FakeSocket())  # type: ignore[arg-type]

    async def crash() -> None:
        boom()

    session.reply_task = asyncio.create_task(crash())
    await asyncio.sleep(0)
    await session.cancel_reply()


async def device_send() -> None:
    await DeviceSource(boom, PendingCalls()).call("set_face", {"face": "idle"})


class FailingSource:
    name = "src"
    timeout = 1.0

    def specs(self) -> list[ToolSpec]:
        return [ToolSpec("src", "go", "go", {"type": "object"}, confirm=False)]

    async def call(self, _tool: str, _args: dict[str, Any]) -> ToolOutcome:
        boom()
        raise AssertionError("unreachable")


FULL_NAME = FailingSource().specs()[0].full_name


async def confirm_hold() -> None:
    class Gate:
        hold = staticmethod(boom)

    steps._hold(Gate(), ToolCall("1", FULL_NAME, {}), CallCtx(turn=1))  # type: ignore[arg-type]


async def hub_confirmation() -> None:
    hub = McpHub([])
    hub.gate.claimed_by = lambda turn: True  # type: ignore[method-assign]
    hub.gate.pop = boom  # type: ignore[method-assign]
    await hub.turn_context(1).confirmation("yes")


async def hub_run() -> None:
    await McpHub([FailingSource()]).run(ToolCall("1", FULL_NAME, {}), CallCtx(turn=1))


async def hub_release() -> None:
    await McpHub([FailingSource()])._release(Held(FULL_NAME, {}, "1", 1))


@pytest.mark.parametrize(
    ("site", "expected"),
    [
        (lambda: pipeline._safe(boom), "timing failed"),
        (lambda: timer_that_fails_after(0).start(), "timing: start failed"),
        (lambda: timer_that_fails_after(0).mark("vad"), "timing: mark vad failed"),
        (timing_latency, "timing: latency failed"),
        (lambda: asyncio.run(session_play()), "reply failed"),
        (lambda: asyncio.run(session_cancel_reply()), "reply task failed"),
        (lambda: asyncio.run(device_send()), "could not send tool call"),
        (lambda: asyncio.run(confirm_hold()), "confirm step failed"),
        (lambda: asyncio.run(hub_confirmation()), "confirmation failed"),
        (lambda: asyncio.run(hub_run()), f"tool call {FULL_NAME} failed"),
        (lambda: asyncio.run(hub_release()), f"released tool call {FULL_NAME} failed"),
    ],
)
def test_logged_exception_has_no_secret(
    capsys: pytest.CaptureFixture[str], debug: str, site: Callable[[], object], expected: str
) -> None:
    configure_logging(load_log_settings(None))
    site()
    check_output(capsys, expected)
