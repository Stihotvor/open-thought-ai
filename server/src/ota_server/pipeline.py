"""One voice turn: STT -> chat -> TTS -> device PCM (docs/architecture.md, `pipeline`).

Streaming, per sentence: a chat task cuts complete sentences (SENTENCE_END) out of the
chat stream while the turn goes on. Sentence 1 is a chunk alone, later sentences are
merged up to TTS_CHUNK. Each chunk goes straight from chat to TTS to the device, so the
first sound waits for sentence 1, not for the whole reply. The session closes the
generator at the speech cap, which cancels the chat task and the remaining TTS calls.

Long replies: when the cap cuts a reply, the pipeline keeps the text from the cut chunk on.
"continue" then speaks it with no chat (continuation.py).

History: the session keeps what the device played and passes it in. The newest turns that
fit in MAX_HISTORY_CHARS go to chat. Without kept text, "continue" works through it.

VAD and transcript: `trim_speech` (vad.py) runs first, so silence or noise makes no
provider call (`no_speech`), and STT gets only the speech span. `notify` gets the full
transcript; the session sends it as the `transcript` message.

Tools: with a ToolContext, chat runs the tool loop of agent.py. History keeps each call with
a fixed result word, never the text that the tool returned. A confirmation turn speaks only
the hub's reply, with no chat.

Timing: each turn logs one info line `turn.latency ...` (timing.py) with its code, the
time to the first audio chunk and the time of each stage. No text goes in the line, and a
timing error never breaks a turn.
"""

import asyncio
import contextlib
import copy
import itertools
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from datetime import datetime
from functools import partial
from typing import Any

# LANGUAGE_NAMES and system_prompt are re-exported: the prompt is in agent.py
from .agent import LANGUAGE_NAMES as LANGUAGE_NAMES
from .agent import SENTENCE_END, confirmation_reply, past_tools, read_chat, time_note
from .agent import system_prompt as system_prompt
from .audio import AudioError, normalize_peak, pcm_to_wav, wav_to_pcm
from .config import Settings
from .continuation import UnspokenText, is_continue
from .db.voice_settings import VoiceSettings
from .endpoints import CHAT, TTS
from .hub.types import ToolContext
from .memory.service import Memory
from .protocol import TurnError
from .providers import CALL_CAPS, MAX_TTS_TEXT, ModelClient, ProviderError, new_turn_budget
from .ratelimit import TURN_DEADLINE, CallCapExceeded, DeadlineExceeded, RateLimited, TurnBudget
from .reply import History, Notify, ReplyChunk, ToolUse, no_notify
from .timing import StageTimer, format_line
from .vad import MIN_ANSWER_MS, MIN_SPEECH_MS, trim_speech

log = logging.getLogger(__name__)

TimerFactory = Callable[[], StageTimer]  # makes one StageTimer; tests pass a fake clock

MAX_CHUNKS = CALL_CAPS[TTS]  # reply chunks per turn: one TTS call each
TTS_CHUNK = 300  # characters: short sentences after the first are merged up to this length
# Chat history sent per turn, in characters: older turns are left out, so a long talk
# cannot grow past a small model's context window and fail every later turn.
MAX_HISTORY_CHARS = 8000
STAGE_CODES = {
    "stt": "stt_failed",
    "chat": "llm_failed",
    "tts": "tts_failed",
}


def resolve_voice(settings: Settings, voice: VoiceSettings) -> str:
    """The TTS voice: the voice setting if set, else the env voice of the language."""
    return voice.voice or settings.voice_for(voice.language)


def _split_long(sentence: str) -> list[str]:
    """Cut a sentence longer than MAX_TTS_TEXT at word boundaries."""
    parts, rest = [], sentence
    while len(rest) > MAX_TTS_TEXT:
        cut = rest.rfind(" ", 0, MAX_TTS_TEXT)
        cut = cut if cut > 0 else MAX_TTS_TEXT
        parts.append(rest[:cut])
        rest = rest[cut:].lstrip()
    return [*parts, rest] if rest else parts


def tts_chunks(text: str) -> list[str]:
    """Split a reply for TTS: the first sentence alone (fast first audio), then the
    following sentences merged up to TTS_CHUNK characters (fewer calls)."""
    sentences = [p for s in SENTENCE_END.split(text.strip()) if s for p in _split_long(s)]
    if not sentences:
        return []
    chunks, rest = [sentences[0]], sentences[1:]
    while rest:
        chunks.append(_merge(rest))
    return chunks


