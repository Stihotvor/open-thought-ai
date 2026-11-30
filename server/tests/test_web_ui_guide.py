"""Offline checks of the web UI guide and the data model Pool line (T8)."""

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "docs" / "guides" / "web-ui.md"
MODEL = REPO / "docs" / "data-model.md"

GUIDE_TEXT = (
    "OTA_WEB_ENABLED=true",
    "OTA_WEB_ALLOWED_CLIENTS",
    "bridge gateway address",
    "SSH tunnel",
    "#36",
    "one worker",
    "indisvalid",
    "ix_conversation_last_activity_id",
    "moves up the list when it ends",
    "manual",
)


def _guide() -> str:
    return GUIDE.read_text(encoding="utf-8").replace("One worker", "one worker")


@pytest.mark.parametrize("text", GUIDE_TEXT)
def test_guide_has_text(text: str) -> None:
    assert text in _guide()


def test_guide_has_four_key_lines() -> None:
    terms = ("OTA_WEB_ALLOWED_CLIENTS", "one worker", "indisvalid", "SSH tunnel")
    count = sum(any(t in line for t in terms) for line in _guide().splitlines())
    assert count >= 4


def test_pool_line_names_web_connections() -> None:
    lines = [x for x in MODEL.read_text(encoding="utf-8").splitlines() if "Pool" in x]
    assert any("short-lived direct connections" in x and "web pages" in x for x in lines)
