"""Qdrant snapshot client tests, run against httpx.MockTransport."""

import logging
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from ota_server.db import qdrant
from ota_server.db.qdrant import QdrantError

MARKER = "marker-qdrant-key-7f3a"
PREFIX = "ota_dev1_mem_"


class FakeQdrant:
    def __init__(self, fail_download: bool = False, fail_all: bool = False) -> None:
        self.requests: list[httpx.Request] = []
        self.fail_download = fail_download
        self.fail_all = fail_all

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if self.fail_all:
            raise httpx.ConnectError(f"boom {request.url} {MARKER}")
        if request.method == "GET" and path == "/collections":
            names = [PREFIX + "a", PREFIX + "b", "other_collection"]
            body = {"result": {"collections": [{"name": n} for n in names]}}
            return httpx.Response(200, json=body)
        if request.method == "POST" and path.endswith("/snapshots"):
            return httpx.Response(200, json={"result": {"name": "snap-1.snapshot"}})
        if request.method == "GET" and "/snapshots/" in path:
            if self.fail_download:
                return httpx.Response(500, text=f"error {MARKER}")
            return httpx.Response(200, content=b"snapshot-bytes")
        if request.method == "DELETE":
            return httpx.Response(200, json={"result": True})
        if request.method == "POST" and path.endswith("/snapshots/upload"):
            return httpx.Response(200, json={"result": True})
        return httpx.Response(404)

    def calls(self) -> list[tuple[str, str]]:
        return [(r.method, r.url.path) for r in self.requests]


def make_client(fake: FakeQdrant) -> httpx.Client:
    return qdrant.make_client(
        SecretStr("http://qdrant.test:6333"),
        SecretStr(MARKER),
        transport=httpx.MockTransport(fake),
    )


def test_snapshot_calls(tmp_path: Path) -> None:
    fake = FakeQdrant()
    with make_client(fake) as client:
        names = qdrant.list_collections(client, PREFIX)
        files = [qdrant.snapshot_collection(client, n, tmp_path) for n in names]
    assert names == [PREFIX + "a", PREFIX + "b"]
    assert [f.read_bytes() for f in files] == [b"snapshot-bytes"] * 2
    calls = fake.calls()
    assert calls.count(("POST", f"/collections/{PREFIX}a/snapshots")) == 1
    assert calls.count(("POST", f"/collections/{PREFIX}b/snapshots")) == 1
    assert not any("other_collection" in p for _, p in calls)
    creates = [r for r in fake.requests if r.method == "POST"]
    assert all(r.url.params["wait"] == "true" for r in creates)
    assert len([c for c in calls if c[0] == "DELETE"]) == 2


def test_server_copy_deleted_on_download_failure(tmp_path: Path) -> None:
    fake = FakeQdrant(fail_download=True)
    with make_client(fake) as client, pytest.raises(QdrantError) as exc:
        qdrant.snapshot_collection(client, PREFIX + "a", tmp_path)
    assert (
        "DELETE",
        f"/collections/{PREFIX}a/snapshots/snap-1.snapshot",
    ) in fake.calls()
    assert str(exc.value) == qdrant.ERROR_MESSAGE
    assert exc.value.__cause__ is None
    assert exc.value.__suppress_context__


def test_restore_upload(tmp_path: Path) -> None:
    snap = tmp_path / "x.snapshot"
    snap.write_bytes(b"data-bytes")
    fake = FakeQdrant()
    with make_client(fake) as client:
        qdrant.restore_snapshot(client, snap, "ota_scratch_abc")
    assert len(fake.requests) == 1
    req = fake.requests[0]
    assert req.method == "POST"
    assert req.url.path == "/collections/ota_scratch_abc/snapshots/upload"
    assert req.url.params["priority"] == "snapshot"
    assert b'name="snapshot"' in req.content
    assert b"data-bytes" in req.content


