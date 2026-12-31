"""Stand-in speech and chat models: one real HTTP server with the OpenAI-style endpoints.

A test queues what the models answer. Without a queued answer, STT hears DEFAULT_HEARD and
chat says DEFAULT_REPLY. Every request is recorded.
"""

import io
import json
import threading
import wave
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from email import message_from_bytes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from word_vectors import word_vector

from ota_server.protocol import BYTES_PER_SECOND, SAMPLE_RATE

DEFAULT_HEARD = "Hello there."
DEFAULT_REPLY = "Hi, nice to meet you."


@dataclass(frozen=True)
class ToolRequest:
    """A chat reply that asks for one tool."""

    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Failure:
    """An HTTP error instead of an answer."""

    status: int


@dataclass
class FakeModels:
    port: int = 0
    heard: deque[str | Failure] = field(default_factory=deque)  # STT answers
    replies: deque[str | ToolRequest | Failure] = field(default_factory=deque)  # chat answers
    voice_failures: deque[Failure] = field(default_factory=deque)  # TTS errors, then audio again
    speech_seconds: float = 0.3  # length of each TTS answer
    stt: list[dict[str, str]] = field(default_factory=list)  # form fields of each STT call
    stt_audio: list[bytes] = field(default_factory=list)  # PCM of each STT call
    chats: list[dict[str, Any]] = field(default_factory=list)
    spoken: list[dict[str, Any]] = field(default_factory=list)  # TTS request bodies

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def spoken_text(self) -> str:
        return " ".join(call["input"] for call in self.spoken)

    def tts_pcm(self) -> bytes:
        return b"\x10\x20" * (int(self.speech_seconds * BYTES_PER_SECOND) // 2)


def _wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes(pcm)
    return out.getvalue()


def _pcm(wav: bytes) -> bytes:
    with wave.open(io.BytesIO(wav)) as file:
        frames: bytes = file.readframes(file.getnframes())
        return frames


def _form(content_type: str, body: bytes) -> tuple[dict[str, str], bytes]:
    """The text fields and the file of a multipart form."""
    message = message_from_bytes(f"Content-Type: {content_type}\r\n\r\n".encode() + body)
    fields: dict[str, str] = {}
    file = b""
    for part in message.walk():
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True)
        if not isinstance(name, str) or not isinstance(payload, bytes):
            continue
        if name == "file":
            file = payload
        else:
            fields[name] = payload.decode()
    return fields, file


def _deltas(reply: str | ToolRequest, number: int) -> Iterator[dict[str, Any]]:
    """The stream of one chat answer. Text comes word by word, like from a real model."""
    if isinstance(reply, str):
        for word in reply.split(" "):
            yield {"content": word + " "}
        return
    call = {"name": reply.name, "arguments": json.dumps(reply.args)}
    yield {"tool_calls": [{"index": 0, "id": f"call-{number}", "function": call}]}


def _handler(models: FakeModels) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            match self.path:
                case "/v1/audio/transcriptions":
                    self.transcribe(body)
                case "/v1/chat/completions":
                    self.chat(json.loads(body))
                case "/v1/audio/speech":
                    models.spoken.append(json.loads(body))
                    if models.voice_failures:
                        self.send_error(models.voice_failures.popleft().status)
                    else:
                        self.answer("audio/wav", _wav(models.tts_pcm()))
                case "/v1/embeddings":
                    texts = json.loads(body)["input"]
                    data = [{"index": i, "embedding": word_vector(t)} for i, t in enumerate(texts)]
                    self.answer("application/json", json.dumps({"data": data}).encode())
                case _:
                    self.send_error(404)

        def transcribe(self, body: bytes) -> None:
            fields, file = _form(self.headers["Content-Type"], body)
            models.stt.append(fields)
            models.stt_audio.append(_pcm(file))
            heard = models.heard.popleft() if models.heard else DEFAULT_HEARD
            if isinstance(heard, Failure):
                self.send_error(heard.status)
                return
            self.answer("application/json", json.dumps({"text": heard}).encode())

        def chat(self, request: dict[str, Any]) -> None:
            models.chats.append(request)
            reply = models.replies.popleft() if models.replies else DEFAULT_REPLY
            if isinstance(reply, Failure):
                self.send_error(reply.status)
                return
            chunks = [{"choices": [{"delta": d}]} for d in _deltas(reply, len(models.chats))]
            lines = [*(json.dumps(chunk) for chunk in chunks), "[DONE]"]
            self.answer("text/event-stream", "".join(f"data: {x}\n\n" for x in lines).encode())

        def answer(self, content_type: str, body: bytes) -> None:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            """Quiet: the requests are recorded."""

    return Handler


@contextmanager
def serve_models() -> Iterator[FakeModels]:
    models = FakeModels()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(models))
    models.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield models
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
