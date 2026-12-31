"""What a session saves for the History page: failed turns, response time, model, tool calls."""

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from test_session import FakeSocket

from ota_server.hub.hub import McpHub
from ota_server.hub.types import CallCtx, ToolCall, ToolOutcome, ToolResult, ToolSpec
from ota_server.protocol import AUDIO_CHUNK, MAX_CREDIT, TurnError
from ota_server.reply import History, Notify, PlayedTurn, ReplyChunk, no_notify
from ota_server.session import DeviceSession

HEARD = "Who is my cat?"


class FakeRecorder:
    def __init__(self) -> None:
        self.turns: list[PlayedTurn] = []

    def add(self, turn: PlayedTurn) -> None:
        self.turns.append(turn)

    async def forget(self) -> None:
        self.turns.clear()


class Lamp:
    """A tool source with one tool that needs no yes."""

    name = "lamp"
    timeout = 1.0

    def __init__(self, outcome: ToolOutcome | None = None) -> None:
        self.outcome = outcome  # None: the call never ends

    def specs(self) -> list[ToolSpec]:
        return [ToolSpec("lamp", "on", "", {"type": "object"}, confirm=False)]

    async def call(self, _tool: str, _args: dict[str, Any]) -> ToolOutcome:
        if self.outcome is None:
            await asyncio.Event().wait()
        assert self.outcome is not None
        return self.outcome


class Source:
    """A reply source: hears HEARD, may call the lamp, speaks, then may fail."""

    def __init__(
        self, spoken: tuple[str, ...] = (), error: Exception | None = None, heard: str = HEARD
    ) -> None:
        self.spoken, self.error, self.heard = spoken, error, heard
        self.session: DeviceSession | None = None  # forgets everything before the end

    async def __call__(
        self, pcm: bytes, history: History, *, notify: Notify = no_notify, tools: Any = None
    ) -> AsyncGenerator[ReplyChunk]:
        if self.heard:
            await notify(self.heard)
        if "lamp__on" in str(tools.list_tools()):
            await tools.run(ToolCall("c1", "lamp__on", {}))
        for text in self.spoken:
            yield ReplyChunk(b"\0" * AUDIO_CHUNK, text, self.heard, latency_ms=70, model="m1")
        if self.session is not None:
            await self.session.forget()
        if self.error is not None:
            raise self.error


def saved(source: Source, *lamps: Lamp, forget: bool = False) -> list[PlayedTurn]:
    """Run one turn. Nothing of a turn without audio may reach the chat memory."""
    recorder = FakeRecorder()

    async def scenario() -> None:
        session = DeviceSession(
            FakeSocket(),  # type: ignore[arg-type]
            source,
            mcp_sources=lamps,
            recorder=recorder,  # type: ignore[arg-type]
        )
        source.session = session if forget else None
        session.credit = MAX_CREDIT
        session.open_turn = 1
        await session.reply(1, b"\0" * AUDIO_CHUNK * 4)
        assert bool(session.history) is (bool(source.spoken) and not forget)

    asyncio.run(scenario())
    return recorder.turns


@pytest.mark.parametrize(
    ("error", "code"), [(TurnError("llm_failed"), "llm_failed"), (OSError("x"), "internal")]
)
def test_a_turn_that_failed_after_speech_to_text_is_saved(error: Exception, code: str) -> None:
    assert saved(Source(error=error)) == [PlayedTurn(HEARD, "", False, error=code)]


def test_a_turn_without_a_transcript_is_not_saved() -> None:
    assert saved(Source(error=TurnError("stt_failed"), heard="")) == []


def test_a_failed_turn_is_not_saved_after_forget() -> None:
    assert saved(Source(error=TurnError("llm_failed")), forget=True) == []


def test_an_answer_has_its_response_time_and_model() -> None:
    [turn] = saved(Source(("One.", "Two.")))
    assert turn == PlayedTurn(HEARD, "One. Two.", False, latency_ms=70, model="m1")


def test_a_reply_that_breaks_off_keeps_the_error_code() -> None:
    [turn] = saved(Source(("One.",), TurnError("tts_failed")))
    assert (turn.reply, turn.truncated, turn.error) == ("One.", True, "tts_failed")


@pytest.mark.parametrize(
    ("outcome", "word"),
    [
        (ToolOutcome(True, "PRIVATE"), "ok"),
        (ToolOutcome(False, "PRIVATE", "tool_error"), "tool_error"),
        (ToolOutcome(False, "PRIVATE"), "failed"),
    ],
)
def test_tool_calls_are_saved_without_their_text(outcome: ToolOutcome, word: str) -> None:
    for source in (Source(("Done.",)), Source(error=TurnError("llm_failed"))):
        [turn] = saved(source, Lamp(outcome))
        assert turn.tools == (ToolResult("lamp__on", word),)
        assert "PRIVATE" not in repr(turn)


def test_a_call_that_was_cut_off_is_unfinished() -> None:
    ctx = CallCtx()

    async def scenario() -> None:
        await asyncio.wait_for(McpHub([Lamp()]).run(ToolCall("c1", "lamp__on", {}), ctx), 0.01)

    with pytest.raises(TimeoutError):
        asyncio.run(scenario())
    assert ctx.results == [ToolResult("lamp__on", "unfinished")]


def test_a_long_name_that_the_model_made_up_is_cut() -> None:
    ctx = CallCtx()
    asyncio.run(McpHub([]).run(ToolCall("c1", "x" * 1000, {}), ctx))
    assert ctx.results == [ToolResult("x" * 64, "unknown_tool")]
