"""Qdrant REST snapshot client for the backup and the restore check.

The calls take an httpx.Client so tests can inject a MockTransport. The API key
goes only in the api-key header. Every failure becomes a QdrantError with a
fixed message, raised from None, so no URL, key or response body leaks.
"""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

ERROR_MESSAGE = "Qdrant request failed"
TIMEOUT = httpx.Timeout(600.0, connect=10.0)


class QdrantError(Exception):
    """A Qdrant call failed. The message is fixed on purpose."""

    def __init__(self) -> None:
        super().__init__(ERROR_MESSAGE)


def make_client(
    url: SecretStr,
    api_key: SecretStr | None,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    """An httpx.Client for one Qdrant instance. The key is sent as the api-key header."""
    headers = {"api-key": api_key.get_secret_value()} if api_key else {}
    return httpx.Client(
        base_url=url.get_secret_value(),
        headers=headers,
        timeout=TIMEOUT,
        transport=transport,
    )


@contextmanager
def _guard() -> Iterator[None]:
    """Turn any httpx or response-shape error into a fixed-message QdrantError."""
    try:
        yield
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        raise QdrantError from None


def _result(response: httpx.Response) -> Any:
    response.raise_for_status()
    return response.json()["result"]


def list_collections(client: httpx.Client, prefix: str) -> list[str]:
    """Names of the collections that start with prefix, sorted."""
    with _guard():
        result = _result(client.get("/collections"))
        names = [str(c["name"]) for c in result["collections"]]
    return sorted(n for n in names if n.startswith(prefix))


def _download(client: httpx.Client, collection: str, snapshot: str, dest: Path) -> None:
    url = f"/collections/{collection}/snapshots/{snapshot}"
    with client.stream("GET", url) as response:
        response.raise_for_status()
        with dest.open("wb") as out:
            for chunk in response.iter_bytes():
                out.write(chunk)


def _delete(client: httpx.Client, collection: str, snapshot: str) -> None:
    """Best-effort delete of the server-side copy."""
    with suppress(httpx.HTTPError):
        client.delete(f"/collections/{collection}/snapshots/{snapshot}")


def snapshot_collection(client: httpx.Client, name: str, dest_dir: Path) -> Path:
    """Create one snapshot of a collection, download it into dest_dir, delete the server copy."""
    snapshot = ""
    dest = dest_dir / "unset"
    try:
        with _guard():
            result = _result(client.post(f"/collections/{name}/snapshots", params={"wait": "true"}))
            snapshot = str(result["name"])
            dest = dest_dir / f"{name}--{Path(snapshot).name}"
            _download(client, name, snapshot, dest)
    except QdrantError:
        dest.unlink(missing_ok=True)
        raise
    finally:
        if snapshot:
            _delete(client, name, snapshot)
    return dest


def restore_snapshot(client: httpx.Client, path: Path, scratch_collection: str) -> None:
    """Upload a snapshot file into a scratch collection (priority=snapshot)."""
    with _guard(), path.open("rb") as handle:
        response = client.post(
            f"/collections/{scratch_collection}/snapshots/upload",
            params={"priority": "snapshot"},
            files={"snapshot": (path.name, handle)},
        )
        response.raise_for_status()
