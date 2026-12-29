"""TurnRecorder: turns are saved in order, and a database error never reaches the session."""

import asyncio
from uuid import UUID, uuid4

import pytest

from ota_server.recorder import MAX_WAITING, TurnRecorder
from ota_server.reply import PlayedTurn


def played(question: str) -> PlayedTurn:
    return PlayedTurn(question, "reply", False)


class FakeStore:
    def __init__(self, broken: tuple[str, ...] = ()) -> None:
        self.broken = broken  # questions that fail, or "end"
        self.saved: list[tuple[UUID | None, str]] = []
        self.ended: list[UUID] = []
        self.conversation = uuid4()

    def add(self, conversation: UUID | None, turn: PlayedTurn) -> UUID:
        if turn.question in self.broken:
            raise OSError("secret detail")
        self.saved.append((conversation, turn.question))
        return self.conversation

    def end(self, conversation: UUID) -> None:
        if "end" in self.broken:
            raise OSError("secret detail")
        self.ended.append(conversation)


def record(store: FakeStore, *questions: str) -> None:
    async def run() -> None:
        recorder = TurnRecorder(store)
        for question in questions:
            recorder.add(played(question))
        await recorder.close()

    asyncio.run(run())


def test_turns_share_one_conversation_that_ends_on_close() -> None:
    store = FakeStore()
    record(store, "a", "b")
    assert store.saved == [(None, "a"), (store.conversation, "b")]
    assert store.ended == [store.conversation]


def test_no_turn_makes_no_conversation() -> None:
    store = FakeStore()
    record(store)
    assert (store.saved, store.ended) == ([], [])


def test_a_failed_write_is_logged_without_details(caplog: pytest.LogCaptureFixture) -> None:
    store = FakeStore(broken=("a", "end"))
    record(store, "a", "b")
    assert store.saved == [(None, "b")]
    assert "history turn not saved (OSError)" in caplog.text
    assert "history conversation not ended (OSError)" in caplog.text
    assert "secret detail" not in caplog.text


def test_only_failed_writes_end_nothing() -> None:
    store = FakeStore(broken=("a",))
    record(store, "a")
    assert store.ended == []


def test_a_full_queue_drops_the_turn(caplog: pytest.LogCaptureFixture) -> None:
    store = FakeStore()
    record(store, *(str(n) for n in range(MAX_WAITING + 1)))
    assert len(store.saved) == MAX_WAITING
    assert "history turn dropped" in caplog.text
