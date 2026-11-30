"""Helpers for the backup and restore integration tests (not fixtures)."""

import os
import subprocess  # nosec B404 - fixed argv, test helper
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from ota_server.db.names import schema_name
from ota_server.db.restore_check import filter_restore_script
from ota_server.db.setup_settings import SetupSettings

MARKER_DATABASE = "ota_scratch_allowed"
SECRET_MARKER = "MARKER-pw-7f3a"


@contextmanager
def pg_connect(url: str, autocommit: bool = False) -> Iterator[psycopg.Connection[Any]]:
    """A psycopg connection for a SQLAlchemy-style URL."""
    conninfo = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(conninfo, autocommit=autocommit, connect_timeout=5) as connection:
        yield connection


def with_database(url: str, database: str) -> str:
    return make_url(url).set(database=database).render_as_string(hide_password=False)


def libpq_env(url: str) -> dict[str, str]:
    """PG* env vars for a child process (never argv). Only PATH is inherited."""
    parsed = make_url(url)
    values = {
        "PGHOST": parsed.host,
        "PGPORT": None if parsed.port is None else str(parsed.port),
        "PGUSER": parsed.username,
        "PGDATABASE": parsed.database,
        "PGPASSWORD": parsed.password,
    }
    env = {k: v for k, v in values.items() if v}
    return {"PATH": os.environ.get("PATH", ""), **env}


def run_pg_restore(url: str, dump: Path) -> "subprocess.CompletedProcess[bytes]":
    """Restore as the product does: pg_restore to a script, drop the 17-only line, run psql."""
    database = str(make_url(url).database)
    env = libpq_env(url)
    script = subprocess.run(  # nosec B603 B607 - fixed argv
        ["pg_restore", "--no-owner", "--no-acl", "-f", "-", str(dump)],
        env=env,
        capture_output=True,
        check=False,
    )
    if script.returncode != 0:
        return script
    kept = filter_restore_script(script.stdout)
    argv = ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-d", database]
    return subprocess.run(  # nosec B603 B607 - fixed argv
        argv, env=env, input=kept, capture_output=True, check=False
    )


def run_recovery_restore(
    admin_url: str, dump: Path, device_id: str
) -> "subprocess.CompletedProcess[bytes]":
    """Guide pipeline after ota-db-setup: as admin, SET ROLE owner, no CREATE SCHEMA."""
    schema = schema_name(device_id)
    env = libpq_env(admin_url)
    script = subprocess.run(  # nosec B603 B607 - fixed argv
        ["pg_restore", "--no-owner", "--no-acl", "-f", "-", str(dump)],
        env=env,
        capture_output=True,
        check=False,
    )
    if script.returncode != 0:
        return script
    drop = f"CREATE SCHEMA {schema};".encode()
    lines = filter_restore_script(script.stdout).splitlines(keepends=True)
    kept = b"".join(x for x in lines if x.rstrip(b"\r\n") != drop)
    body = f"SET ROLE {schema}_owner;\n".encode() + kept
    argv = ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction"]
    return subprocess.run(  # nosec B603 B607 - fixed argv
        argv, env=env, input=body, capture_output=True, check=False
    )


@dataclass(frozen=True)
class Instance:
    """A device instance built by ota-db-setup and migrate, with seed data."""

    device_id: str
    admin_url: str
    owner_url: str
    app_url: str
    owner_password: str
    app_password: str

    def setup_settings(self, admin_database_url: str | None = None) -> SetupSettings:
        return SetupSettings(
            device_id=self.device_id,
            admin_database_url=SecretStr(admin_database_url or self.admin_url),
            owner_db_password=SecretStr(self.owner_password),
            app_db_password=SecretStr(self.app_password),
        )


SEED_COUNTS = {"conversation": 2, "turn": 4, "settings": 1, "mcp_server": 2, "tool": 1}


def seed(app_url: str) -> None:
    engine = create_engine(app_url, poolclass=NullPool)
    with engine.begin() as conn:
        for _ in range(2):
            conv = conn.execute(
                text("INSERT INTO conversation DEFAULT VALUES RETURNING id")
            ).scalar()
            for role in ("user", "assistant"):
                conn.execute(
                    text("INSERT INTO turn (conversation_id, role, content) VALUES (:c, :r, 'hi')"),
                    {"c": conv, "r": role},
                )
        server = conn.execute(
            text(
                "INSERT INTO mcp_server (name, transport, url)"
                " VALUES ('n8n', 'sse', 'http://example.invalid/sse') RETURNING id"
            )
        ).scalar()
        conn.execute(
            text("INSERT INTO tool (mcp_server_id, name, schema_hash) VALUES (:s, 't', 'h')"),
            {"s": server},
        )
    engine.dispose()
