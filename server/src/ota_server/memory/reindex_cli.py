"""ota-memory-reindex: move the long-term memory to the embedding model of OTA_EMBEDDINGS_MODEL.

Run it after a change of that model, then restart the server. All facts get their new vectors
before anything is deleted, so a model that fails loses nothing. Prints counts only, never a
fact. Exit 1 on an error.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from ..config import ENV_FILE, get_settings, model_env
from ..endpoints import EMBEDDINGS, ConfigError, load_roles
from ..logsetup import configure_logging, load_log_settings
from ..providers import ModelClient, ProviderError, make_http_client
from ..ratelimit import DeadlineExceeded, RateLimited, TurnBudget
from .store import QdrantStore, StoreError, load_qdrant

BATCH = 32  # texts per embeddings call
CALL_S = 120.0


async def reindex(client: ModelClient, store: QdrantStore) -> int:
    """Return the number of facts in the new collection."""
    names = await store.collections()
    # By text, the newest date: two collections may hold the same fact.
    found = [fact for name in names for fact in await store.read_all(name)]
    facts = list({f.text: f for f in sorted(found, key=lambda f: f.created_at)}.values())
    vectors: list[list[float]] = []
    for start in range(0, len(facts), BATCH):
        texts = [fact.text for fact in facts[start : start + BATCH]]
        vectors += await client.embed(texts, TurnBudget(deadline_s=CALL_S))
    if not facts:
        vectors = await client.embed(["ok"], TurnBudget(deadline_s=CALL_S))
    size = len(vectors[0])
    if store.name in names and await store.vector_size() != size:
        await store.drop(store.name)
        names.remove(store.name)
    if store.name not in names:
        await store.create(size)
    for start in range(0, len(facts), BATCH):
        await store.add(facts[start : start + BATCH], vectors[start : start + BATCH])
    for name in names:
        if name != store.name:
            await store.drop(name)
    return len(facts)


async def _run() -> int:
    env = model_env()
    config, roles = load_qdrant(env), load_roles(env)
    if config is None or EMBEDDINGS not in roles:
        raise ConfigError("OTA_QDRANT_URL and OTA_EMBEDDINGS_MODEL must be set")
    async with make_http_client() as http:
        client = ModelClient({EMBEDDINGS: roles[EMBEDDINGS]}, http)
        store = QdrantStore(config, http, get_settings().device_id, roles[EMBEDDINGS].model)
        return await reindex(client, store)


def main(argv: Sequence[str] | None = None) -> int:
    argparse.ArgumentParser(prog="ota-memory-reindex", description=__doc__).parse_args(argv)
    try:
        configure_logging(load_log_settings(ENV_FILE))
        count = asyncio.run(_run())
    except (ConfigError, StoreError, ProviderError, RateLimited, DeadlineExceeded) as exc:
        print(f"reindex failed: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:  # settings: the class only, it may hold a value
        print(f"reindex failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"reindexed {count} facts: restart the server now")
    return 0
