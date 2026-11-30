"""ota-backup: nightly Postgres dump plus Qdrant snapshots. Exit 0 on success, non-zero otherwise.

Without OTA_QDRANT_URL the Qdrant step is skipped. If Qdrant fails, the finished Postgres dump
stays and the exit code is non-zero. Log lines never hold a URL, password or key.
"""

import argparse
import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ota_server.db.backup import NIGHTLY, BackupError, dump_schema
from ota_server.db.backup_settings import BackupSettings
from ota_server.db.names import collection_prefix
from ota_server.db.qdrant import (
    QdrantError,
    list_collections,
    make_client,
    prune_archives,
    snapshot_collection,
)

log = logging.getLogger(__name__)

MSG_QDRANT_FAILED = "the Qdrant snapshot failed; the Postgres dump is kept"


def _parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(prog="ota-backup", description=__doc__)


def _snapshot_all(
    settings: BackupSettings,
    backup_dir: Path,
    make_client_fn: Callable[..., Any],
    list_fn: Callable[..., list[str]],
    snapshot_fn: Callable[..., Path],
    prune_fn: Callable[..., None],
) -> None:
    assert settings.qdrant_url is not None  # nosec B101 - checked by the caller
    client = make_client_fn(settings.qdrant_url, settings.qdrant_api_key)
    names = list_fn(client, collection_prefix(settings.device_id))
    if not names:
        log.info("no qdrant collections with the device prefix; nothing to snapshot")
        return
    for name in names:
        snapshot_fn(client, name, backup_dir)
    prune_fn(backup_dir, names, settings.keep_nightly)
    log.info("qdrant snapshots done (%d)", len(names))


def _run(
    settings: BackupSettings,
    dump_fn: Callable[..., Path],
    qdrant_steps: tuple[Callable[..., Any], ...],
) -> int:
    if settings.database_url is None or settings.backup_dir is None:
        log.error("OTA_DATABASE_URL and OTA_BACKUP_DIR are required")
        return 1
    try:
        dump_fn(
            settings.database_url,
            settings.device_id,
            settings.backup_dir,
            NIGHTLY,
            settings.keep_nightly,
        )
    except BackupError as exc:
        log.error("backup failed: %s", exc)
        return 1
    except Exception as exc:
        log.error("backup failed (%s)", type(exc).__name__)
        return 1
    log.info("postgres dump done")
    if settings.qdrant_url is None:
        log.info("OTA_QDRANT_URL is not set; skipping the Qdrant snapshot")
        return 0
    try:
        _snapshot_all(settings, settings.backup_dir, *qdrant_steps)
    except (QdrantError, OSError):
        log.error(MSG_QDRANT_FAILED)
        return 1
    except Exception as exc:
        log.error("%s (%s)", MSG_QDRANT_FAILED, type(exc).__name__)
        return 1
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    dump_fn: Callable[..., Path] = dump_schema,
    make_client_fn: Callable[..., Any] = make_client,
    list_fn: Callable[..., list[str]] = list_collections,
    snapshot_fn: Callable[..., Path] = snapshot_collection,
    prune_fn: Callable[..., None] = prune_archives,
) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    _parser().parse_args(argv)
    try:
        settings = BackupSettings()  # type: ignore[call-arg]
    except Exception as exc:
        log.error("cannot load the backup settings (%s)", type(exc).__name__)
        return 1
    return _run(settings, dump_fn, (make_client_fn, list_fn, snapshot_fn, prune_fn))
