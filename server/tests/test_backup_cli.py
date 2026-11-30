"""ota-backup CLI (backup-restore T4): fakes for the dump and Qdrant functions."""

import builtins  # noqa: F401
import logging
from pathlib import Path
from typing import Any

import pytest

from ota_server.db import backup_cli
from ota_server.db.qdrant import QdrantError

DB_MARKER = "db-pw-marker-5521"
QDRANT_MARKER = "qdrant-url-marker-3317"
KEY_MARKER = "qdrant-key-marker-8842"
ENV_NAMES = (
    "DEVICE_ID",
    "DATABASE_URL",
    "BACKUP_DIR",
    "QDRANT_URL",
    "QDRANT_API_KEY",
    "KEEP_NIGHTLY",
    "KEEP_PRE_MIGRATION",
)


class Fakes:
    def __init__(self, tmp_path: Path) -> None:
        self.dir = tmp_path
        self.calls: list[str] = []
        self.qdrant_error = False
        self.pruned: builtins.list[tuple[Path, builtins.list[str], int]] = []
        self.collections = ["ota_kitchen_mem_a", "ota_kitchen_mem_b"]

    def dump(self, url: Any, device_id: str, backup_dir: Path, kind: str, keep: int) -> Path:
        self.calls.append("dump")
        self.dump_args = (device_id, backup_dir, kind, keep)
        path = backup_dir / f"ota_{device_id}.{kind}.20260101T000000000000Z.dump"
        path.write_bytes(b"dump")
        return path

    def client(self, url: Any, key: Any) -> object:
        self.calls.append("client")
        return object()

    def list(self, client: object, prefix: str) -> builtins.list[str]:
        self.calls.append("list")
        self.prefix = prefix
        if self.qdrant_error:
            raise QdrantError
        return list(self.collections)

    def snapshot(self, client: object, name: str, dest: Path) -> Path:
        self.calls.append(f"snapshot:{name}")
        if self.qdrant_error:
            raise QdrantError
        return dest / f"{name}--s.snapshot"

    def prune(self, backup_dir: Path, names: builtins.list[str], keep: int) -> None:
        self.calls.append("prune")
        self.pruned.append((backup_dir, [*names], keep))


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ENV_NAMES:
        monkeypatch.delenv(f"OTA_{name}", raising=False)
    monkeypatch.setenv("OTA_DEVICE_ID", "kitchen")
    monkeypatch.setenv("OTA_DATABASE_URL", f"postgresql://app:{DB_MARKER}@db/x")
    monkeypatch.setenv("OTA_BACKUP_DIR", str(tmp_path))
    monkeypatch.setenv("OTA_QDRANT_URL", f"http://{QDRANT_MARKER}:6333")
    monkeypatch.setenv("OTA_QDRANT_API_KEY", KEY_MARKER)


@pytest.fixture
def fakes(tmp_path: Path) -> Fakes:
    return Fakes(tmp_path)


def run(fakes: Fakes, argv: list[str] | None = None) -> int:
    return backup_cli.main(
        argv or [],
        dump_fn=fakes.dump,
        make_client_fn=fakes.client,
        list_fn=fakes.list,
        snapshot_fn=fakes.snapshot,
        prune_fn=fakes.prune,
    )


def test_success(fakes: Fakes) -> None:
    assert run(fakes) == 0
    assert fakes.dump_args[2] == "nightly"
    assert fakes.prefix == "ota_kitchen_mem_"
    assert fakes.calls.count("snapshot:ota_kitchen_mem_a") == 1
    assert "snapshot:ota_kitchen_mem_b" in fakes.calls


def test_invalid_device_id(fakes: Fakes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", "Bad Id")
    assert run(fakes) != 0
    assert fakes.calls == []


def test_no_qdrant_url(
    fakes: Fakes, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("OTA_QDRANT_URL")
    with caplog.at_level(logging.INFO):
        assert run(fakes) == 0
    assert fakes.calls == ["dump"]
    skips = [r for r in caplog.records if "skip" in r.getMessage().lower()]
    assert len(skips) == 1


def test_zero_collections_is_success(fakes: Fakes, caplog: pytest.LogCaptureFixture) -> None:
    fakes.collections = []
    with caplog.at_level(logging.INFO):
        assert run(fakes) == 0
    assert not any(c.startswith("snapshot") for c in fakes.calls)
    assert len([r for r in caplog.records if "no qdrant collections" in r.getMessage()]) == 1


def test_qdrant_fails_keeps_dump(fakes: Fakes, tmp_path: Path) -> None:
    fakes.qdrant_error = True
    assert run(fakes) != 0
    assert list(tmp_path.glob("*.dump"))


def test_no_secrets_in_log(fakes: Fakes, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        run(fakes)
        fakes.qdrant_error = True
        run(fakes)
    text = caplog.text
    assert DB_MARKER not in text
    assert QDRANT_MARKER not in text
    assert KEY_MARKER not in text


def test_help_exits_zero(fakes: Fakes) -> None:
    with pytest.raises(SystemExit) as exc:
        run(fakes, ["--help"])
    assert exc.value.code == 0


def test_missing_database_url(fakes: Fakes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTA_DATABASE_URL")
    assert run(fakes) != 0
    assert fakes.calls == []


def test_archives_pruned_after_snapshots_with_keep_nightly(
    fakes: Fakes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OTA_KEEP_NIGHTLY", "4")
    assert run(fakes) == 0
    assert fakes.pruned == [(tmp_path, fakes.collections, 4)]
    assert fakes.calls.index("prune") > fakes.calls.index("snapshot:ota_kitchen_mem_b")


def test_failed_snapshot_does_not_prune(fakes: Fakes) -> None:
    fakes.qdrant_error = True
    assert run(fakes) != 0
    assert fakes.pruned == []
