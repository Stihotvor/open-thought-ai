"""The long-term memory of one device: recall before a chat call, learn in quiet times.

Learning waits until nobody has talked for a while, then asks the chat model once for the
facts in all that was said. A local model answers one call at a time, so a new turn stops the
learning; it starts again after that turn. What is not learned yet is lost on a restart.

The memory never breaks a turn: a failure gives no facts and logs the class of the error only.
Facts and transcripts are never logged.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, Callable, Sequence
from datetime import UTC, datetime, timedelta

from ..providers import ModelClient, ProviderError
from ..ratelimit import DeadlineExceeded, RateLimited, TurnBudget
from .facts import facts_note, learn_messages, parse_facts
from .store import Fact, QdrantStore, StoreError

log = logging.getLogger(__name__)

OK = "ok"
UNAVAILABLE = "unavailable"
MODEL_CHANGED = "off: the embedding model changed, run ota-memory-reindex"

RECALL_S = 2.0  # the most that recall adds to a turn
LEARN_S = 120.0  # a CPU model is slow
MAX_RECALLED = 5  # facts per question
MAX_WAITING = 50  # user turns that wait to be learned; the oldest are dropped
FIRST_PURGE_S = 60.0
PURGE_EVERY_S = 86400.0
ERRORS = (StoreError, ProviderError, RateLimited, DeadlineExceeded, TimeoutError)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Memory:  # pylint: disable=too-many-instance-attributes
    def __init__(
        self,
        client: ModelClient,
        store: QdrantStore,
        language: str,
        *,
        idle_s: float,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.state = UNAVAILABLE
        self._client = client
        self._store = store
        self.language = language  # the English name; live_settings.py changes it
        self._idle_s = idle_s
        self._now = now
        self._lock = asyncio.Lock()  # checks and deletes the collection, one at a time
        self._said: list[str] = []
        self._turns = 0  # open turns
        self._task: asyncio.Task[None] | None = None
        self._deaf = False  # clear() came during a turn

    async def embed(self, texts: Sequence[str], deadline_s: float) -> list[list[float]]:
        return await self._client.embed(texts, TurnBudget(deadline_s=deadline_s))

    async def _open(self, size: int) -> bool:
        """Is the collection there, and made for this model? Creates it for a new device.
        Facts of another embedding model cannot be searched, so they turn the memory off."""
        async with self._lock:
            if self.state == UNAVAILABLE:
                names = await self._store.collections()
                ours = self._store.name in names
                others = [name for name in names if name != self._store.name]
                if others or (ours and await self._store.vector_size() != size):
                    self.state = MODEL_CHANGED
                    log.error("memory %s", self.state)
                    return False
                if not ours:
                    await self._store.create(size)
                self.state = OK
            return self.state == OK

    def _failed(self, action: str, exc: Exception) -> None:
        log.warning("memory %s failed (%s)", action, type(exc).__name__)
        if self.state == OK:
            self.state = UNAVAILABLE  # the next use checks the collection again

    async def check(self) -> None:
        """Find out the state, without a turn that needs it."""
        try:
            (vector,) = await self.embed(["ok"], LEARN_S)
            await self._open(len(vector))
        except ERRORS as exc:
            self._failed("check", exc)

    async def recall(self, question: str) -> str:
        """The note with the facts that fit the question. "" without facts or on a failure."""
        if self.state == MODEL_CHANGED:
            return ""
        try:
            async with asyncio.timeout(RECALL_S):
                (vector,) = await self.embed([question], RECALL_S)
                if not await self._open(len(vector)):
                    return ""
                return facts_note(await self._store.search(vector, MAX_RECALLED))
        except ERRORS as exc:
            self._failed("recall", exc)
            return ""

    def note(self, text: str) -> None:
        """Remember what the user said in this turn, to learn from it later."""
        if self.state != MODEL_CHANGED and not self._deaf:
            self._said = [*self._said, text][-MAX_WAITING:]

    def pause(self) -> None:
        """A turn begins: leave the models to it."""
        self._turns += 1
        self._stop()

    def resume(self) -> None:
        """A turn is over: learn after the quiet time. An interrupted turn can end after the
        next one has begun, so the open turns are counted."""
        self._turns -= 1
        self._deaf = self._deaf and self._turns > 0
        self._stop()
        if self._said and self._turns == 0:
            self._task = asyncio.create_task(self._learn_later())

    def _stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _learn_later(self) -> None:
        await asyncio.sleep(self._idle_s)
        try:
            await self.learn()
        except ERRORS as exc:  # the words stay for the next try
            self._failed("learning", exc)

    async def learn(self) -> None:
        """Store the facts of all that was said since the last time."""
        said = list(self._said)
        now = self._now()
        budget = TurnBudget(deadline_s=LEARN_S)
        messages = learn_messages(said, self.language, now)
        async with contextlib.aclosing(self._client.chat(messages, budget)) as parts:
            texts = parse_facts("".join([part async for part in parts]))
        if texts:
            vectors = await self.embed(texts, LEARN_S)
            if await self._open(len(vectors[0])):
                await self._store.add([Fact(text, now) for text in texts], vectors)
        del self._said[: len(said)]
        log.info("memory learned %d facts from %d turns", len(texts), len(said))

    async def clear(self) -> None:
        """Forget everything: the words not learned yet and all collections of this device.
        Raises StoreError when Qdrant did not delete them."""
        self._said = []
        self._deaf = self._turns > 0  # a turn from before this call teaches nothing
        task = self._task
        self._stop()
        if task is not None:
            await asyncio.wait([task])  # so it stores nothing after the delete
        async with self._lock:
            self.state = UNAVAILABLE
            for name in await self._store.collections():
                await self._store.drop(name)
        log.info("memory cleared")
        await self.check()

    async def purge(self, days: int) -> None:
        """Delete the facts older than this number of days."""
        await self._store.delete_before(self._now() - timedelta(days=days))

    async def run(self, read_days: Callable[[], int]) -> None:
        """Check the memory, then purge it once a day. Runs until it is cancelled."""
        await self.check()
        await asyncio.sleep(FIRST_PURGE_S)
        while True:
            try:
                if self.state == OK:
                    await self.purge(await asyncio.to_thread(read_days))
            except Exception as exc:  # pylint: disable=broad-exception-caught  # try tomorrow
                self._failed("purge", exc)
            await asyncio.sleep(PURGE_EVERY_S)

    @contextlib.asynccontextmanager
    async def running(self, read_days: Callable[[], int]) -> AsyncGenerator[None]:
        """The background work of the server's lifetime."""
        task = asyncio.create_task(self.run(read_days))
        try:
            yield
        finally:
            self._stop()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
