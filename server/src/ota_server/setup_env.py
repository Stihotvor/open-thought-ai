"""ota-setup-env: write .env, .env.migrate and .env.setup with generated secrets.

The device token and the admin password go to stdout once. Database passwords go only into the
files. Nothing is logged.
"""

import argparse
import hashlib
import os
import secrets
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ota_server import setup_defaults as d
from ota_server.db.names import app_role_name, schema_name
from ota_server.web.auth_password import hash_password

FILE_NAMES = (".env", ".env.migrate", ".env.setup")


@dataclass(frozen=True)
class Secrets:
    device_token: str
    admin_password: str
    owner_password: str
    app_password: str
    postgres_password: str


def new_secrets() -> Secrets:
    return Secrets(*(secrets.token_urlsafe(32) for _ in range(5)))


def _url(role: str, password: str) -> str:
    return f"postgresql+psycopg://{role}:{password}@{d.DB_HOST}:5432/{d.DB_NAME}"


def _lines(pairs: list[tuple[str, str]]) -> str:
    return "".join(f"{k}={v}\n" for k, v in pairs)


def render_env(s: Secrets, timezone: str = "UTC") -> str:
    token_hash = hashlib.sha256(s.device_token.encode()).hexdigest()
    speaches = f"http://{d.SPEACHES_IP}:8000/v1"
    return _lines(
        [
            ("OTA_DEVICE_ID", d.DEVICE_ID),
            ("OTA_DEVICE_TOKEN_SHA256", token_hash),
            # Single quotes: compose reads $ in an unquoted value as a variable.
            ("OTA_ADMIN_PASSWORD_HASH", f"'{hash_password(s.admin_password)}'"),
            ("OTA_DATABASE_URL", _url(app_role_name(d.DEVICE_ID), s.app_password)),
            ("OTA_WEB_ENABLED", "true"),
            ("OTA_WEB_ALLOWED_CLIENTS", d.GATEWAY_IP),
            ("OTA_PIPELINE", "voice"),
            ("COMPOSE_PROFILES", "local"),
            ("OTA_CHAT_MODEL", d.CHAT_MODEL),
            ("OTA_CHAT_BASE_URL", f"http://{d.LLM_IP}:8080/v1"),
            ("OTA_CHAT_KEY", d.LOCAL_KEY),
            ("OTA_STT_MODEL", d.STT_MODEL),
            ("OTA_STT_BASE_URL", speaches),
            ("OTA_STT_KEY", d.LOCAL_KEY),
            ("OTA_TTS_MODEL", d.TTS_MODEL),
            ("OTA_TTS_MODEL_PL", d.TTS_MODEL_PL),
            ("OTA_TTS_MODEL_UK", d.TTS_MODEL_UK),
            ("OTA_TTS_BASE_URL", speaches),
            ("OTA_TTS_KEY", d.LOCAL_KEY),
            ("OTA_ALLOW_INSECURE_MODEL_ENDPOINT", "1"),
            ("OTA_TURN_DEADLINE_S", str(d.TURN_DEADLINE_S)),
            ("OTA_TIMEZONE", timezone),
        ]
    )


def render_migrate(s: Secrets) -> str:
    owner = schema_name(d.DEVICE_ID) + "_owner"
    return _lines([("OTA_DATABASE_URL", _url(owner, s.owner_password))])


def render_setup(s: Secrets) -> str:
    return _lines(
        [
            ("POSTGRES_PASSWORD", s.postgres_password),
            ("POSTGRES_DB", d.DB_NAME),
            ("OTA_DEVICE_ID", d.DEVICE_ID),
            ("OTA_ADMIN_DATABASE_URL", _url("postgres", s.postgres_password)),
            ("OTA_OWNER_DB_PASSWORD", s.owner_password),
            ("OTA_APP_DB_PASSWORD", s.app_password),
        ]
    )


def write_private(path: Path, text: str, force: bool = False) -> None:
    """Create the file with mode 0600. With force, unlink first: no symlink, no old mode."""
    if force:
        path.unlink(missing_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ota-setup-env", description=__doc__)
    parser.add_argument("--out", default=".", help="output directory")
    parser.add_argument("--timezone", default="UTC", help="IANA name, for example Europe/Warsaw")
    parser.add_argument("--force", action="store_true", help="overwrite existing files")
    args = parser.parse_args(argv)
    out = Path(args.out)
    if not args.force and any((out / name).exists() for name in FILE_NAMES):
        print("A target file exists. Use --force to replace it.", file=sys.stderr)
        return 1
    if args.force:
        print(
            "Database passwords changed. If the Postgres volume exists, "
            "run docker compose down -v first.",
            file=sys.stderr,
        )
    s = new_secrets()
    texts = (render_env(s, args.timezone), render_migrate(s), render_setup(s))
    for name, text in zip(FILE_NAMES, texts, strict=True):
        write_private(out / name, text, args.force)
    print(f"Device token: {s.device_token}")
    print(f"Admin password: {s.admin_password}")
    print("Shown once. Store them now.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
