"""Shared fixtures: undo the logging changes of each test."""

import logging
from collections.abc import Iterator

import pytest

from ota_server.logsetup import LogHandler

LEVEL_LOGGERS = ("", "ota_server", "httpx", "httpcore", "mcp")
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    levels = {name: logging.getLogger(name).level for name in LEVEL_LOGGERS}
    yield
    root = logging.getLogger()
    for handler in [h for h in root.handlers if isinstance(h, LogHandler)]:
        root.removeHandler(handler)
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)
    for name in UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
        logger.setLevel(logging.NOTSET)
    logging.captureWarnings(False)
