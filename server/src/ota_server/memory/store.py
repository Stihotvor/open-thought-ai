"""The Qdrant REST calls of the long-term memory. Needs Qdrant 1.10 or newer.

One collection per device and embedding model: ota_<device_id>_mem_<model_tag>. Errors carry
the operation and the HTTP status only: never the URL, the key or a fact.
"""

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from ..endpoints import INSECURE_FLAG, ConfigError, check_url

TIMEOUT_S = 10.0
PAGE = 100  # points per scroll call
FACT_IDS = uuid.UUID("5a0f4f0e-3c0b-4d43-9f3e-0c6c0f0b7d11")  # namespace: same text, same point


class StoreError(Exception):
    """A Qdrant call failed."""

    def __init__(self, action: str, status: int | None = None) -> None:
        super().__init__(f"qdrant {action}: " + (f"HTTP {status}" if status else "call failed"))
        self.status = status


@dataclass(frozen=True)
class QdrantConfig:
    url: str = field(repr=False)
    key: str = field(repr=False)


def load_qdrant(env: Mapping[str, str]) -> QdrantConfig | None:
    """OTA_QDRANT_URL and OTA_QDRANT_KEY, with the URL and key rules of the model endpoints.
    None without a URL: the memory is off."""
    url = env.get("OTA_QDRANT_URL", "").rstrip("/")
    key = env.get("OTA_QDRANT_KEY", "")
    if not url:
        return None
    check_url("qdrant", url, env.get(INSECURE_FLAG) == "1")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise ConfigError("qdrant: key must be printable ASCII without spaces")
    return QdrantConfig(url, key)


@dataclass(frozen=True)
class Fact:
    text: str
    created_at: datetime


def model_tag(model: str) -> str:
    """The model name for a collection name. No "_", so a name splits in one way only."""
    return re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")


def _fact(point: Any) -> Fact:
    payload = point["payload"]
    return Fact(str(payload["text"]), datetime.fromisoformat(payload["created_at"]))


class QdrantStore:
    def __init__(
        self, config: QdrantConfig, http: httpx.AsyncClient, device_id: str, model: str
    ) -> None:
        self._config = config
        self._http = http
        self._ours = re.compile(rf"ota_{re.escape(device_id)}_mem_[a-z0-9-]+")
        self.name = f"ota_{device_id}_mem_{model_tag(model)}"

    async def _call(self, action: str, method: str, path: str, body: Any = None) -> Any:
        """The `result` of one call."""
        headers = {"api-key": self._config.key} if self._config.key else {}
        try:
            resp = await self._http.request(
                method, self._config.url + path, json=body, headers=headers, timeout=TIMEOUT_S
            )
            if resp.status_code != 200:
                raise StoreError(action, resp.status_code)
            return resp.json()["result"]
        except (httpx.HTTPError, ValueError, LookupError, TypeError):
            raise StoreError(action) from None

    async def collections(self) -> list[str]:
        """The memory collections of this device, for every embedding model."""
        result = await self._call("list", "GET", "/collections")
        try:
            names = [str(c["name"]) for c in result["collections"]]
        except (LookupError, TypeError):
            raise StoreError("list") from None
        return [name for name in names if self._ours.fullmatch(name)]

    async def vector_size(self) -> int:
        info = await self._call("info", "GET", f"/collections/{self.name}")
        try:
            return int(info["config"]["params"]["vectors"]["size"])
        except (LookupError, TypeError, ValueError):
            raise StoreError("info") from None

    async def create(self, size: int) -> None:
        """The collection, and the index that the purge filter uses."""
        path = f"/collections/{self.name}"
        vectors = {"vectors": {"size": size, "distance": "Cosine"}}
        await self._call("create", "PUT", path, vectors)
        index = {"field_name": "created_at", "field_schema": "datetime"}
        await self._call("index", "PUT", f"{path}/index?wait=true", index)

    async def drop(self, name: str) -> None:
        await self._call("drop", "DELETE", f"/collections/{name}")

    async def add(self, facts: Sequence[Fact], vectors: Sequence[Sequence[float]]) -> None:
        """Store facts. A fact with the same words as a stored one replaces it."""
        points = [
            {
                "id": str(uuid.uuid5(FACT_IDS, fact.text.casefold())),
                "vector": list(vector),
                "payload": {"text": fact.text, "created_at": fact.created_at.isoformat()},
            }
            for fact, vector in zip(facts, vectors, strict=True)
        ]
        await self._call(
            "add", "PUT", f"/collections/{self.name}/points?wait=true", {"points": points}
        )

    async def search(self, vector: Sequence[float], limit: int) -> list[Fact]:
        """The facts nearest to vector."""
        body = {"query": list(vector), "limit": limit, "with_payload": True}
        result = await self._call("search", "POST", f"/collections/{self.name}/points/query", body)
        try:
            return [_fact(point) for point in result["points"]]
        except (LookupError, TypeError, ValueError):
            raise StoreError("search") from None

    async def read_all(self, name: str) -> list[Fact]:
        """Every fact of one collection."""
        facts: list[Fact] = []
        offset: Any = None
        while True:
            body = {"limit": PAGE, "with_payload": True, "offset": offset}
            page = await self._call("read", "POST", f"/collections/{name}/points/scroll", body)
            try:
                facts += [_fact(point) for point in page["points"]]
                offset = page["next_page_offset"]
            except (LookupError, TypeError, ValueError):
                raise StoreError("read") from None
            if offset is None:
                return facts

    async def delete_before(self, cutoff: datetime) -> None:
        old = {"key": "created_at", "range": {"lt": cutoff.astimezone(UTC).isoformat()}}
        path = f"/collections/{self.name}/points/delete?wait=true"
        await self._call("purge", "POST", path, {"filter": {"must": [old]}})
