"""ota-retention: delete old conversations, then old admin_audit rows.

Both phases run, the audit phase even when the conversation phase failed. --dry-run only
counts. Exit 0 when both are ok, skipped or busy. Exit 1 when either failed or when
OTA_DATABASE_URL is missing. Output never holds the database URL or any conversation text.
"""

import argparse
import sys
from collections.abc import Callable, Sequence

from ota_server.config import ENV_FILE
from ota_server.db.audit_retention import run_audit_retention
from ota_server.db.retention import run_retention
from ota_server.db.settings import DbSettings
from ota_server.logsetup import configure_logging, load_log_settings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ota-retention", description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="count the old conversations and audit rows, delete nothing",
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
    try:
        configure_logging(load_log_settings(ENV_FILE))
    except ValueError as exc:
        return _error(str(exc))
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
    audit = run_audit_retention(settings, dry_run=args.dry_run)
    print(f"audit retention {audit.status}: {label} {audit.deleted}")
    return 1 if "failed" in (result.status, audit.status) else 0