def _merge(ready: list[str]) -> str:
    """Take sentences from the front of ready, joined up to TTS_CHUNK characters."""
    chunk = ready.pop(0)
    while ready and len(chunk) + 1 + len(ready[0]) <= TTS_CHUNK:
        chunk = f"{chunk} {ready.pop(0)}"
    return chunk


async def speech_only(pcm: bytes, min_ms: int) -> bytes:
    """The speech span of a turn, in a thread like wav_to_pcm so audio pacing goes on.
    Raise TurnError("no_speech") for silence or noise, "internal" for malformed PCM."""
    try:
        speech = await asyncio.to_thread(trim_speech, pcm, min_ms)
    except ValueError:
        log.error("turn audio is not valid PCM")
        raise TurnError("internal") from None
    if speech is None:
        raise TurnError("no_speech")
    return speech


def _safe[T](call: Callable[..., T], *args: Any) -> T | None:
    """Run a timing call. An error is logged, never raised (F1)."""
    try:
        return call(*args)
    except Exception:  # pylint: disable=broad-exception-caught  # timing must not break a turn
        log.exception("timing failed")
        return None


class TurnClock:
    """The stage times of one turn and its `turn.latency` line. No method raises.

    Turn stages (vad, stt) are the time since the previous mark. chat_first_sentence and
    chat_full are the time from the chat start. tts1 is its own span from its own start."""

    def __init__(self, turn_id: int, timer: TimerFactory = StageTimer) -> None:
        self.turn_id = turn_id
        self._timer = timer
        self.code = "ok"
        self.latency_ms: int | None = None
        self.model: str | None = None  # the chat model, once the turn asks it
        self._turn = _safe(timer)
        self._chat = _safe(timer)
        self._spans: dict[str, int] = {}
        self._sentence_seen = False
        if self._turn is not None:
            _safe(self._turn.start)

    def mark(self, stage: str) -> None:
        if self._turn is not None:
            _safe(self._turn.mark, stage)

    def chat_started(self) -> None:
        if self._chat is not None:
            _safe(self._chat.start)

    def first_sentence(self) -> None:
        """Mark chat_first_sentence once, at the first complete sentence."""
        if self._sentence_seen or self._chat is None:
            return
        self._sentence_seen = True
        _safe(self._chat.mark, "chat_first_sentence")

    def chat_done(self) -> None:
        """chat_full: the time from the chat start to the end of the stream."""
        if self._chat is not None:
            full = _safe(self._chat.latency_ms)
            if full is not None:
                self._spans["chat_full"] = full

    async def timed[T](self, stage: str | None, step: Awaitable[T]) -> T:
        """Await step. With a stage name, store how long it took (only if it succeeds)."""
        if stage is None:
            return await step
        span = _safe(self._timer)
        if span is not None:
            _safe(span.start)
        result = await step
        if span is not None:
            _safe(span.mark, stage)
            self._spans.update(span.stages)
        return result

    def fail(self, code: str) -> None:
        """A failed turn logs its code and no latency."""
        self.code, self.latency_ms = code, None

    def closed(self) -> None:
        """The session closed or cancelled the turn: the latency stays."""
        self.code = "closed"

    def first_audio(self) -> None:
        if self.latency_ms is None and self._turn is not None:
            self.latency_ms = _safe(self._turn.latency_ms)

    def _line(self) -> str:
        stages = {**(self._chat.stages if self._chat else {}), **self._spans}
        stages.update(self._turn.stages if self._turn else {})
        return format_line(self.turn_id, self.code, self.latency_ms, stages)

    def log(self) -> None:
        line = _safe(self._line)
        if line is not None:
            log.info("%s", line)


class SentenceFeed:
    """Reply sentences from the chat task to the turn, as TTS chunks: sentence 1 alone
    (fast first audio), then all sentences that are ready, merged up to TTS_CHUNK."""

    def __init__(self) -> None:
        # One item per put (a sentence), then one end item: None, or the chat error.
        self._queue: asyncio.Queue[str | Exception | None] = asyncio.Queue()
        self._error: Exception | None = None
        self._ready: list[str] = []
        self._ended = False
        self._first_to_go = True  # sentence 1 still goes out alone

    def put(self, sentence: str) -> None:
        for part in _split_long(sentence.strip()):
            self._queue.put_nowait(part)

    def end(self, error: Exception | None = None) -> None:
        """The chat stream is over. With error, next() raises it once the sentences
        before it are taken."""
        self._queue.put_nowait(error)

    async def next(self) -> str | None:
        """The next chunk, or None when the chat stream has ended and all are taken.
        A chat error is raised after the sentences that came before it."""
        if not self._ready and not self._ended:
            self._take(await self._queue.get())
        while not self._queue.empty():
            self._take(self._queue.get_nowait())
        if not self._ready:
            if self._error is not None:
                raise self._error
            return None
        if self._first_to_go:
            self._first_to_go = False
            return self._ready.pop(0)
        return _merge(self._ready)

    def unspoken(self) -> list[str] | None:
        """The sentences not taken yet, or None when the chat has not ended well: the end of
        the reply is then unknown."""
        while not self._queue.empty():
            self._take(self._queue.get_nowait())
        return self._ready if self._ended and self._error is None else None

    def _take(self, item: str | Exception | None) -> None:
        if isinstance(item, Exception):
            self._ended, self._error = True, item
        elif item is None:
            self._ended = True
        else:
            self._ready.append(item)


