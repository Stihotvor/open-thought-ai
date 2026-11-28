"""Offline checks of the db setup guide, data model, compose file and env example (T5)."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "docs" / "guides" / "db-setup.md"
MODEL = REPO / "docs" / "data-model.md"
COMPOSE = REPO / "compose.yaml"
ENV_EXAMPLE = REPO / ".env.example"
ALEMBIC = REPO / "docs" / "design" / "alembic-migrations" / "decision.md"

GUIDE_TEXT = (
    "ota-db-setup",
    "OTA_ADMIN_DATABASE_URL",
    "OTA_OWNER_DATABASE_URL",
    "OTA_APP_DATABASE_URL",
    "OTA_OWNER_DB_PASSWORD",
    "OTA_APP_DB_PASSWORD",
    "--rotate-passwords",
    "REVOKE CONNECT ON DATABASE",
    "REVOKE ALL ON SCHEMA public FROM PUBLIC",
    "Teardown",
    "DROP OWNED BY",
    "DROP SCHEMA",
    "DROP ROLE",
    "Dev recovery",
    "TEMPORARY",
    "One DEVICE_ID per cluster",
    "pooler",
    "CREATEROLE",
)
MODEL_TEXT = (
    "ota_<device_id>_owner",
    "ota_<device_id>_app",
    "ALTER DEFAULT PRIVILEGES",
    "statement_timeout=10s",
    "idle_in_transaction_session_timeout=30s",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _service(compose: str, name: str) -> str:
    return compose.split(f"\n  {name}:\n", 1)[1].split("\n\n", 1)[0]


@pytest.mark.parametrize("text", GUIDE_TEXT)
def test_guide_has_text(text: str) -> None:
    assert text in _read(GUIDE)


def test_guide_has_two_revoke_statements() -> None:
    assert len(re.findall(r"^REVOKE ", _read(GUIDE), re.MULTILINE)) == 2


@pytest.mark.parametrize("text", MODEL_TEXT)
def test_data_model_has_text(text: str) -> None:
    assert text in _read(MODEL)


def test_migrate_uses_the_owner_url() -> None:
    block = _service(_read(COMPOSE), "migrate")
    assert "OTA_DATABASE_URL: ${OTA_OWNER_DATABASE_URL:?" in block


def test_server_uses_the_app_url() -> None:
    block = _service(_read(COMPOSE), "server")
    assert "OTA_DATABASE_URL: ${OTA_APP_DATABASE_URL:?" in block


def test_env_example_has_both_urls() -> None:
    text = _read(ENV_EXAMPLE)
    assert re.search(r"^OTA_OWNER_DATABASE_URL=\S*_owner:", text, re.MULTILINE)
    assert re.search(r"^OTA_APP_DATABASE_URL=\S*_app:", text, re.MULTILINE)


def test_alembic_open_item_is_closed() -> None:
    text = _read(ALEMBIC)
    assert "OPEN for #33" not in text
    assert "CLOSED (#33)" in text
    assert "docs/design/role-schema-setup/decision.md" in text
