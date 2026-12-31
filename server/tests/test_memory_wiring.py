"""The long-term memory in the app: settings, Status page model, reindex command."""

from collections.abc import Iterator

import httpx
import pytest
from fake_endpoint import make_client
from fake_qdrant import FakeQdrant
from model_env import ENDPOINTS

from ota_server import main
from ota_server.config import get_settings
from ota_server.db.retention import DEFAULT_MEMORY_DAYS, memory_days
from ota_server.db.settings import DbSettings
from ota_server.endpoints import ConfigError
from ota_server.memory import reindex_cli
from ota_server.web.views_live import build_status

EMBED = {**ENDPOINTS, "OTA_EMBEDDINGS_MODEL": "embed"}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("OTA_DEVICE_ID", "kitchen")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "0" * 64)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _never(_req: httpx.Request) -> httpx.Response:
    raise AssertionError("no call expected")


def test_memory_is_off_without_a_qdrant_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "model_env", lambda: EMBED)
    assert main.build_memory(get_settings(), "en", make_client(_never, EMBED)) is None


def test_memory_needs_the_embeddings_role(monkeypatch: pytest.MonkeyPatch) -> None:
    env = {**ENDPOINTS, "OTA_QDRANT_URL": "https://q.example.test"}
    monkeypatch.setattr(main, "model_env", lambda: env)
    with pytest.raises(ConfigError, match="OTA_EMBEDDINGS_MODEL"):
        main.build_memory(get_settings(), "en", make_client(_never, ENDPOINTS))
    client = make_client(_never, {**env, "OTA_EMBEDDINGS_MODEL": "embed"})
    assert main.build_memory(get_settings(), "en", client) is not None


def test_status_shows_the_memory() -> None:
    assert build_status("voice", "ok", [], []).memory == "off"
    assert build_status("voice", "ok", [], [], "unavailable").memory == "unavailable"


def test_memory_days_without_a_database() -> None:
    assert memory_days(DbSettings(device_id="t", database_url=None)) == DEFAULT_MEMORY_DAYS


def test_reindex_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(reindex_cli, "model_env", lambda: EMBED)
    assert reindex_cli.main([]) == 1
    assert "OTA_QDRANT_URL" in capsys.readouterr().err

    qdrant = FakeQdrant()

    def answer(req: httpx.Request) -> httpx.Response:
        if req.url.host == "q.example.test":
            return qdrant(req)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 2.0]}]})

    env = {**EMBED, "OTA_QDRANT_URL": "https://q.example.test"}
    monkeypatch.setattr(reindex_cli, "model_env", lambda: env)
    monkeypatch.setattr(reindex_cli, "make_http_client", lambda: make_client(answer, env).http)
    assert reindex_cli.main([]) == 0
    assert "reindexed 0 facts" in capsys.readouterr().out
    assert qdrant.sizes == {"ota_kitchen_mem_embed": 2}
