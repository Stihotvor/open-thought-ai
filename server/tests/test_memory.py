"""Long-term memory: learn from what the user said, recall it, forget it."""

import asyncio
import json
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from functools import wraps
from typing import Any

import httpx
import pytest
from fake_endpoint import make_client
from fake_qdrant import FakeQdrant
from fakes import ENV, SILENCE, SPEECH, Endpoint, sse
from word_vectors import word_vector

from ota_server.endpoints import ConfigError
from ota_server.memory import service
from ota_server.memory.facts import MAX_FACT_CHARS, facts_note, parse_facts
from ota_server.memory.reindex_cli import reindex
from ota_server.memory.service import MODEL_CHANGED, OK, UNAVAILABLE, Memory
from ota_server.memory.store import Fact, QdrantStore, StoreError, load_qdrant
from ota_server.pipeline import VoicePipeline
from ota_server.protocol import TurnError
from ota_server.ratelimit import TurnBudget

QDRANT = "https://qdrant.example.test"
MEMORY_ENV = {
    **ENV,
    "OTA_EMBEDDINGS_MODEL": "Embed/v1.0",
    "OTA_EMBEDDINGS_RATE": "100",
    "OTA_CHAT_BURST": "100",
    "OTA_STT_BURST": "100",
    "OTA_TTS_BURST": "100",
    "OTA_EMBEDDINGS_BURST": "100",
    "OTA_QDRANT_URL": QDRANT,
    "OTA_QDRANT_KEY": "qdrant-key",
}
NAME = "ota_kitchen_mem_embed-v1-0"
LUNA = "The cat is called Luna."


def sync(test: Callable[..., Coroutine[Any, Any, None]]) -> Callable[..., None]:
    @wraps(test)
    def run(*args: Any, **kwargs: Any) -> None:
        asyncio.run(test(*args, **kwargs))

    return run


class World(Endpoint):
    """The models and Qdrant. `learned` is the answer to a learning call."""

    def __init__(self, idle_s: float = 0.01) -> None:
        super().__init__(transcript="My cat is called Luna.", reply="Nice name.")
        self.qdrant = FakeQdrant()
        self.learned = f"- {LUNA}"
        self.learning: list[str] = []  # the user message of each learning call
        self.embed_status = 200
        self.now = datetime(2026, 12, 1, 12, tzinfo=UTC)
        self.client = make_client(self, MEMORY_ENV)
        config = load_qdrant(MEMORY_ENV)
        assert config is not None
        self.store = QdrantStore(config, self.client.http, "kitchen", "Embed/v1.0")
        self.memory = Memory(
            self.client, self.store, "English", idle_s=idle_s, now=lambda: self.now
        )
        self.pipeline = VoicePipeline(self.client, "en", "voice-1", memory=self.memory)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.host == "qdrant.example.test":
            assert "authorization" not in req.headers  # no model key leaves for Qdrant
            return self.qdrant(req)
        assert "api-key" not in req.headers
        body = req.content
        if req.url.path.endswith("/embeddings"):
            texts = json.loads(body)["input"]
            data = [{"index": i, "embedding": word_vector(t)} for i, t in enumerate(texts)]
            return httpx.Response(self.embed_status, json={"data": data[::-1]})
        if req.url.path.endswith("/chat/completions"):
            messages = json.loads(body)["messages"]
            if "long-term facts" in messages[0]["content"]:
                self.learning.append(messages[1]["content"])
                return httpx.Response(200, text=sse(self.learned))
        return super().__call__(req)

    async def ask(self, text: str) -> str:
        """One turn. Returns the newest message that the chat model got."""
        self.transcript = text
        async for _ in self.pipeline(SPEECH, ()):
            pass
        return str(self.chats[-1][-1]["content"])

    async def settle(self) -> None:
        """Wait for the learning."""
        while (task := self.memory._task) is not None and not task.done():
            await asyncio.wait([task])


@sync
async def test_a_fact_is_learned_and_recalled() -> None:
    world = World()
    assert await world.ask("My cat is called Luna.") == "My cat is called Luna."
    await world.settle()
    assert world.qdrant.texts(NAME) == [LUNA]
    assert world.learning == [
        "Today is Tuesday, 1 December 2026. Tomorrow is Wednesday, 2 December 2026. "
        "The user said:\n- My cat is called Luna."
    ]
    asked = await world.ask("What is my cat called?")
    assert f"2026-12-01: {LUNA}]\nWhat is my cat called?" in asked
    assert set(world.qdrant.keys) == {"qdrant-key"}


