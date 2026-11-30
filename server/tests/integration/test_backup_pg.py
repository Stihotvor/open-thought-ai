"""Backup as the app role on a real Postgres 16: content, grants, timeouts, secrets.

Needs pg_dump and pg_restore on PATH. Every object lives in a unique ota_<id> schema.
"""

import logging
import subprocess  # nosec B404 - fixed argv, test helper
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path

import pytest
from pg_support import SECRET_MARKER, SEED_COUNTS, Instance, pg_connect, run_pg_restore
from pydantic import SecretStr
from sqlalchemy import Engine, text

from ota_server.db.backup import NIGHTLY, BackupError, dump_schema
from ota_server.db.backup_settings import BackupSettings
from ota_server.db.restore_check import compare, snapshot_state

pytestmark = pytest.mark.usefixtures("pg_tools")


def listing(dump: Path) -> list[str]:
    done = subprocess.run(  # nosec B603 B607 - fixed argv
        ["pg_restore", "-l", str(dump)], capture_output=True, check=True
    )
    return done.stdout.decode().splitlines()


def sql_of(dump: Path) -> str:
    done = subprocess.run(  # nosec B603 B607 - fixed argv
        ["pg_restore", "-f", "-", str(dump)], capture_output=True, check=True
    )
    return done.stdout.decode()


def dump_files(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(".dump"))


def leftovers(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.startswith(".tmp-"))


def test_app_role_dump_holds_everything(instance: Instance, tmp_path: Path) -> None:
    dump = dump_schema(SecretStr(instance.app_url), instance.device_id, tmp_path, NIGHTLY, 7)
    lines = listing(dump)
    schema = f"ota_{instance.device_id}"
    for table in (*SEED_COUNTS, "alembic_version"):
        assert any(f"TABLE {schema} {table} " in line for line in lines), table
    assert any("SEQUENCE SET" in line and "turn_id_seq" in line for line in lines)
    for name in ("pk_turn", "fk_turn_conversation_id_conversation"):
        assert any("CONSTRAINT" in line and name in line for line in lines), name
    assert "ck_turn_role" in sql_of(dump)  # CHECK constraints are inline, not TOC entries
    assert any("INDEX" in line and "ix_turn_conversation_id_id" in line for line in lines)
    assert dump.stat().st_mode & 0o777 == 0o600
    assert leftovers(tmp_path) == []


def test_restore_round_trip(
    instance: Instance, scratch_db: Callable[[], str], tmp_path: Path
) -> None:
    dump = dump_schema(SecretStr(instance.app_url), instance.device_id, tmp_path, NIGHTLY, 7)
    target = scratch_db()
    done = run_pg_restore(target, dump)
    assert done.returncode == 0, done.stderr.decode()[:200]
    schema = f"ota_{instance.device_id}"
    with pg_connect(instance.app_url) as source, pg_connect(target) as restored:
        before = snapshot_state(source, schema)
        # The app role has the schema on its search_path, the scratch admin does not.
        restored.execute(f'SET search_path TO "{schema}"')
        after = snapshot_state(restored, schema)
        source_max = source.execute(f'SELECT max(id) FROM "{schema}".turn').fetchone()[0]  # type: ignore[index]
        assert before["counts"] == {**SEED_COUNTS, "alembic_version": 1}
        assert before["identity"] == "a"
        compare(before, after)
        conv = restored.execute(
            f'INSERT INTO "{schema}".conversation DEFAULT VALUES RETURNING id'
        ).fetchone()[0]  # type: ignore[index]
        new_id = restored.execute(
            f'INSERT INTO "{schema}".turn (conversation_id, role, content)'
            " VALUES (%s, 'user', 'x') RETURNING id",
            (conv,),
        ).fetchone()[0]  # type: ignore[index]
        assert new_id > source_max


@pytest.mark.parametrize(
    ("grant", "kind"),
    [("SELECT ON {s}.tool", "table"), ("SELECT ON SEQUENCE {s}.turn_id_seq", "sequence")],
)
def test_missing_grant_fails_loudly(
    instance: Instance, admin_engine: Engine, tmp_path: Path, grant: str, kind: str
) -> None:
    schema = f"ota_{instance.device_id}"
    app = f"ota_{instance.device_id}_app"
    with admin_engine.connect() as conn:
        conn.execute(text(f"REVOKE {grant.format(s=schema)} FROM {app}"))
    with pytest.raises(BackupError, match="pg_dump failed"):
        dump_schema(SecretStr(instance.app_url), instance.device_id, tmp_path, NIGHTLY, 7)
    assert dump_files(tmp_path) == [], kind
    assert leftovers(tmp_path) == []


def test_role_timeouts_of_1ms_do_not_break_the_dump(
    instance: Instance, admin_engine: Engine, tmp_path: Path
) -> None:
    app = f"ota_{instance.device_id}_app"
    with admin_engine.connect() as conn:
        conn.execute(text(f"ALTER ROLE {app} SET statement_timeout = '1ms'"))
        conn.execute(text(f"ALTER ROLE {app} SET idle_in_transaction_session_timeout = '1ms'"))
    dump = dump_schema(SecretStr(instance.app_url), instance.device_id, tmp_path, NIGHTLY, 7)
    assert dump.is_file()


def test_dump_longer_than_1s_passes_with_1ms_timeouts(
    instance: Instance, admin_engine: Engine, tmp_path: Path
) -> None:
    schema, app = f"ota_{instance.device_id}", f"ota_{instance.device_id}_app"
    with admin_engine.connect() as conn:
        conn.execute(text(f"ALTER ROLE {app} SET statement_timeout = '1ms'"))
        conn.execute(text(f"ALTER ROLE {app} SET idle_in_transaction_session_timeout = '1ms'"))
    held, release = threading.Event(), threading.Event()

    def hold_lock() -> None:
        # pg_dump waits for this lock, so the dump takes longer than 1 s for sure.
        with pg_connect(instance.admin_url) as blocker:
            blocker.execute(f'LOCK TABLE "{schema}".tool IN ACCESS EXCLUSIVE MODE')
            held.set()
            release.wait(10)

    thread = threading.Thread(target=hold_lock)
    thread.start()
    assert held.wait(10)
    threading.Timer(2.5, release.set).start()
    started = time.monotonic()
    try:
        dump = dump_schema(SecretStr(instance.app_url), instance.device_id, tmp_path, NIGHTLY, 7)
    finally:
        release.set()
        thread.join()
    assert time.monotonic() - started > 1.0
    assert dump.is_file()


def test_marker_secret_is_absent_everywhere(
    instance: Instance,
    admin_engine: Engine,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    schema, app = f"ota_{instance.device_id}", f"ota_{instance.device_id}_app"
    with admin_engine.connect() as conn:
        conn.execute(text(f"REVOKE SELECT ON {schema}.tool FROM {app}"))
    assert SECRET_MARKER in instance.app_url
    url = SecretStr(instance.app_url)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(BackupError) as info:
        dump_schema(url, instance.device_id, tmp_path, NIGHTLY, 7)
    settings = BackupSettings(device_id=instance.device_id, database_url=url, scratch_admin_url=url)
    chain = "".join(traceback.format_exception(info.value))
    for text_ in (caplog.text, str(info.value), repr(info.value), chain, repr(settings), str(url)):
        assert SECRET_MARKER not in text_
    assert info.value.__cause__ is None
