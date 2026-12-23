"""Abort and barge-in timing, server part only: DeviceSession + VoicePipeline with a fake
endpoint and a list socket. These tests do not prove the time to silence on the device."""

import asyncio
import statistics
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fake_endpoint import Handler, make_client
from fakes import ENV, SPEECH, Endpoint, ListSocket, tts_wav
from test_device_tools_e2e import (
    TOOL,
    DeviceSocket,
    ToolEndpoint,
    ends,
    never,
    start_turn,
    tool_calls,
)
from test_device_tools_e2e import new_session as new_tool_session

from ota_server.audio import wav_to_pcm
from ota_server.pipeline import VoicePipeline
from ota_server.protocol import AUDIO_CHUNK, MAX_CREDIT
from ota_server.session import DeviceSession

HANG_LIMIT_S = 1.0  # below every product timeout, so none of them can end a blocked step
SETUP_DEADLINE_S = 5.0  # generous: a busy CI runner must not cause a false failure
THREAD_WAIT_S = 10  # longer than the setup deadline: the test releases the thread first
PERF_LIMIT_S = 0.1
PERF_REPEATS = 50
STEP_PATHS = {"stt": "/audio/transcriptions", "chat": "/chat/completions", "tts": "/audio/speech"}
STEPS = [*STEP_PATHS, "decode"]


class Block:
    """One provider step that stops at one call until the test releases it."""

    def __init__(self, step: str, monkeypatch: pytest.MonkeyPatch, skip: int = 0) -> None:
        self.step, self.skip = step, skip  # skip: calls that pass before the blocked one
        self.endpoint = Endpoint()
        self.entered, self.returned = threading.Event(), threading.Event()
        self.cancelled = threading.Event()
        self.released = asyncio.Event()
        self.thread_released = threading.Event()  # the decode step blocks a thread
        if step == "decode":
            monkeypatch.setattr("ota_server.pipeline.wav_to_pcm", self.decode)

    def release(self) -> None:
        self.released.set()
        self.thread_released.set()

    def take_call(self) -> bool:
        self.skip -= 1
        return self.skip == -1

    async def handle(self, req: httpx.Request) -> httpx.Response:
        path = STEP_PATHS.get(self.step)
        if path and req.url.path.endswith(path) and self.take_call():
            self.entered.set()
            try:
                await self.released.wait()
            except asyncio.CancelledError:
                self.cancelled.set()
                raise
            self.returned.set()
        return self.endpoint(req)

    def decode(self, wav: bytes) -> bytes:
        if self.take_call():
            self.entered.set()
            self.thread_released.wait(THREAD_WAIT_S)
            self.returned.set()
        return wav_to_pcm(wav)


def new_session(handler: Handler) -> tuple[DeviceSession, ListSocket]:
    socket = ListSocket()
    pipeline = VoicePipeline(make_client(handler, ENV), "pl", "voice-1")
    return DeviceSession(socket, pipeline), socket  # type: ignore[arg-type]


async def until(condition: Callable[[], bool]) -> None:
    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0.001)

    await asyncio.wait_for(poll(), SETUP_DEADLINE_S)


async def send(session: DeviceSession, msg: dict[str, Any]) -> None:
    await asyncio.wait_for(session.handle_text(msg), HANG_LIMIT_S)


async def abort_reply(session: DeviceSession, socket: ListSocket) -> None:
    """The abort alone must end the reply: listen.start would end it too."""
    task = session.reply_task
    assert task is not None
    await send(session, {"type": "abort", "turn": session.turn})
    assert socket[-1] == {"type": "reply.end", "turn": session.turn, "reason": "abort"}
    assert task.done()


async def finish_listening(session: DeviceSession) -> None:
    """The rest of a turn that listen.start opened."""
    session.credit = MAX_CREDIT
    session.audio.extend(SPEECH)
    await session.handle_text({"type": "listen.stop", "turn": session.turn})
    assert session.reply_task is not None
    await asyncio.wait_for(session.reply_task, SETUP_DEADLINE_S)


async def barge_in(session: DeviceSession, socket: ListSocket, block: Block) -> float:
    """Abort turn 1 in its blocked step. Return the time from the abort to turn.start.

    The abort must not wait for the step: the hang limit in send() catches a blocked await,
    and the last check of block.returned catches a decode that blocks the event loop."""
    await start_turn(session)
    await until(block.entered.is_set)
    assert not block.thread_released.is_set() and not block.returned.is_set()
    started = time.perf_counter()
    await abort_reply(session, socket)
    await send(session, {"type": "listen.start"})
    elapsed = time.perf_counter() - started
    assert socket[-1] == {"type": "turn.start", "turn": 2}
    assert not block.returned.is_set()
    return elapsed


