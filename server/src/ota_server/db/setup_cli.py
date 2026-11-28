"""ota-db-setup: create the roles, schema and grants of one instance. Exit 0 on success.

Settings come from the environment only. Log lines never hold the admin URL or a password
(only fixed messages and the exception class name).
"""

import argparse
import logging
from collections.abc import Callable, Sequence

from ota_server.db.setup import SetupError, setup_instance
from ota_server.db.setup_settings import SetupSettings

log = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ota-db-setup", description=__doc__)
    parser.add_argument(
        "--rotate-passwords", action="store_true", help="set the passwords of existing roles"
    )
    return parser


def _load_settings() -> SetupSettings:
    return SetupSettings()  # type: ignore[call-arg]


def main(
    argv: Sequence[str] | None = None,
    *,
    setup_fn: Callable[..., list[str]] = setup_instance,
    load: Callable[[], SetupSettings] = _load_settings,
) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    args = _parser().parse_args(argv)
    try:
        settings = load()
    except Exception as exc:
        log.error("cannot load the setup settings (%s)", type(exc).__name__)
        return 1
    try:
        steps = setup_fn(settings, rotate_passwords=args.rotate_passwords)
    except SetupError as exc:
        log.error("setup failed: %s", exc)
        return 1
    except Exception as exc:
        log.error("setup failed (%s)", type(exc).__name__)
        return 1
    log.info("setup done (%d steps ran)", len(steps))
    return 0