async def staged[T](stage: str, step: Awaitable[T]) -> T:
    """Await one provider step. Map its failure to the TurnError code of the stage."""
    try:
        return await step
    except RateLimited:
        raise TurnError("rate_limited") from None
    except (ProviderError, DeadlineExceeded, CallCapExceeded, AudioError) as exc:
        log.warning("turn failed at %s: %s", stage, type(exc).__name__)
        raise TurnError(STAGE_CODES[stage]) from None


def _cancel_quietly(task: asyncio.Task[Any]) -> None:
    """Cancel a task nobody will await. Its result or error no longer matters, so it is
    taken when the task ends: asyncio does not log it. The task is not awaited, so a
    provider call or a TTS thread may finish its cleanup after the turn."""
    task.add_done_callback(_retrieve)
    task.cancel()


def _retrieve(task: asyncio.Task[Any]) -> None:
    if not task.cancelled():
        task.exception()


class VoicePipeline:  # pylint: disable=too-few-public-methods  # a callable ReplySource
    """A ReplySource for DeviceSession: device PCM in, reply PCM out."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        client: ModelClient,
        language: str,
        voice: str,
        extra: str = "",
        *,
        timer: TimerFactory = StageTimer,
        deadline_s: float = TURN_DEADLINE,
        now: Callable[[], datetime] | None = None,
        memory: Memory | None = None,
    ) -> None:
        self.memory = memory
        self.now = now  # the local time for the chat model; None: it does not get the time
        self.deadline_s = deadline_s
        self.client = client
        self.language = language
        self.voice = voice
        self.extra = extra
        self.timer = timer
        self.unspoken = UnspokenText()
        self.turns = 0  # the id of the latest turn in the turn.latency line
        self._ids = itertools.count(1)

    def with_voice(
        self, client: ModelClient, language: str, voice: str, extra: str
    ) -> "VoicePipeline":
        """A copy with other settings, for the next turns. An open turn keeps this one."""
        new = copy.copy(self)  # shares the memory, the turn ids and the unspoken text
        new.client, new.language, new.voice, new.extra = client, language, voice, extra
        if language != self.language:
            new.unspoken = UnspokenText()  # it is in the old language
        return new

    def messages(self, text: str, history: History, facts: str = "") -> list[dict[str, Any]]:
        """The chat input: system prompt, the newest remembered turns that fit in
        MAX_HISTORY_CHARS, then the time, the note of the long-term memory and the question."""
        past: list[dict[str, Any]] = []
        size = 0
        for question, reply, used in reversed(history):
            size += len(question) + len(reply) + sum(len(t.name + t.arguments) for t in used)
            if size > MAX_HISTORY_CHARS:
                break
            past[:0] = [
                {"role": "user", "content": question},
                *past_tools(used),
                {"role": "assistant", "content": reply},
            ]
        clock = time_note(self.now()) if self.now else ""
        return [
            {"role": "system", "content": system_prompt(self.language, self.extra)},
            *past,
            {"role": "user", "content": clock + facts + text},
        ]

    async def synthesize(self, chunk: str, budget: TurnBudget) -> bytes:
        """The PCM of one chunk."""
        wav = await self.client.speak(chunk, self.voice, budget)
        # A thread, so the event loop keeps running (it gets GIL time slices). The thread
        # cannot be cancelled, so check the deadline once it is done.
        pcm = await asyncio.to_thread(lambda: normalize_peak(wav_to_pcm(wav)))
        if budget.left() <= 0:
            raise DeadlineExceeded()
        return pcm

    async def read_chat(
        self,
        messages: list[dict[str, Any]],
        budget: TurnBudget,
        feed: SentenceFeed,
        clock: TurnClock,
        tools: ToolContext | None,
        used: list[ToolUse],
    ) -> None:
        """The chat task: sentences go on feed while the turn speaks."""
        await read_chat(self.client, messages, budget, feed, clock, tools, used)

    async def speak(
        self,
        question: str,
        feed: SentenceFeed,
        budget: TurnBudget,
        clock: TurnClock,
        tools: ToolContext | None = None,
        used: Sequence[ToolUse] = (),
    ) -> AsyncGenerator[ReplyChunk]:
        """Yield each chunk as audio, with its text for the session history. A chat error
        stops the reply after the sentences before it. The reply ends at MAX_CHUNKS chunks,
        within the TTS call cap. Only chunk 1 is timed (tts1)."""
        taken: list[str] = []

        def keep_from(index: int) -> None:
            rest = feed.unspoken()
            # A reply that asks for a yes is not kept: the cap drops the held call.
            if rest is not None and (tools is None or tools.held_question() is None):
                self.unspoken.keep([*taken[index:], *rest])

        for index in range(MAX_CHUNKS):
            chunk = await staged("chat", feed.next())
            if chunk is None:
                break
            taken.append(chunk)
            stage = "tts1" if index == 0 else None
            pcm = await staged("tts", clock.timed(stage, self.synthesize(chunk, budget)))
            paused = budget.clock()
            clock.first_audio()
            keep = partial(keep_from, index)
            yield ReplyChunk(pcm, chunk, question, used, keep, clock.latency_ms, clock.model)
            # The session waits here while the device plays: that time is not TTS work.
            budget.extend(budget.clock() - paused)
        else:
            log.info("reply cut at %d chunks", MAX_CHUNKS)
        if not taken:
            raise TurnError("llm_failed")

    async def __call__(
        self,
        pcm: bytes,
        history: History,
        *,
        notify: Notify = no_notify,
        tools: ToolContext | None = None,
    ) -> AsyncGenerator[ReplyChunk]:
        """One turn, and its turn.latency line however it ends."""
        self.turns = next(self._ids)
        clock = TurnClock(self.turns, self.timer)
        turn = self._turn(pcm, history, notify, clock, tools)
        if self.memory is not None:
            self.memory.pause()
        try:
            async with contextlib.aclosing(turn) as chunks:
                async for chunk in chunks:
                    yield chunk
        except TurnError as err:
            clock.fail(err.code)
            raise
        except Exception:
            clock.fail("internal")
            raise
        except BaseException:  # the session closed or cancelled the turn: latency stays
            clock.closed()
            raise
        finally:
            clock.log()
            if self.memory is not None:
                self.memory.resume()

    async def recall(self, text: str, clock: TurnClock) -> str:
        """The note of the long-term memory for this question; the memory learns from it later."""
        if self.memory is None:
            return ""
        self.memory.note(text)
        facts = await self.memory.recall(text)
        clock.mark("memory")
        clock.chat_started()  # the chat times leave the recall out
        return facts

    async def _turn(
        self,
        pcm: bytes,
        history: History,
        notify: Notify,
        clock: TurnClock,
        tools: ToolContext | None,
    ) -> AsyncGenerator[ReplyChunk]:
        answers = tools is not None and tools.awaits_answer()
        # Before any provider call.
        speech = await speech_only(pcm, MIN_ANSWER_MS if answers else MIN_SPEECH_MS)
        clock.mark("vad")
        budget = new_turn_budget(self.deadline_s)
        text = await staged(
            "stt", self.client.transcribe(pcm_to_wav(speech), self.language, budget)
        )
        text = text.strip()
        clock.mark("stt")
        if not text:
            raise TurnError("no_speech")
        clock.chat_started()
        await notify(text)  # the full text: the session cuts it for the device
        feed = SentenceFeed()
        used: list[ToolUse] = []  # filled by the chat task, read by the session at the end
        chat: asyncio.Task[None] | None = None
        rest = self.unspoken.get() if is_continue(text, self.language) else ()
        # The chat task never waits for playback (the feed has no size limit), so the
        # turn deadline bounds only its own work.
        if await confirmation_reply(tools, text, feed):  # no chat at all (D8)
            pass
        elif rest:
            for sentence in rest:
                feed.put(sentence)
            feed.end()
        else:
            self.unspoken.drop()  # "continue" means the newest reply
            facts = await self.recall(text, clock)
            clock.model = self.client.roles[CHAT].model
            chat = asyncio.create_task(
                self.read_chat(
                    self.messages(text, history, facts), budget, feed, clock, tools, used
                )
            )
        try:
            reply = self.speak(text, feed, budget, clock, tools, used)
            async with contextlib.aclosing(reply) as audio:
                async for chunk in audio:
                    yield chunk
        finally:
            if chat is not None:
                _cancel_quietly(chat)