@sync
async def test_only_user_words_are_learned_in_one_call_when_it_is_quiet() -> None:
    world = World(idle_s=0.2)
    await world.ask("I like tea.")
    await world.ask("My son is Adam.")
    assert world.learning == []
    await world.settle()
    (said,) = world.learning
    assert said.endswith("- I like tea.\n- My son is Adam.")
    assert world.reply not in said


@sync
async def test_a_turn_stops_the_learning_and_the_words_stay() -> None:
    world = World(idle_s=0.05)
    await world.ask("I like tea.")
    turn = world.pipeline(SPEECH, ())
    await anext(turn)  # the reply plays
    await asyncio.sleep(0.15)
    assert world.learning == []
    await turn.aclose()
    await world.settle()
    assert "I like tea." in world.learning[0]


@sync
async def test_overlapping_turns_hold_the_learning() -> None:
    world = World(idle_s=0)
    world.memory.note("I like tea.")
    world.memory.pause()
    world.memory.pause()  # barge-in: the new turn begins before the old one has ended
    world.memory.resume()
    await asyncio.sleep(0.02)
    assert world.learning == []
    world.memory.resume()
    await world.settle()
    assert len(world.learning) == 1


@sync
async def test_silence_teaches_nothing() -> None:
    world = World()
    with pytest.raises(TurnError):
        async for _ in world.pipeline(SILENCE, ()):
            pass
    await world.settle()
    assert world.learning == [] and world.qdrant.sizes == {}


@sync
async def test_no_facts_store_nothing() -> None:
    world = World()
    for answer in ("none", "I found nothing."):
        world.learned = answer
        await world.ask("What time is it?")
        await world.settle()
        assert world.qdrant.texts(NAME) == []
    assert len(world.learning) == 2
    assert "What time is it?\n-" not in world.learning[1]  # the first words are done


@sync
async def test_the_same_fact_is_stored_once_with_the_new_date() -> None:
    world = World()
    for day in (1, 2):
        world.now = datetime(2026, 12, day, tzinfo=UTC)
        await world.ask("My cat is called Luna.")
        await world.settle()
    (point,) = world.qdrant.points[NAME].values()
    assert point["payload"]["created_at"].startswith("2026-12-02")


@pytest.mark.parametrize("broken", ["qdrant", "embeddings"])
@sync
async def test_a_failure_does_not_break_a_turn(
    broken: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG", logger="ota_server")
    world = World()
    if broken == "qdrant":
        world.qdrant.fail = 500
    else:
        world.embed_status = 500
    assert await world.ask("My cat is called Luna.") == "My cat is called Luna."
    await world.settle()
    assert world.memory.state == UNAVAILABLE
    assert "Luna" not in caplog.text and "qdrant-key" not in caplog.text
    world.qdrant.fail, world.embed_status = 0, 200
    await world.ask("Hello.")  # it recovers, and learns the words that waited
    await world.settle()
    assert world.memory.state == OK
    assert world.qdrant.texts(NAME) == [LUNA]


@sync
async def test_a_slow_memory_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "RECALL_S", 0.05)
    world = World(idle_s=60)

    async def slow(*_: Any) -> list[Fact]:
        await asyncio.sleep(30)
        return []

    monkeypatch.setattr(world.store, "search", slow)
    assert await asyncio.wait_for(world.ask("Hello."), 5) == "Hello."
    await world.memory.clear()


@sync
async def test_clear_forgets_stored_and_waiting_facts() -> None:
    world = World(idle_s=0.05)
    world.qdrant.put("ota_kitchen_mem_old", 3, ["old"])
    world.qdrant.put("ota_kitchen_2_mem_embed-v1-0", 3, ["other device"])
    world.qdrant.put(NAME, 64, [LUNA])
    world.memory.note("I like tea.")
    world.memory.pause()
    world.memory.resume()
    await world.memory.clear()
    await asyncio.sleep(0.1)
    assert world.learning == []
    assert world.qdrant.texts(NAME) == []
    assert sorted(world.qdrant.sizes) == ["ota_kitchen_2_mem_embed-v1-0", NAME]
    assert world.memory.state == OK


@sync
async def test_a_turn_that_runs_during_clear_teaches_nothing() -> None:
    world = World()
    turn = world.pipeline(SPEECH, ())
    world.memory.pause()  # a turn whose words are not known yet
    await world.memory.clear()
    world.memory.note("My cat is called Luna.")
    world.memory.resume()
    await world.settle()
    assert world.learning == []
    async for _ in turn:  # the next turn teaches again
        pass
    await world.settle()
    assert world.qdrant.texts(NAME) == [LUNA]


@sync
async def test_clear_says_when_it_failed() -> None:
    world = World()
    world.qdrant.fail = 503
    with pytest.raises(StoreError):
        await world.memory.clear()


