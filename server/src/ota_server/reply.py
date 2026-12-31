"""The contract between a device session and its reply source (echo or the voice pipeline)."""

from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple, Protocol

from .hub.types import ToolContext, ToolResult


@dataclass(frozen=True)
class ToolUse:
    """A tool call of an earlier turn, for the chat history. The result is a fixed word
    ("ok" or an error code), never the untrusted text that the tool returned."""

    id: str
    name: str
    arguments: str  # valid JSON of an object
    result: str


@dataclass(frozen=True)
class ReplyChunk:
    """Reply audio, with the text it speaks and the question it answers (for history)."""

    pcm: bytes
    text: str = ""
    question: str = ""
    # The tool calls of the turn. The source may add to it until the turn ends.
    tools: Sequence[ToolUse] = field(default=(), compare=False, repr=False)
    # The session calls it when the speech cap cuts this chunk: the source then keeps the text
    # from this chunk on, for "continue".
    keep_rest: Callable[[], None] | None = field(default=None, compare=False, repr=False)
    # For the History page: the time to the first audio of the turn, and the chat model
    # (None: no chat call, for example "continue" or the answer to a confirm question).
    latency_ms: int | None = field(default=None, compare=False)
    model: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class PlayedTurn:
    """What the device heard of one turn. Truncated: the reply ended before its end. A turn
    that failed before any audio has an empty reply and an error code."""

    question: str
    reply: str
    truncated: bool
    error: str | None = None  # the code of docs/protocol.md
    latency_ms: int | None = None
    model: str | None = None
    tools: tuple[ToolResult, ...] = ()


@dataclass
class TurnNote:
    """What the session learns about the running turn, for its PlayedTurn."""

    question: str = ""  # set once speech to text is done
    error: str | None = None
    tools: list[ToolResult] = field(default_factory=list)


class PastTurn(NamedTuple):
    """An earlier turn as the chat model sees it: the reply is what the device played."""

    question: str
    reply: str
    tools: tuple[ToolUse, ...] = ()


# Earlier turns, oldest first.
History = Sequence[PastTurn]
# Tells the device what it heard: the session sends it as the `transcript` message.
Notify = Callable[[str], Awaitable[None]]


async def no_notify(_text: str) -> None:
    """The default Notify: tells nobody."""


class ReplySource(Protocol):  # pylint: disable=too-few-public-methods  # a callable type
    """Turns captured audio (and the history) into reply chunks: echo (M2) or
    pipeline.VoicePipeline (M3). It raises TurnError(code) when the turn fails: before the
    first chunk the device gets that error code, after it the reply ends with reason "error".
    It may call `notify` with the transcript before the first chunk. With `tools`, the
    reply may call device tools (pipeline only; echo ignores them)."""

    def __call__(
        self,
        pcm: bytes,
        history: History,
        /,
        *,
        notify: Notify = no_notify,
        tools: ToolContext | None = None,
    ) -> AsyncGenerator[ReplyChunk]: ...
