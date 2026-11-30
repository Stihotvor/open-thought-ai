"""Qdrant snapshot and restore on a real Qdrant. Every collection here is named ota_scratch_*."""

import secrets
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from ota_server.db.backup_settings import BackupSettings
from ota_server.db.names import SCRATCH_PREFIX, scratch_collection_name
from ota_server.db.qdrant import (
    QdrantError,
    list_collections,
    make_client,
    restore_snapshot,
    snapshot_collection,
)
from ota_server.db.restore_check import MSG_QDRANT_URL, RestoreError, run_qdrant_check

POINTS = 25
KEY_MARKER = "MARKER-key-9c1d"


def vector(i: int) -> list[float]:
    return [float(i), 1.0, 0.5, float(i % 3)]


@pytest.fixture
def client(qdrant_url: str, qdrant_api_key: str | None) -> Iterator[httpx.Client]:
    key = SecretStr(qdrant_api_key) if qdrant_api_key else None
    with make_client(SecretStr(qdrant_url), key) as found:
        yield found


@pytest.fixture
def collections(client: httpx.Client) -> Iterator[list[str]]:
    """Names to delete afterwards."""
    names: list[str] = []
    yield names
    for name in names:
        client.delete(f"/collections/{name}")


@pytest.fixture
def source(client: httpx.Client, collections: list[str]) -> str:
    name = f"{SCRATCH_PREFIX}src_{secrets.token_hex(6)}"
    collections.append(name)
    body = {"vectors": {"size": 4, "distance": "Dot"}}
    client.put(f"/collections/{name}", json=body).raise_for_status()
    points = [{"id": i, "vector": vector(i)} for i in range(1, POINTS + 1)]
    client.put(f"/collections/{name}/points", params={"wait": "true"}, json={"points": points})
    return name


def count(client: httpx.Client, name: str) -> int:
    response = client.post(f"/collections/{name}/points/count", json={"exact": True})
    response.raise_for_status()
    return int(response.json()["result"]["count"])


def test_snapshot_and_restore_round_trip(
    client: httpx.Client, source: str, collections: list[str], tmp_path: Path
) -> None:
    assert count(client, source) == POINTS
    archive = snapshot_collection(client, source, tmp_path)
    assert archive.is_file() and archive.stat().st_size > 0
    scratch = scratch_collection_name()
    collections.append(scratch)
    restore_snapshot(client, archive, scratch)
    assert count(client, scratch) == POINTS
    response = client.post(f"/collections/{scratch}/points", json={"ids": [7], "with_vector": True})
    response.raise_for_status()
    assert response.json()["result"][0]["vector"] == pytest.approx(vector(7), rel=1e-4)
    # The server-side snapshot copy was deleted.
    listed = client.get(f"/collections/{source}/snapshots").json()["result"]
    assert listed == []


def test_listing_uses_the_prefix(client: httpx.Client, source: str) -> None:
    assert source in list_collections(client, f"{SCRATCH_PREFIX}src_")
    assert list_collections(client, "ota_no_such_prefix_") == []


def test_restore_check_end_to_end(
    qdrant_url: str,
    qdrant_api_key: str | None,
    client: httpx.Client,
    source: str,
    tmp_path: Path,
) -> None:
    archive = snapshot_collection(client, source, tmp_path)
    before = list_collections(client, SCRATCH_PREFIX)
    cfg = BackupSettings(
        device_id="t1",
        test_qdrant_url=SecretStr(qdrant_url),
        test_qdrant_api_key=SecretStr(qdrant_api_key) if qdrant_api_key else None,
        qdrant_url=None,
    )
    assert run_qdrant_check(cfg, archive, POINTS) == POINTS
    assert list_collections(client, SCRATCH_PREFIX) == before  # it deleted its collection
    with pytest.raises(RestoreError, match="points: source 26, restored 25"):
        run_qdrant_check(cfg, archive, POINTS + 1)


def test_refuses_the_production_url_and_creates_nothing(
    qdrant_url: str, client: httpx.Client, source: str, tmp_path: Path
) -> None:
    archive = snapshot_collection(client, source, tmp_path)
    before = list_collections(client, "")
    same = BackupSettings(
        device_id="t1",
        test_qdrant_url=SecretStr(qdrant_url),
        qdrant_url=SecretStr(qdrant_url + "/"),
    )
    unset = BackupSettings(device_id="t1", qdrant_url=None, test_qdrant_url=None)
    for cfg in (same, unset):
        with pytest.raises(RestoreError, match=MSG_QDRANT_URL):
            run_qdrant_check(cfg, archive, POINTS)
    assert list_collections(client, "") == before


def test_failure_leaks_no_key_or_url(qdrant_url: str, tmp_path: Path) -> None:
    bad = make_client(SecretStr(qdrant_url), SecretStr(KEY_MARKER))  # wrong key, or no auth
    with bad, pytest.raises(QdrantError) as info:
        snapshot_collection(bad, f"{SCRATCH_PREFIX}missing_{secrets.token_hex(4)}", tmp_path)
    for text_ in (str(info.value), repr(info.value), repr(info.value.args)):
        assert KEY_MARKER not in text_
        assert qdrant_url not in text_
    assert info.value.__cause__ is None
