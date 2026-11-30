"""ota-retention: delete conversations older than the retention period.

--dry-run only counts. Exit 0 for ok, skipped and busy. Exit 1 for failed or a missing
OTA_DATABASE_URL. Output never holds the database URL or any conversation text.
"""

import argparse
import sys
from collections.abc import Callable, Sequence

from ota_server.db.retention import run_retention
from ota_server.db.settings import DbSettings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ota-retention", description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true", help="count the old conversations, delete nothing"
    )
    return parser


def _error(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def main(
    argv: Sequence[str] | None = None,
    *,
    load: Callable[[], DbSettings] = lambda: DbSettings(),  # type: ignore[call-arg]
) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = load()
    except Exception as exc:
        return _error(f"cannot load the database settings ({type(exc).__name__})")
    if settings.database_url is None:
        return _error("OTA_DATABASE_URL is not set")
    result = run_retention(settings, dry_run=args.dry_run)
    label = "would delete" if args.dry_run else "deleted"
    print(f"retention {result.status}: {label} {result.deleted}")
    return 1 if result.status == "failed" else 0
