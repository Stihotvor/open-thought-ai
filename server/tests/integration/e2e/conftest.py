"""Fixtures of the end-to-end tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from ..pg_support import AppInstance
from .fake_models import FakeModels, serve_models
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
