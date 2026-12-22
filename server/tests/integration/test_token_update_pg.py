"""The page_device UPDATE through the app role on a migrated database."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ota_server.db.engine import connect
from ota_server.web.page_device import UPDATE_SQL

from .pg_support import AppInstance

DIGEST = "b" * 64


def test_token_update_sets_hash_and_stamp_only(app_instance: AppInstance) -> None:
    schema = app_instance.schema
    conn = connect(app_instance.app)
    try:
        before = conn.execute(text(f"SELECT updated_at FROM {schema}.settings")).scalar_one()
        result = conn.execute(text(UPDATE_SQL), {"h": DIGEST})
        assert result.rowcount == 1
        conn.commit()
        row = conn.execute(
            text(
                "SELECT device_token_sha256, device_token_changed_at, updated_at "
                f"FROM {schema}.settings"
            )
        ).one()
    finally:
        conn.close()
    assert row[0] == DIGEST
    assert row[1] is not None
    assert row[2] == before


def test_check_rejects_non_hex_value(app_instance: AppInstance) -> None:
    conn = connect(app_instance.app)
    try:
        with pytest.raises(IntegrityError, match="ck_settings_device_token_sha256"):
            conn.execute(text(UPDATE_SQL), {"h": "not-hex"})
    finally:
        conn.rollback()
        conn.close()
