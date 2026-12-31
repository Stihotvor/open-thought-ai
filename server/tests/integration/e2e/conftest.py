"""Fixtures of the end-to-end tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, sync_playwright

from ..pg_support import AppInstance
from .fake_mcp import serve_mcp
from .fake_models import FakeModels, serve_models
from .real_browser import Tab, open_tab
from .stack import Stack


@pytest.fixture
def models() -> Iterator[FakeModels]:
    with serve_models() as running:
        yield running


@pytest.fixture
def stack(app_instance: AppInstance, models: FakeModels, tmp_path: Path) -> Iterator[Stack]:
    """A migrated database and a server that is not started: a test may set it up first."""
    built = Stack(app_instance, models, tmp_path)
    try:
        yield built
        # An unexpected exception in the server fails the test, also when the device saw nothing.
        assert "Traceback" not in (log := built.log()), log
    finally:
        built.stop()


@pytest.fixture
def server(stack: Stack) -> Stack:
    """The stack with the server running on default settings."""
    stack.start()
    return stack


@pytest.fixture
def mcp_url() -> Iterator[str]:
    with serve_mcp() as url:
        yield url


@pytest.fixture(scope="module")
def chromium() -> Iterator[Browser]:
    """Closed after the module: while Playwright runs, asyncio.run() fails in this thread."""
    with sync_playwright() as playwright:
        # channel: the full Chromium, not the smaller headless shell
        browser = playwright.chromium.launch(channel="chromium")
        yield browser
        browser.close()


@pytest.fixture
def tab(stack: Stack, chromium: Browser) -> Iterator[Tab]:
    """A tab with no cookies. A problem that the test does not expect fails the test."""
    with open_tab(chromium, stack) as opened:
        yield opened
        assert opened.problems == []
