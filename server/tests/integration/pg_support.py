"""Shared type of the app-role instance fixture (conftest.py) and audit test helpers."""

from dataclasses import dataclass

from sqlalchemy import Connection, text
from sqlalchemy.exc import ProgrammingError

from ota_server.db.engine import connect
from ota_server.db.settings import DbSettings
from ota_server.db.setup_settings import SetupSettings


@dataclass
class AppInstance:
    app: DbSettings  # the app role: DML only
    schema: str  # quoted schema name
    owner: DbSettings  # the owner role: DDL and seeding
    setup_cfg: SetupSettings  # to run setup_instance again


PURGE = "SELECT {schema}.purge_admin_audit(500, false)"


def seed_audit(app_instance: AppInstance, n: int, age_days: int) -> None:
    """Insert n audit rows of the given age as the owner role."""
    conn = connect(app_instance.owner)
    try:
        conn.execute(
            text(
                f"INSERT INTO {app_instance.schema}.admin_audit (ts, event) "
                "SELECT now() - make_interval(days => :d), 'login_ok' FROM generate_series(1, :n)"
            ),
            {"d": age_days, "n": n},
        )
        conn.commit()
    finally:
        conn.close()


def purge_once(app_instance: AppInstance) -> int:
    conn = connect(app_instance.app)
    try:
        value = conn.execute(text(PURGE.format(schema=app_instance.schema))).scalar_one()
        conn.commit()
        return int(value)
    finally:
        conn.close()


def owner_exec(app_instance: AppInstance, sql: str) -> None:
    conn = connect(app_instance.owner)
    try:
        conn.execute(text(sql))
        conn.commit()
    finally:
        conn.close()


def refused(conn: Connection, sql: str) -> bool:
    try:
        conn.execute(text(sql))
    except ProgrammingError as exc:
        conn.rollback()
        assert getattr(exc.orig, "sqlstate", None) == "42501", exc
        return True
    conn.rollback()
    return False
