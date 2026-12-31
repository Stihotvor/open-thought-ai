"""Long-term memory across restarts, with a real Qdrant (OTA_TEST_QDRANT_URL)."""

import asyncio
import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from ota_server.db.retention import memory_days
from ota_server.memory.store import Fact, QdrantConfig, QdrantStore

from ..pg_support import AppInstance, owner_exec
from .fake_models import FakeModels
from .stack import Stack

URL_VAR = "OTA_TEST_QDRANT_URL"
LUNA = "The cat of the user is called Luna."
pytestmark = pytest.mark.skipif(not os.environ.get(URL_VAR), reason=f"{URL_VAR} is not set")


@pytest.fixture
def qdrant() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=os.environ[URL_VAR], trust_env=False) as client:
        yield client


@pytest.fixture
def memory_stack(stack: Stack, qdrant: httpx.Client) -> Iterator[Stack]:
    stack.env = {
        "OTA_QDRANT_URL": os.environ[URL_VAR],
        "OTA_EMBEDDINGS_MODEL": "embed-one",
        "OTA_EMBEDDINGS_RATE": "100",
        "OTA_EMBEDDINGS_BURST": "100",
        "OTA_MEMORY_IDLE_S": "0.1",
    }
    try:
        yield stack
    finally:
        stack.stop()
        for name in collections(stack, qdrant):
            qdrant.delete(f"/collections/{name}")


def collections(stack: Stack, qdrant: httpx.Client) -> list[str]:
    found = qdrant.get("/collections").json()["result"]["collections"]
    start = f"ota_{stack.instance.app.device_id}_mem_"
    return [c["name"] for c in found if c["name"].startswith(start)]


def wait_for(stack: Stack, line: str) -> None:
    deadline = time.monotonic() + 10
    while line not in stack.log():
        assert time.monotonic() < deadline, stack.log()
        time.sleep(0.05)


def teach(stack: Stack, models: FakeModels) -> None:
    models.heard.append("My cat is called Luna.")
    models.replies.extend(["Nice name.", f"- {LUNA}"])
    with stack.device() as device:
        device.ask()
        wait_for(stack, "memory learned 1 facts")


def ask_cat(stack: Stack, models: FakeModels) -> str:
    """The question as the chat model gets it."""
    models.heard.append("What is my cat called?")
    before = len(models.chats)
    with stack.device() as device:
        assert device.ask().end["reason"] == "done"
    return str(models.chats[before]["messages"][-1]["content"])


def status_page(stack: Stack) -> str:
    with stack.browser() as browser:
        browser.login()
        return browser.client.get("/").text


def test_a_fact_survives_a_restart(memory_stack: Stack, models: FakeModels) -> None:
    memory_stack.start()
    teach(memory_stack, models)
    memory_stack.restart()
    assert LUNA in ask_cat(memory_stack, models)
    assert "memory: ok" in status_page(memory_stack)
    assert "Luna" not in memory_stack.log()


def test_another_model_needs_a_reindex(
    memory_stack: Stack, models: FakeModels, qdrant: httpx.Client
) -> None:
    memory_stack.start()
    teach(memory_stack, models)
    memory_stack.env["OTA_EMBEDDINGS_MODEL"] = "embed-two"
    memory_stack.restart()
    assert LUNA not in ask_cat(memory_stack, models)
    assert "run ota-memory-reindex" in status_page(memory_stack)
    memory_stack.reindex()
    (name,) = collections(memory_stack, qdrant)
    assert name.endswith("_mem_embed-two")
    memory_stack.restart()
    assert LUNA in ask_cat(memory_stack, models)


def points(stack: Stack, qdrant: httpx.Client) -> int:
    urls = [f"/collections/{name}/points/count" for name in collections(stack, qdrant)]
    return sum(qdrant.post(url, json={}).json()["result"]["count"] for url in urls)


def test_forget_everything_deletes_the_facts(
    memory_stack: Stack, models: FakeModels, qdrant: httpx.Client
) -> None:
    memory_stack.start()
    teach(memory_stack, models)
    assert points(memory_stack, qdrant) == 1
    with memory_stack.browser() as browser:
        browser.login()
        assert browser.submit("/history", "/history/forget", confirm="yes").status_code == 303
    assert points(memory_stack, qdrant) == 0
    memory_stack.restart()
    assert LUNA not in ask_cat(memory_stack, models)


def test_forget_everything_says_when_qdrant_is_down(
    memory_stack: Stack, models: FakeModels
) -> None:
    memory_stack.env["OTA_QDRANT_URL"] = "http://127.0.0.1:9"
    memory_stack.start()
    ask_cat(memory_stack, models)
    with memory_stack.browser() as browser:
        browser.login()
        answer = browser.submit("/history", "/history/forget", confirm="yes")
        assert (answer.status_code, "long-term memory was not" in answer.text) == (503, True)
        assert "No conversations yet" in browser.client.get("/history").text


def test_a_qdrant_outage_does_not_break_a_turn(memory_stack: Stack, models: FakeModels) -> None:
    memory_stack.env["OTA_QDRANT_URL"] = "http://127.0.0.1:9"
    memory_stack.start()
    assert ask_cat(memory_stack, models).endswith("]\nWhat is my cat called?")
    assert "memory: unavailable" in status_page(memory_stack)


def test_old_facts_go_after_the_retention_days(
    app_instance: AppInstance,
) -> None:
    """The store calls that a turn does not make, against the real Qdrant."""
    owner_exec(
        app_instance,
        f"UPDATE {app_instance.schema}.settings SET memory_retention_days = 30",
    )
    app = app_instance.app
    days = memory_days(app)
    assert days == 30

    async def scenario() -> list[str]:
        async with httpx.AsyncClient(trust_env=False) as http:
            config = QdrantConfig(os.environ[URL_VAR], "")
            store = QdrantStore(config, http, app.device_id, "embed-one")
            await store.create(2)
            now = datetime.now(UTC)
            facts = [Fact(f"{age}", now - timedelta(days=age)) for age in (31, 29)]
            await store.add(facts, [[1.0, 0.0], [0.0, 1.0]])
            await store.delete_before(now - timedelta(days=days))
            left = [fact.text for fact in await store.read_all(store.name)]
            await store.drop(store.name)
            assert store.name not in await store.collections()
            return left

    assert asyncio.run(scenario()) == ["29"]
