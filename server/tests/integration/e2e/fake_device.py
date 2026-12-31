"""A simulated device: protocol v1 over a real WebSocket (docs/protocol.md)."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Self

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection, connect

from ota_server.protocol import AUDIO_CHUNK, BYTES_PER_SECOND

WAIT_S = 10.0
ENDS = ("reply.end", "error")
LOUD = b"\xe8\x03\x18\xfc"  # +1000, -1000: above the server's speech threshold
SILENCE = b"\x00\x00\x00\x00"

Message = dict[str, Any]
ToolHandler = Callable[[str, dict[str, Any]], Any]


@dataclass
class Reply:
    """What the device got from one turn."""

    turn: int
    messages: list[Message] = field(default_factory=list)
    audio: bytearray = field(default_factory=bytearray)

    @property
    def end(self) -> Message:
        return self.messages[-1]

    @property
    def transcript(self) -> str | None:
        return next((m["text"] for m in self.messages if m["type"] == "transcript"), None)

    @property
    def flow(self) -> list[str]:
        """The message types in order. A state message shows its state."""
        return [m["state"] if m["type"] == "state" else m["type"] for m in self.messages]


class Device:
    def __init__(self, port: int, token: str) -> None:
        self.opening = connect(
            f"ws://127.0.0.1:{port}/v1/device",
            additional_headers={"Authorization": f"Bearer {token}"},
            proxy=None,
            open_timeout=WAIT_S,
            close_timeout=1,
        )
        self.ws: ClientConnection
        self.tool_calls: list[tuple[str, dict[str, Any]]] = []
        self.on_tool: ToolHandler = lambda _name, _args: "ok"
        self.settings: Message = {}
        self.updates: list[Message] = []  # settings.update messages seen during a turn

    def __enter__(self) -> Self:
        self.ws = self.opening.__enter__()
        return self

    def __exit__(
        self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.ws.close()

    def send(self, **message: Any) -> None:
        self.ws.send(json.dumps(message))

    def receive(self) -> Message | bytes:
        frame = self.ws.recv(timeout=WAIT_S)
        return frame if isinstance(frame, bytes) else dict(json.loads(frame))

    def message(self, kind: str) -> Message:
        """The next frame, which must be a message of this type."""
        frame = self.receive()
        assert isinstance(frame, dict) and frame["type"] == kind, frame
        return frame

    def hello(self) -> Message:
        self.send(type="hello", proto=1, fw="e2e", device_id="e2e")
        self.settings = self.message("hello")
        return self.settings

    def close_code(self) -> int:
        """Read until the server closes the connection."""
        try:
            while True:
                self.receive()
        except ConnectionClosed as closed:
            assert closed.rcvd is not None, closed
            return closed.rcvd.code

    def speak(self, seconds: float = 0.5, sample: bytes = LOUD) -> int:
        """Record one turn and stop. Returns the turn id."""
        self.send(type="listen.start")
        turn: int = self.message("turn.start")["turn"]
        pcm = sample * (int(seconds * BYTES_PER_SECOND) // len(sample))
        for start in range(0, len(pcm), AUDIO_CHUNK):
            self.ws.send(bytes([turn]) + pcm[start : start + AUDIO_CHUNK])
        self.send(type="listen.stop", turn=turn)
        return turn

    def listen(self, turn: int, until: tuple[str, ...] = ENDS) -> Reply:
        """Play the reply, give credit and answer tool calls, up to a message type in until.
        "audio" stops at the first audio frame."""
        reply = Reply(turn)
        while True:
            frame = self.receive()
            if isinstance(frame, bytes):
                assert frame[0] == turn, f"audio of turn {frame[0]} in turn {turn}"
                reply.audio += frame[1:]
                self.send(type="audio.credit", bytes=len(frame) - 1)
                if "audio" in until:
                    return reply
            elif frame["type"] == "tool.call":
                self.answer_tool(frame)
            elif frame["type"] == "settings.update":  # belongs to no turn
                self.updates.append(frame)
            else:
                assert frame["turn"] == turn, frame
                reply.messages.append(frame)
                if frame["type"] in until:
                    return reply

    def answer_tool(self, call: Message) -> None:
        self.tool_calls.append((call["name"], call["args"]))
        result = self.on_tool(call["name"], call["args"])
        self.send(type="tool.result", id=call["id"], ok=True, result=result)

    def ask(self, seconds: float = 0.5, sample: bytes = LOUD) -> Reply:
        """One full turn."""
        return self.listen(self.speak(seconds, sample))
