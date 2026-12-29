"""The kept rest of a long reply, and the keyword that plays it."""

import asyncio
from contextlib import aclosing
from typing import Any

import pytest
from fakes import SPEECH, Endpoint, pipeline_for

from ota_server.continuation import KEEP_S, UnspokenText, is_continue
from ota_server.hub.types import ToolCall, ToolOutcome
from ota_server.pipeline import SentenceFeed


@pytest.mark.parametrize(
    ("text", "language", "expected"),
    [
        (" Continue. ", "en", True),
        ("Dalej!", "pl", True),
        ("Далі.", "uk", True),
        ("dalej", "en", False),
        ("continue the story", "en", False),
        ("continue", "de", False),
    ],
)
def test_only_the_exact_word_of_the_language_counts(
    text: str, language: str, expected: bool
) -> None:
    assert is_continue(text, language) is expected


def test_the_text_is_kept_for_five_minutes() -> None:
    now = [0.0]
    unspoken = UnspokenText(lambda: now[0])
    assert unspoken.get() == ()
    unspoken.keep(["a", "b"])
    now[0] = KEEP_S - 1
    assert unspoken.get() == ("a", "b")
    now[0] = KEEP_S
    assert unspoken.get() == ()


def test_an_unfinished_or_failed_chat_has_no_known_rest() -> None:
    feed = SentenceFeed()
    feed.put("One.")
    assert feed.unspoken() is None
    feed.end(RuntimeError())
    assert feed.unspoken() is None


def test_a_finished_chat_gives_the_sentences_not_taken() -> None:
    async def scenario() -> list[str] | None:
        feed = SentenceFeed()
        for sentence in ("One.", "Two.", "Three."):
            feed.put(sentence)
        feed.end()
        await feed.next()
        return feed.unspoken()

    assert asyncio.run(scenario()) == ["Two.", "Three."]


class AskingTools:
    """A turn whose reply may end with the question of a held call."""

    def __init__(self, question: str | None) -> None:
        self.question = question

    def list_tools(self) -> list[dict[str, Any]]:
        return []

    async def run(self, call: ToolCall) -> ToolOutcome:
        raise AssertionError(call)

    def awaits_answer(self) -> bool:
        return False

    async def confirmation(self, text: str) -> str | None:
        return None

    def held_question(self) -> str | None:
        return self.question


@pytest.mark.parametrize("question", [None, "Should I run it?"])
def test_a_cut_chunk_is_kept_unless_the_reply_asks_for_a_yes(question: str | None) -> None:
    pipeline = pipeline_for(Endpoint())

    async def cut_first_chunk() -> str:
        async with aclosing(pipeline(SPEECH, (), tools=AskingTools(question))) as chunks:
            async for chunk in chunks:
                await asyncio.sleep(0.05)  # the chat ends while the chunk plays
                assert chunk.keep_rest is not None
                chunk.keep_rest()
                return chunk.text
        raise AssertionError("no chunk")

    first = asyncio.run(cut_first_chunk())
    kept = pipeline.unspoken.get()
    assert kept[:1] == ((first,) if question is None else ())
