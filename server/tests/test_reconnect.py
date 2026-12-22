"""Reconnect tests (issue 39): a dropped or replaced connection leaves nothing behind."""

import threading
from collections.abc import AsyncGenerator, Callable
from typing import Any

import pytest
from starlette.testclient import WebSocketTestSession
from test_gateway import (
    DeviceClient,
    client,  # noqa: F401
    close_code,
    connect,
    env,  # noqa: F401
    reply_messages,
    speak,
)

from ota_server import gateway
from ota_server import session as session_module
from ota_server.protocol import AUDIO_CHUNK, MIN_SPEECH, START_CREDIT, Close
from ota_server.ratelimit import TokenBucket
from ota_server.reply import History, Notify, ReplyChunk, no_notify
from ota_server.session import DeviceSession

LIMIT = 5.0  # seconds for one blocking call: a broken server fails the test, it does not hang
CLOSE_LIMIT = 2.0  # well before the 10 s credit timeout, which would also close the source


def bounded[**P, T](call: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Run a blocking call in a daemon thread and fail when it takes longer than LIMIT."""
    results: list[T] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            results.append(call(*args, **kwargs))
        except BaseException as exc:  # also pytest's Failed: the test thread raises it
            errors.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(LIMIT)
    if thread.is_alive():
        pytest.fail(f"no result from {call} in {LIMIT} s")
    if errors:
        raise errors[0]
    return results[0]


def start_endless_reply(device: DeviceClient) -> tuple[WebSocketTestSession, threading.Event]:
    """Connect and read a reply until its first audio frame. The event: the source closed."""
    closed = threading.Event()

    async def endless(
        pcm: bytes, _history: History, *, notify: Notify = no_notify, tools: Any = None
    ) -> AsyncGenerator[ReplyChunk]:
        try:
            while True:
                yield ReplyChunk(pcm[:AUDIO_CHUNK])
        finally:
            closed.set()

    device.app.state.reply_source = endless
    ws = bounded(connect, device)
    bounded(speak, ws, 0.5)
    while bounded(ws.receive_json)["type"] != "reply.start":
        pass
    assert bounded(ws.receive)["bytes"]
    assert not closed.is_set()
    return ws, closed


def disconnect(device: DeviceClient, ws: WebSocketTestSession) -> None:
    bounded(ws.close)


def replace(device: DeviceClient, ws: WebSocketTestSession) -> None:
    bounded(connect, device)
    while (msg := bounded(ws.receive))["type"] != "websocket.close":
        pass  # audio sent before the replacement
    assert msg["code"] == Close.REPLACED
    bounded(ws.close)  # the device's close reply: TestClient sends no disconnect before it


@pytest.mark.parametrize("drop", [disconnect, replace], ids=["disconnect", "replacement"])
def test_lost_connection_mid_reply_closes_the_source(
    client: DeviceClient,  # noqa: F811
    drop: Callable[[DeviceClient, WebSocketTestSession], None],
) -> None:
    ws, closed = start_endless_reply(client)
    drop(client, ws)
    assert closed.wait(CLOSE_LIMIT)

    client.app.state.reply_source = session_module.echo  # read when a connection opens
    fresh = bounded(connect, client)
    turn = bounded(speak, fresh, 0.5)
    msgs, _ = bounded(reply_messages, fresh)
    assert msgs[-1] == {"type": "reply.end", "turn": turn, "reason": "done"}


def test_end_of_the_old_session_keeps_the_new_one_in_the_slot(
    client: DeviceClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ended: list[DeviceSession] = []
    session_ended = threading.Event()
    real_close = DeviceSession.close

    async def spy(session: DeviceSession) -> None:
        await real_close(session)
        ended.append(session)
        session_ended.set()

    monkeypatch.setattr(DeviceSession, "close", spy)
    first = bounded(connect, client)
    second = bounded(connect, client)
    bounded(first.close)
    assert session_ended.wait(LIMIT)
    assert len(ended) == 1

    bounded(connect, client)
    assert bounded(close_code, second) == Close.REPLACED


def send_audio(ws: WebSocketTestSession, pcm: bytes) -> int:
    """Start a turn and send its audio, with no listen.stop."""
    ws.send_json({"type": "listen.start"})
    start = bounded(ws.receive_json)
    assert start["type"] == "turn.start"
    turn: int = start["turn"]
    for i in range(0, len(pcm), AUDIO_CHUNK):
        ws.send_bytes(bytes([turn]) + pcm[i : i + AUDIO_CHUNK])
    return turn


def test_reconnect_carries_no_audio_and_no_history(client: DeviceClient) -> None:  # noqa: F811
    heard: list[tuple[bytes, History]] = []

    async def recording(
        pcm: bytes, history: History, *, notify: Notify = no_notify, tools: Any = None
    ) -> AsyncGenerator[ReplyChunk]:
        heard.append((pcm, history))
        yield ReplyChunk(pcm, text="answer", question="question")

    client.app.state.reply_source = recording
    gateway.slot.turns = TokenBucket(rate=1 / 60, burst=4)  # 4 turns across both connections
    old_pcm = b"\x01\x00" * MIN_SPEECH
    new_pcm = b"\x02\x00" * MIN_SPEECH
    assert MIN_SPEECH <= len(new_pcm) <= START_CREDIT

    old = bounded(connect, client)
    for _ in range(2):
        bounded(speak, old, 0.5)
        bounded(reply_messages, old)
    assert heard[1][1]  # the old connection had a history to lose
    send_audio(old, old_pcm)
    bounded(old.close)

    new = bounded(connect, client)
    turn = send_audio(new, new_pcm)
    new.send_json({"type": "listen.stop", "turn": turn})
    msgs, _ = bounded(reply_messages, new)
    assert msgs[-1] == {"type": "reply.end", "turn": turn, "reason": "done"}
    assert len(heard) == 3  # the dropped turn never reached the source
    assert heard[-1] == (new_pcm, ())
