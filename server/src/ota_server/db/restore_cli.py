"""ota-restore-check: restore a backup into a scratch database and compare it. Exit 0 on success.

Settings come from the environment only. Log lines hold fixed messages and exception class
names, never a URL or a password.
"""

import argparse
import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from ota_server.db.backup_settings import BackupSettings
from ota_server.db.restore_check import RestoreError, run_qdrant_check, run_restore_check

log = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ota-restore-check", description=__doc__)
    parser.add_argument("dump", type=Path, help="pg_dump custom-format file to restore")
    parser.add_argument("--qdrant-archive", type=Path, help="collection archive to restore")
    parser.add_argument("--expected-points", type=int, help="point count of the source collection")
    return parser


def _load_settings() -> BackupSettings:
    return BackupSettings()  # type: ignore[call-arg]


def main(
    argv: Sequence[str] | None = None,
    *,
    load: Callable[[], BackupSettings] = _load_settings,
    restore_fn: Callable[[BackupSettings, Path], dict[str, int]] = run_restore_check,
    qdrant_fn: Callable[[BackupSettings, Path, int], int] = run_qdrant_check,
) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = _parser()
    args = parser.parse_args(argv)
    if args.qdrant_archive and args.expected_points is None:
        parser.error("--qdrant-archive needs --expected-points")
    try:
        settings = load()
    except Exception as exc:
        log.error("cannot load the backup settings (%s)", type(exc).__name__)
        return 1
    try:
        counts = restore_fn(settings, args.dump)
        if args.qdrant_archive:
            qdrant_fn(settings, args.qdrant_archive, args.expected_points)
    except RestoreError as exc:
        log.error("restore check failed: %s", exc)
        return 1
    except Exception as exc:
        log.error("restore check failed (%s)", type(exc).__name__)
        return 1
    log.info("restore check passed (%d tables compared)", len(counts))
    return 0