def test_key_only_in_header(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    snap = tmp_path / "x.snapshot"
    snap.write_bytes(b"d")
    fake = FakeQdrant()
    with make_client(fake) as client:
        qdrant.list_collections(client, PREFIX)
        qdrant.snapshot_collection(client, PREFIX + "a", tmp_path)
        qdrant.restore_snapshot(client, snap, "ota_scratch_abc")
        assert MARKER not in repr(client)
    for r in fake.requests:
        assert r.headers["api-key"] == MARKER
        assert MARKER not in str(r.url)
        assert MARKER.encode() not in r.content
    failing = FakeQdrant(fail_all=True)
    with make_client(failing) as client:
        for call in (
            lambda: qdrant.list_collections(client, PREFIX),
            lambda: qdrant.snapshot_collection(client, PREFIX + "a", tmp_path),
            lambda: qdrant.restore_snapshot(client, snap, "ota_scratch_abc"),
        ):
            with pytest.raises(QdrantError) as exc:
                call()
            assert MARKER not in str(exc.value)
            assert MARKER not in repr(exc.value)
    fail_dl = FakeQdrant(fail_download=True)
    with make_client(fail_dl) as client, pytest.raises(QdrantError) as exc:
        qdrant.snapshot_collection(client, PREFIX + "a", tmp_path)
    assert MARKER not in str(exc.value) + repr(exc.value)
    assert MARKER not in caplog.text


def test_unexpected_response_shape_is_fixed_error() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": 1})

    client = qdrant.make_client(
        SecretStr("http://q.test"), None, transport=httpx.MockTransport(handler)
    )
    with client, pytest.raises(QdrantError):
        qdrant.list_collections(client, PREFIX)
    assert "api-key" not in {k.lower() for k in client.headers}


def test_archive_mode_is_600_regardless_of_umask(tmp_path: Path) -> None:
    import os
    import stat

    old = os.umask(0)
    try:
        with make_client(FakeQdrant()) as client:
            path = qdrant.snapshot_collection(client, PREFIX + "a", tmp_path)
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


class _BrokenStream(httpx.SyncByteStream):
    def __init__(self, error: BaseException) -> None:
        self.error = error

    def __iter__(self) -> Iterator[bytes]:
        yield b"first-chunk"
        raise self.error


@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt()])
def test_failed_download_removes_partial_file(tmp_path: Path, error: BaseException) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and "/snapshots/" in request.url.path:
            return httpx.Response(200, stream=_BrokenStream(error))
        return FakeQdrant()(request)

    client = qdrant.make_client(
        SecretStr("http://qdrant.test:6333"), None, transport=httpx.MockTransport(handler)
    )
    with client, pytest.raises(type(error)):
        qdrant.snapshot_collection(client, PREFIX + "a", tmp_path)
    assert list(tmp_path.iterdir()) == []


def _archives(directory: Path, collection: str, stamps: list[int]) -> list[Path]:
    import os

    paths = []
    for index, stamp in enumerate(stamps):
        path = directory / f"{collection}--{collection}-{index}-snap.snapshot"
        path.write_bytes(b"x")
        os.utime(path, (stamp, stamp))
        paths.append(path)
    return paths


def test_prune_archives_keeps_newest_per_collection_and_other_files(tmp_path: Path) -> None:
    a = _archives(tmp_path, PREFIX + "a", [100, 200, 300])
    b = _archives(tmp_path, PREFIX + "b", [100, 200, 300])
    foreign = _archives(tmp_path, "other_collection", [1, 2, 3])
    others = [
        tmp_path / "ota_dev1.nightly.20200101T000000000000Z.dump",
        tmp_path / ".backup.lock",
        tmp_path / f"{PREFIX}a--notes.txt",
        tmp_path / ".tmp-ab12.part",
    ]
    for other in others:
        other.write_bytes(b"x")
    sub = tmp_path / f"{PREFIX}a--dir.snapshot"
    sub.mkdir()
    qdrant.prune_archives(tmp_path, [PREFIX + "a", PREFIX + "b"], 2)
    assert [p.exists() for p in a] == [False, True, True]
    assert [p.exists() for p in b] == [False, True, True]
    assert all(p.exists() for p in foreign + others)
    assert sub.exists()


def test_prune_archives_rejects_bad_keep_and_missing_dir(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        qdrant.prune_archives(tmp_path, [PREFIX + "a"], 0)
    qdrant.prune_archives(tmp_path / "missing", [PREFIX + "a"], 1)
