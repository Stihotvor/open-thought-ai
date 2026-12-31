"""Stage times of a voice turn: one `turn.latency` line per turn (T2)."""

import asyncio
import inspect
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from fakes import SPEECH, Endpoint, pipeline_for

from ota_server import pipeline as pipeline_module
from ota_server.pipeline import SentenceFeed, TimerFactory, TurnClock, VoicePipeline
from ota_server.protocol import BYTES_PER_SECOND, TurnError
from ota_server.providers import new_turn_budget
from ota_server.timing import StageTimer, TurnTiming, parse_line

GOOD_STAGES = {
    "vad",
    "stt",
    "chat_first_sentence",
    "chat_full",
    "tts1",
}


async def drain(pipeline: VoicePipeline) -> bytes:
    return b"".join([chunk.pcm async for chunk in pipeline(SPEECH, ())])


def turns(endpoint: Endpoint, count: int = 1) -> list[bytes]:
    """Run count turns on one pipeline. Return the audio of each (b"" when refused)."""
    pipeline = pipeline_for(endpoint)
    out: list[bytes] = []
    for _ in range(count):
        try:
            out.append(asyncio.run(drain(pipeline)))
        except TurnError:
            out.append(b"")
    return out


def lines(caplog: pytest.LogCaptureFixture) -> list[TurnTiming]:
    parsed = [parse_line(r.getMessage()) for r in caplog.records if r.levelno == logging.INFO]
    return [p for p in parsed if p is not None]


@pytest.fixture(autouse=True)
def info_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)


def test_a_good_turn_logs_all_stages(caplog: pytest.LogCaptureFixture) -> None:
    audio = turns(Endpoint(reply="Dobrze. A ty?"))
    assert len(audio[0]) == BYTES_PER_SECOND
    [line] = lines(caplog)
    assert line.code == "ok"
    assert line.turn_id == 1
    assert line.latency_ms is not None
    assert set(line.stages) >= GOOD_STAGES
    assert all(ms >= 0 for ms in line.stages.values())


def test_chat_first_sentence_is_within_chat_full(caplog: pytest.LogCaptureFixture) -> None:
    turns(Endpoint(reply="Dobrze. A ty?"))
    [line] = lines(caplog)
    assert line.stages["chat_first_sentence"] <= line.stages["chat_full"]


def test_each_turn_logs_its_own_line(caplog: pytest.LogCaptureFixture) -> None:
    turns(Endpoint(), count=2)
    first, second = lines(caplog)
    assert (first.turn_id, second.turn_id) == (1, 2)
    assert set(first.stages) == set(second.stages)


def test_a_failed_turn_logs_its_code(caplog: pytest.LogCaptureFixture) -> None:
    audio = turns(Endpoint(fail={"/v1/chat/completions": 500}))
    assert audio == [b""]
    [line] = lines(caplog)
    assert line.code == "llm_failed"
    assert line.latency_ms is None
    assert {"vad", "stt"} <= set(line.stages)
    assert "chat_full" not in line.stages


def test_a_turn_refused_before_any_provider_call_logs_its_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pipeline = pipeline_for(Endpoint())

    async def silent() -> None:
        async for _ in pipeline(bytes(BYTES_PER_SECOND), ()):
            pass

    with pytest.raises(TurnError):
        asyncio.run(silent())
    [line] = lines(caplog)
    assert line.code == "no_speech"
    assert line.latency_ms is None


def test_no_text_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    turns(Endpoint(transcript="SECRET-Q", reply="SECRET-A. Two."))
    assert len(lines(caplog)) == 1
    for record in caplog.records:
        if record.levelno == logging.INFO:
            assert "SECRET-Q" not in record.getMessage()
            assert "SECRET-A" not in record.getMessage()


def test_a_reply_without_a_sentence_end(caplog: pytest.LogCaptureFixture) -> None:
    audio = turns(Endpoint(reply="ok"))
    assert len(audio[0]) == BYTES_PER_SECOND // 2
    [line] = lines(caplog)
    assert line.code == "ok"
    assert "chat_first_sentence" not in line.stages
    assert "chat_full" in line.stages


class RaisingTimer(StageTimer):
    def start(self) -> None:
        raise RuntimeError("start")

    def mark(self, stage: str) -> None:
        raise RuntimeError(stage)

    def latency_ms(self) -> int | None:
        raise RuntimeError("latency")