def check_barge_in(socket: ListSocket) -> None:
    """Turn 1 ends once, turn 2 follows at once and no old audio comes after that."""
    aborted = {"type": "reply.end", "turn": 1, "reason": "abort"}
    end = socket.index(aborted)
    assert socket[end + 1] == {"type": "turn.start", "turn": 2}
    assert ends(socket) == [aborted, {"type": "reply.end", "turn": 2, "reason": "done"}]
    assert not [m for m in socket[end:] if isinstance(m, bytes) and m[0] == 1]


@pytest.mark.parametrize("step", STEPS)
def test_abort_during_a_blocked_step(step: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> ListSocket:
        block = Block(step, monkeypatch)
        session, socket = new_session(block.handle)
        try:
            await barge_in(session, socket, block)
            if step != "decode":  # a thread cannot be cancelled
                await until(block.cancelled.is_set)
            block.release()
            if step == "decode":  # turn 2 then gives the late audio time to appear
                await until(block.returned.is_set)
            await finish_listening(session)
        finally:
            block.release()
        return socket

    check_barge_in(asyncio.run(scenario()))


@pytest.mark.parametrize("with_abort", [True, False])
def test_abort_during_audio(with_abort: bool) -> None:
    async def scenario() -> ListSocket:
        endpoint = Endpoint(tts=tts_wav(2.0))  # longer than the credit of the turn
        session, socket = new_session(endpoint)
        await start_turn(session)
        await until(lambda: session.credit < AUDIO_CHUNK)  # turn 1 now waits for more credit
        assert any(isinstance(m, bytes) for m in socket)
        if with_abort:
            await abort_reply(session, socket)
        await send(session, {"type": "listen.start"})
        endpoint.tts = tts_wav(0.05)  # turn 2 must not run out of credit
        # A turn 1 that still runs waits for credit: wake it, so that it can be seen.
        await session.handle_text({"type": "audio.credit", "bytes": MAX_CREDIT})
        await asyncio.sleep(0.01)
        await finish_listening(session)
        return socket

    check_barge_in(asyncio.run(scenario()))


def test_abort_with_an_old_turn_id(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> ListSocket:
        block = Block("stt", monkeypatch, skip=1)  # turn 1 passes, turn 2 blocks
        session, socket = new_session(block.handle)
        await start_turn(session)
        assert session.reply_task is not None
        await asyncio.wait_for(session.reply_task, SETUP_DEADLINE_S)
        await start_turn(session)
        reply = session.reply_task
        await until(block.entered.is_set)
        await send(session, {"type": "abort", "turn": 1})
        block.release()
        await asyncio.wait_for(reply, SETUP_DEADLINE_S)
        return socket

    socket = asyncio.run(scenario())
    assert ends(socket) == [{"type": "reply.end", "turn": t, "reason": "done"} for t in (1, 2)]


def test_abort_before_listen_stop() -> None:
    async def scenario() -> ListSocket:
        session, socket = new_session(Endpoint())
        await send(session, {"type": "listen.start"})
        await send(session, {"type": "abort", "turn": session.turn})
        await send(session, {"type": "listen.start"})
        return socket

    socket = asyncio.run(scenario())
    assert not ends(socket)
    assert socket[-1] == {"type": "turn.start", "turn": 2}


def test_abort_while_a_device_tool_is_pending() -> None:
    async def scenario() -> DeviceSocket:
        socket = DeviceSocket(never)
        endpoint = ToolEndpoint([TOOL, "text"], [("device__get_status", "{}")])
        session = new_tool_session(endpoint, socket)
        await start_turn(session)
        await until(lambda: len(tool_calls(socket)) == 1)
        [call] = tool_calls(socket)
        assert (call["id"], call["name"]) == (1, "get_status")
        await abort_reply(session, socket)  # within 1 s, before the 2 s tool limit
        assert not session.pending
        return socket

    socket = asyncio.run(scenario())
    assert ends(socket) == [{"type": "reply.end", "turn": 1, "reason": "abort"}]


async def time_one_abort(step: str, monkeypatch: pytest.MonkeyPatch) -> float:
    block = Block(step, monkeypatch)
    session, socket = new_session(block.handle)
    try:
        return await barge_in(session, socket, block)
    finally:
        block.release()


@pytest.mark.perf
def test_abort_to_turn_start_time(monkeypatch: pytest.MonkeyPatch) -> None:
    slowest = {}
    for step in STEPS:
        times = [asyncio.run(time_one_abort(step, monkeypatch)) for _ in range(PERF_REPEATS)]
        slowest[step] = max(times)
        median_ms, max_ms = statistics.median(times) * 1000, max(times) * 1000
        print(f"abort to turn.start, {step}: median {median_ms:.2f} ms, max {max_ms:.2f} ms")
    assert all(t <= PERF_LIMIT_S for t in slowest.values()), slowest
