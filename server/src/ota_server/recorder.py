"""Saves the turns of one device connection in the background, in order.

A slow or broken database never delays or breaks a turn: the turn is then missing from the
History page, and the log holds the class name of the error only.
"""

import asyncio
import logging
from typing import Protocol
from uuid import UUID

from .reply import PlayedTurn

log = logging.getLogger(__name__)

MAX_WAITING = 50  # turns that wait for a slow database; more are dropped


class Store(Protocol):
    """Blocking writes (db/history_write.py): they run in a thread."""

    def add(self, conversation: UUID | None, turn: PlayedTurn) -> UUID: ...

    def end(self, conversation: UUID) -> None: ...


class TurnRecorder:
    """One conversation row per connection, made with its first turn."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._conversation: UUID | None = None
        self._queue: asyncio.Queue[PlayedTurn | None] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    def add(self, turn: PlayedTurn) -> None:
        if self._queue.qsize() >= MAX_WAITING:
            log.error("history turn dropped: %d turns wait for the database", MAX_WAITING)
            return
        self._queue.put_nowait(turn)
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def close(self) -> None:
        """Save the turns that wait, then end the conversation."""
        if self._task is not None:
            self._queue.put_nowait(None)
            await self._task

    async def _run(self) -> None:
        while (turn := await self._queue.get()) is not None:
            try:
                self._conversation = await asyncio.to_thread(
                    self._store.add, self._conversation, turn
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                log.error("history turn not saved (%s)", type(exc).__name__)
        if self._conversation is None:
            return
        try:
            await asyncio.to_thread(self._store.end, self._conversation)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.error("history conversation not ended (%s)", type(exc).__name__)