def test_a_timer_error_does_not_break_a_turn() -> None:
    audio = asyncio.run(drain(pipeline_for(Endpoint(reply="Dobrze. A ty?"), RaisingTimer)))
    assert len(audio) == BYTES_PER_SECOND


def test_a_turn_closed_after_the_first_chunk_logs_one_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pipeline = pipeline_for(Endpoint(reply="Hi. Two. Three."))

    async def first_chunk() -> None:
        chunks = pipeline(SPEECH, ())
        await anext(chunks)
        await chunks.aclose()

    asyncio.run(first_chunk())
    [line] = lines(caplog)
    assert line.code == "closed"
    assert line.latency_ms is not None
    assert "tts1" in line.stages


class NullClock:
    """A TurnClock that does nothing: the turn without timing."""

    def __init__(self, turn_id: int) -> None:
        self.code = "ok"
        self.latency_ms: int | None = None
        self.model: str | None = None

    def mark(self, stage: str) -> None:
        pass

    def chat_started(self) -> None:
        pass

    def first_sentence(self) -> None:
        pass

    def chat_done(self) -> None:
        pass

    async def timed[T](self, stage: str | None, step: Awaitable[T]) -> T:
        return await step

    def fail(self, code: str) -> None:
        pass

    def closed(self) -> None:
        pass

    def first_audio(self) -> None:
        pass

    def log(self) -> None:
        pass


def fastest_turn(pipeline: VoicePipeline, runs: int) -> float:
    best = float("inf")
    for _ in range(runs):
        start = time.perf_counter()
        asyncio.run(drain(pipeline))
        best = min(best, time.perf_counter() - start)
    return best


@pytest.mark.perf
def test_overhead_is_one_ms_or_less(monkeypatch: pytest.MonkeyPatch) -> None:
    timed, plain = pipeline_for(Endpoint()), pipeline_for(Endpoint())
    real_clock = pipeline_module.TurnClock
    timed_best, plain_best = float("inf"), float("inf")
    for _ in range(10):  # interleaved, so machine load hits both the same
        monkeypatch.setattr(pipeline_module, "TurnClock", real_clock)
        timed_best = min(timed_best, fastest_turn(timed, 3))
        monkeypatch.setattr(pipeline_module, "TurnClock", NullClock)
        plain_best = min(plain_best, fastest_turn(plain, 3))
    assert (timed_best - plain_best) * 1000 <= 1