@pytest.mark.parametrize(("name", "size"), [("ota_kitchen_mem_old", 64), (NAME, 3)])
@sync
async def test_another_model_turns_the_memory_off_until_reindex(name: str, size: int) -> None:
    world = World()
    texts = [f"Fact {i}." for i in range(130)]  # more than one page and one batch
    world.qdrant.put(name, size, texts)
    await world.memory.check()
    assert world.memory.state == MODEL_CHANGED
    assert await world.ask("Fact 7?") == "Fact 7?"
    await world.settle()
    assert world.learning == []
    assert await reindex(world.client, world.store) == 130
    assert world.qdrant.sizes == {NAME: 64}
    assert world.qdrant.texts(NAME) == sorted(texts)
    dates = {p["payload"]["created_at"] for p in world.qdrant.points[NAME].values()}
    assert dates == {"2026-01-01T00:00:00+00:00"}


@sync
async def test_reindex_with_a_broken_model_deletes_nothing() -> None:
    world = World()
    world.qdrant.put("ota_kitchen_mem_old", 3, [LUNA])
    world.embed_status = 500
    with pytest.raises(Exception, match="embeddings"):
        await reindex(world.client, world.store)
    assert world.qdrant.texts("ota_kitchen_mem_old") == [LUNA]


@sync
async def test_run_checks_then_purges_old_facts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "FIRST_PURGE_S", 0)
    world = World()
    await world.memory.check()
    dates = [world.now - timedelta(days=d) for d in (31, 29)]
    facts = [Fact("old", dates[0]), Fact("young", dates[1])]
    await world.store.add(facts, [word_vector(f.text) for f in facts])
    async with world.memory.running(lambda: 30):
        async with asyncio.timeout(5):
            while len(world.qdrant.points[NAME]) > 1:
                await asyncio.sleep(0.01)
    assert world.qdrant.texts(NAME) == ["young"]


@sync
async def test_a_failed_purge_is_logged_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(service, "FIRST_PURGE_S", 0)
    world = World()

    def no_database() -> int:
        raise OSError("secret host")

    async with world.memory.running(no_database):
        async with asyncio.timeout(5):
            while "purge failed (OSError)" not in caplog.text:
                await asyncio.sleep(0.01)
    assert "secret host" not in caplog.text


@pytest.mark.parametrize(
    ("answer", "facts"),
    [
        ("- A.\n- B.", ["A.", "B."]),
        ("Here:\n\n  - A.\n- A.\n- \nDone.", ["A."]),
        ("- „Śmieci” we [wtorek].", ["„Śmieci” we (wtorek)."]),
        (f"- A.\n- {'x' * (MAX_FACT_CHARS + 1)}", ["A."]),
        ("none", []),
        ("", []),
    ],
)
def test_parse_facts(answer: str, facts: list[str]) -> None:
    assert parse_facts(answer) == facts


def test_facts_note_is_one_line_with_the_newest_last() -> None:
    new = Fact("Likes [tea]\nnow", datetime(2026, 2, 1, tzinfo=UTC))
    old = Fact("Likes coffee", datetime(2026, 1, 1, tzinfo=UTC))
    note = facts_note([new, old])
    assert note.endswith("2026-01-01: Likes coffee; 2026-02-01: Likes (tea) now]\n")
    assert note.count("\n") == 1
    assert facts_note([]) == ""


def test_qdrant_settings_follow_the_endpoint_rules() -> None:
    assert load_qdrant({}) is None
    assert load_qdrant({"OTA_QDRANT_URL": "http://127.0.0.1:6333/"}) is not None
    with pytest.raises(ConfigError):
        load_qdrant({"OTA_QDRANT_URL": "http://192.168.1.5:6333"})
    lan = {"OTA_QDRANT_URL": "http://192.168.1.5:6333", "OTA_ALLOW_INSECURE_MODEL_ENDPOINT": "1"}
    assert load_qdrant(lan) is not None
    with pytest.raises(ConfigError):
        load_qdrant({"OTA_QDRANT_URL": QDRANT, "OTA_QDRANT_KEY": "a b"})
    shown = repr(load_qdrant({"OTA_QDRANT_URL": QDRANT, "OTA_QDRANT_KEY": "hidden"}))
    assert "hidden" not in shown and "example" not in shown


@pytest.mark.parametrize(
    "data",
    [
        [],
        [{"index": 0, "embedding": []}],
        [{"index": 0, "embedding": ["x"]}],
        [{"embedding": [1.0]}],
    ],
)
@sync
async def test_a_broken_embeddings_answer_fails(data: list[Any]) -> None:
    client = make_client(lambda _req: httpx.Response(200, json={"data": data}), MEMORY_ENV)
    with pytest.raises(Exception, match="embeddings: call failed"):
        await client.embed(["a"], TurnBudget())
