"""0006: new audit events and settings.device_token_sha256 against a real Postgres 16."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from ota_server.db.engine import connect
from ota_server.db.migrate import migrate
from ota_server.db.names import quoted_schema_name
from ota_server.db.setup import setup_instance

from .pg_support import AppInstance, owner_exec, refused

NEW_EVENTS = ("settings_changed", "token_regenerated", "tool_deleted", "admin_unlocked")
GOOD_HASH = "a" * 63 + "0"


def _insert(app_instance: AppInstance, event: str) -> None:
    owner_exec(
        app_instance, f"INSERT INTO {app_instance.schema}.admin_audit (event) VALUES ('{event}')"
    )


def downgrade(app_instance: AppInstance) -> None:
    migrate(app_instance.owner, downgrade=True, allow_downgrade=True, downgrade_target="0005")


def test_new_events_accepted(app_instance: AppInstance) -> None:
    for event in NEW_EVENTS:
        _insert(app_instance, event)
    conn = connect(app_instance.owner)
    try:
        count = conn.execute(
            text(f"SELECT count(*) FROM {app_instance.schema}.admin_audit WHERE event = ANY(:e)"),
            {"e": list(NEW_EVENTS)},
        ).scalar_one()
    finally:
        conn.close()
    assert count == len(NEW_EVENTS)


def test_unknown_event_refused(app_instance: AppInstance) -> None:
    with pytest.raises(IntegrityError, match="ck_admin_audit_event"):
        _insert(app_instance, "bogus")


def test_hash_check(app_instance: AppInstance) -> None:
    sql = f"UPDATE {app_instance.schema}.settings SET device_token_sha256 = '{{}}'"
    with pytest.raises(IntegrityError, match="ck_settings_device_token_sha256"):
        owner_exec(app_instance, sql.format("abc"))
    with pytest.raises(IntegrityError, match="ck_settings_device_token_sha256"):
        owner_exec(app_instance, sql.format("A" * 64))
    owner_exec(app_instance, sql.format(GOOD_HASH))


def test_app_role_cannot_update_audit(app_instance: AppInstance) -> None:
    conn = connect(app_instance.app)
    try:
        conn.execute(
            text(f"INSERT INTO {app_instance.schema}.admin_audit (event) VALUES ('tool_deleted')")
        )
        conn.commit()
        assert (
            conn.execute(
                text(f"SELECT count(*) FROM {app_instance.schema}.admin_audit")
            ).scalar_one()
            == 1
        )
        assert refused(conn, f"UPDATE {app_instance.schema}.admin_audit SET event = 'logout'")
    finally:
        conn.close()


def test_app_role_cannot_delete_audit(app_instance: AppInstance) -> None:
    conn = connect(app_instance.app)
    try:
        assert refused(conn, f"DELETE FROM {app_instance.schema}.admin_audit")
    finally:
        conn.close()


def test_app_role_can_update_token_hash(app_instance: AppInstance) -> None:
    conn = connect(app_instance.app)
    try:
        conn.execute(
            text(
                f"UPDATE {app_instance.schema}.settings "
                "SET device_token_sha256 = :h, device_token_changed_at = now()"
            ),
            {"h": GOOD_HASH},
        )
        conn.commit()
        row = conn.execute(
            text(f"SELECT device_token_sha256 FROM {app_instance.schema}.settings")
        ).scalar_one()
    finally:
        conn.close()
    assert row == GOOD_HASH


def test_grants_survive_second_db_setup(app_instance: AppInstance) -> None:
    setup_instance(app_instance.setup_cfg)
    conn = connect(app_instance.app)
    try:
        conn.execute(
            text(
                f"INSERT INTO {app_instance.schema}.admin_audit (event) VALUES ('settings_changed')"
            )
        )
        conn.commit()
        assert refused(conn, f"UPDATE {app_instance.schema}.admin_audit SET event = 'logout'")
        assert refused(conn, f"DELETE FROM {app_instance.schema}.admin_audit")
    finally:
        conn.close()


def test_downgrade_refuses_with_new_events(app_instance: AppInstance, admin_engine: Engine) -> None:
    migrate(app_instance.owner, downgrade=True, allow_downgrade=True)  # 0007 -> 0006
    _insert(app_instance, "admin_unlocked")
    with pytest.raises(DBAPIError, match="downgrade refused"):
        downgrade(app_instance)
    owner_exec(app_instance, f"DELETE FROM {app_instance.schema}.admin_audit")
    downgrade(app_instance)
    schema = quoted_schema_name(app_instance.owner.device_id).as_string().strip('"')
    with admin_engine.connect() as conn:
        cols = conn.execute(
            text(
                "SELECT count(*) FROM information_schema.columns WHERE table_schema = :s "
                "AND table_name = 'settings' AND column_name LIKE 'device_token%'"
            ),
            {"s": schema},
        ).scalar_one()
    assert cols == 0