def chat_sentences(
    deltas: list[str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> tuple[list[str], TurnTiming]:
    """Run read_chat on the deltas. Return the feed chunks and the clock line."""
    pipeline = pipeline_for(Endpoint())

    async def chat(messages: Any, budget: Any) -> AsyncIterator[str]:
        for delta in deltas:
            yield delta

    monkeypatch.setattr(pipeline.client, "chat", chat)
    clock = TurnClock(1)
    clock.chat_started()
    feed = SentenceFeed()

    async def read() -> list[str]:
        await pipeline.read_chat([], new_turn_budget(), feed, clock, None, [])
        return [chunk async for chunk in chunks(feed)]

    sentences = asyncio.run(read())
    caplog.clear()
    clock.log()
    [line] = lines(caplog)
    return sentences, line


async def chunks(feed: SentenceFeed) -> AsyncIterator[str]:
    while (chunk := await feed.next()) is not None:
        yield chunk


@pytest.mark.parametrize(
    ("deltas", "sentences", "seen"),
    [
        (["Hi", ". ", "there"], ["Hi.", "there"], True),
        (["Hi.", " there"], ["Hi.", "there"], True),  # the end is split across two deltas
        (["Hi", " there", " friend"], ["Hi there friend"], False),
    ],
)
def test_chat_is_cut_into_sentences(
    deltas: list[str],
    sentences: list[str],
    seen: bool,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    got, line = chat_sentences(deltas, monkeypatch, caplog)
    assert got == sentences
    assert ("chat_first_sentence" in line.stages) is seen


def test_tts1_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    turns(Endpoint(reply="Dobrze. A ty?"))
    [line] = lines(caplog)
    assert "tts1" in line.stages


def test_closed_keeps_the_latency(caplog: pytest.LogCaptureFixture) -> None:
    clock = TurnClock(1)
    clock.first_audio()
    clock.closed()
    caplog.clear()
    clock.log()
    [line] = lines(caplog)
    assert (line.code, line.latency_ms is not None) == ("closed", True)


class CountingClock:
    """A fake clock that counts its reads."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> float:
        self.calls += 1
        return float(self.calls)


async def one() -> int:
    return 1


def reads(clock: CountingClock, call: Callable[[], object]) -> int:
    before = clock.calls
    call()
    return clock.calls - before


def counting(clock: CountingClock) -> TimerFactory:
    return lambda: StageTimer(clock)


def run_budget_calls(
    clock: CountingClock, timer: TimerFactory | None = None
) -> list[tuple[str, int]]:
    """Make each TurnClock call once, in a fixed order. Return (name, reads) of each."""
    out: list[tuple[str, int]] = []
    turn: TurnClock | None = None

    def step(name: str, call: Callable[[], object]) -> None:
        out.append((name, reads(clock, call)))

    def make() -> None:
        nonlocal turn
        turn = TurnClock(1, timer or counting(clock))

    step("init", make)
    assert turn is not None
    t = turn
    step("mark", lambda: t.mark("vad"))
    step("chat_started", t.chat_started)
    step("first_sentence", t.first_sentence)
    step("first_sentence again", t.first_sentence)
    step("chat_done", t.chat_done)
    step("first_audio", t.first_audio)
    step("first_audio again", t.first_audio)
    step("timed stage", lambda: asyncio.run(t.timed("tts1", one())))
    step("timed none", lambda: asyncio.run(t.timed(None, one())))
    step("fail", lambda: t.fail("llm_failed"))
    step("closed", t.closed)
    step("log", t.log)
    return out


BUDGET = [
    ("init", 1),
    ("mark", 1),
    ("chat_started", 1),
    ("first_sentence", 1),
    ("first_sentence again", 0),
    ("chat_done", 1),
    ("first_audio", 1),
    ("first_audio again", 0),
    ("timed stage", 2),
    ("timed none", 0),
    ("fail", 0),
    ("closed", 0),
    ("log", 0),
]


@pytest.fixture
def counting_clock() -> CountingClock:
    return CountingClock()


def turn_latency_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage().startswith("turn.latency")]


def test_clock_reads_stay_within_budget(
    counting_clock: CountingClock, caplog: pytest.LogCaptureFixture
) -> None:
    assert run_budget_calls(counting_clock) == BUDGET
    assert len(turn_latency_records(caplog)) == 1
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


def test_chat_done_without_chat_started_reads_nothing(counting_clock: CountingClock) -> None:
    clock = TurnClock(1, counting(counting_clock))
    assert reads(counting_clock, clock.chat_done) == 0


def test_only_timed_is_a_coroutine_function() -> None:
    members = dict(inspect.getmembers(TurnClock, inspect.isfunction))
    assert inspect.iscoroutinefunction(members.pop("timed"))
    assert [n for n, f in members.items() if inspect.iscoroutinefunction(f)] == []


def test_timer_failure_reads_nothing(caplog: pytest.LogCaptureFixture) -> None:
    fake = CountingClock()

    def boom() -> StageTimer:
        raise RuntimeError("boom")

    assert [n for n, _ in run_budget_calls(fake, boom)] == [n for n, _ in BUDGET]
    assert fake.calls == 0
    assert len(turn_latency_records(caplog)) == 1


WHOLE_TURN_READS = 9
STT_FAILED_TURN_READS = 2  # turn start and the vad mark: a failed stage stores no time


def test_whole_turn_clock_reads(counting_clock: CountingClock) -> None:
    asyncio.run(drain(pipeline_for(Endpoint(), counting(counting_clock))))
    assert counting_clock.calls == WHOLE_TURN_READS


def test_failed_turn_clock_reads(
    counting_clock: CountingClock, caplog: pytest.LogCaptureFixture
) -> None:
    pipeline = pipeline_for(
        Endpoint(fail={"/v1/audio/transcriptions": 500}), counting(counting_clock)
    )
    with pytest.raises(TurnError) as raised:
        asyncio.run(drain(pipeline))
    assert raised.value.code == "stt_failed"
    assert len(turn_latency_records(caplog)) == 1
    assert counting_clock.calls == STT_FAILED_TURN_READS
