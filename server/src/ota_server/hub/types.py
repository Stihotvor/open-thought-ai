"""Hub types: the contract shared by the chain, the sources and the pipeline."""

import re
from collections.abc import Awaitable, Callable, Container
from dataclasses import dataclass, field
from typing import Any, Protocol

MAX_TOOL_CALLS = 4  # per turn
MAX_RESULT_CHARS = 2000  # per result sent to the LLM
SEP = "__"  # full tool name = f"{source}{SEP}{tool}"
MAX_TOOL_NAME = 64
TOOL_NAME = re.compile(
    rf"[a-zA-Z0-9_-]{{1,{MAX_TOOL_NAME}}}"
)  # the full name the LLM API accepts (D13)


def source_name_problem(name: str, used: Container[str]) -> str | None:
    """Return why a source name is refused (D7), or None if the name may be used."""
    if SEP in name:
        return f"its name contains {SEP!r}"
    if name in used:
        return "the name is already used"
    return None


@dataclass(frozen=True)
class ToolCall:
    """One call asked by the LLM; args is None when its JSON was broken."""

    id: str
    name: str
    args: object


@dataclass(frozen=True)
class ToolOutcome:
    """Result of one call; text goes to the LLM as the tool message content."""

    ok: bool
    text: str
    code: str | None = None

    @property
    def word(self) -> str:
        """The outcome without the untrusted text: "ok" or an error code."""
        return "ok" if self.ok else self.code or "failed"


@dataclass
class ToolResult:
    """One call for the History page. Without a result the turn ended while the call ran."""

    name: str
    result: str = "unfinished"


@dataclass
class CallCtx:
    """One per turn; counts calls across all rounds. turn is the session turn id."""

    calls: int = 0
    max_calls: int = MAX_TOOL_CALLS
    turn: int = 0
    results: list[ToolResult] = field(default_factory=list)

    def started(self, name: str) -> ToolResult:
        """Note a call that starts. The model may invent a name of any length."""
        noted = ToolResult(name[:MAX_TOOL_NAME])
        self.results.append(noted)
        return noted


@dataclass(frozen=True)
class ToolSpec:
    source: str
    name: str
    description: str
    schema: dict[str, Any]
    confirm: bool  # required: each source decides, so none skips the gate by mistake

    @property
    def full_name(self) -> str:
        return f"{self.source}{SEP}{self.name}"


class ToolSource(Protocol):
    name: str
    timeout: float  # seconds; the hub's outer guard per call (D4a)

    def specs(self) -> list[ToolSpec]: ...

    async def call(self, tool: str, args: dict[str, Any]) -> ToolOutcome:
        """Run the bare tool name; never raises."""
        ...


class ToolContext(Protocol):
    """What the pipeline sees."""

    def list_tools(self) -> list[dict[str, Any]]: ...

    async def run(self, call: ToolCall) -> ToolOutcome:
        """Run one call through the chain; never raises."""
        ...

    def awaits_answer(self) -> bool:
        """True when this turn answers a held call: a short "yes" is enough speech."""
        ...

    async def confirmation(self, text: str) -> str | None:
        """The reply to a confirmation turn, or None for a normal turn (confirm-flow D6)."""
        ...

    def held_question(self) -> str | None:
        """The fixed question when this turn holds a call, else None (confirm-flow D7)."""
        ...


Next = Callable[[ToolCall, CallCtx], Awaitable[ToolOutcome]]
Step = Callable[[ToolCall, CallCtx, Next], Awaitable[ToolOutcome]]
