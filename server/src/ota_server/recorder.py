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
PAUSE_S = 30 * 60.0  # after this silence the next turn starts a new conversation


class Store(Protocol):
    """Blocking writes (db/history_write.py): they run in a thread."""

    def add(self, conversation: UUID | None, turn: PlayedTurn) -> UUID: ...

    def end(self, conversation: UUID) -> None: ...


class TurnRecorder:
    """Conversations of one connection: a new one starts with the first turn and with the
    first turn after a pause, so the retention job never deletes recent turns with old ones."""

    def __init__(self, store: Store, pause_s: float = PAUSE_S) -> None:
        self._pause_s = pause_s
        self._store = store
        self._conversation: UUID | None = None
        # Each turn waits with the generation it was added in: forget() starts a new one.
        self._queue: asyncio.Queue[tuple[int, PlayedTurn] | None] = asyncio.Queue()
        self._generation = 0
        self._writing = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    def add(self, turn: PlayedTurn) -> None:
        if self._queue.qsize() >= MAX_WAITING:
            log.error("history turn dropped: %d turns wait for the database", MAX_WAITING)
            return
        self._queue.put_nowait((self._generation, turn))
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def forget(self) -> None:
        """Drop the turns that wait and leave the conversation. When it returns, no older turn
        can reach the database any more: a write that already runs has ended."""
        self._generation += 1
        async with self._writing:
            self._conversation = None

    async def close(self) -> None:
        """Save the turns that wait, then end the conversation."""
        if self._task is not None:
            self._queue.put_nowait(None)
            await self._task

    async def _run(self) -> None:
        while (item := await self._next()) is not None:
            generation, turn = item
            async with self._writing:
                if generation == self._generation:
                    await self._save(turn)
        await self._end()

    async def _save(self, turn: PlayedTurn) -> None:
        try:
            self._conversation = await asyncio.to_thread(self._store.add, self._conversation, turn)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.error("history turn not saved (%s)", type(exc).__name__)

    async def _next(self) -> tuple[int, PlayedTurn] | None:
        """The next turn, or None on close. A pause ends the open conversation."""
        try:
            return await asyncio.wait_for(self._queue.get(), self._pause_s)
        except TimeoutError:
            await self._end()
            return await self._queue.get()

    async def _end(self) -> None:
        conversation, self._conversation = self._conversation, None
        if conversation is None:
            return
        try:
            await asyncio.to_thread(self._store.end, conversation)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.error("history conversation not ended (%s)", type(exc).__name__)
