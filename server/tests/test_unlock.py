"""Break-glass unlock (decision D6, amendment 10). Test values only."""

import os
import time
from pathlib import Path

import pytest
from web_auth_support import (
    PASSWORD,
    WRONG,
    configure,
    login,
    make_app,
    make_client,
)

from ota_server.web import admin_unlock_cli
from ota_server.web.unlock import consume_unlock, create_unlock


@pytest.fixture
def udir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "ota-run"
    monkeypatch.setenv("OTA_UNLOCK_DIR", str(directory))
    configure(monkeypatch, tmp_path)
    return directory


def lock_global(auth: object) -> None:
    for i in range(20):
        auth.throttle.record_failure(f"10.0.0.{i}")  # type: ignore[attr-defined]


def test_create_unlock_modes_0600_0700(tmp_path: Path) -> None:
    path = create_unlock(tmp_path / "d")
    assert (tmp_path / "d").stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600


def test_login_consumes_file_and_clears_state(udir: Path) -> None:
    app, auth, _audit = make_app()
    lock_global(auth)
    assert auth.throttle.is_locked("127.0.0.1")
    path = create_unlock(udir)
    client = make_client(app)
    assert login(client).status_code == 303
    assert not path.exists()
    assert auth.throttle.check("127.0.0.1") == 0
    assert auth.throttle.check("10.0.0.1") == 0
    assert auth.throttle.tracked_ips() <= 1


def test_login_calls_admin_unlocked_audit(udir: Path) -> None:
    app, auth, audit = make_app()
    lock_global(auth)
    create_unlock(udir)
    login(make_client(app))
    assert audit.events().count("admin_unlocked") == 1
    row = next(r for r in audit.rows if r[0] == "admin_unlocked")
    assert row[1] == "127.0.0.1"


def test_no_file_stays_locked(udir: Path) -> None:
    app, auth, audit = make_app()
    lock_global(auth)
    assert login(make_client(app)).status_code == 429
    assert "admin_unlocked" not in audit.events()


def test_file_not_consumed_without_lock(udir: Path) -> None:
    app, _auth, audit = make_app()
    path = create_unlock(udir)
    login(make_client(app), WRONG)
    assert path.exists()
    assert "admin_unlocked" not in audit.events()


def test_wrong_mode_or_symlink_refused(udir: Path, tmp_path: Path) -> None:
    app, auth, audit = make_app()
    lock_global(auth)
    path = create_unlock(udir)
    path.chmod(0o644)
    assert consume_unlock(udir) is False
    assert path.exists()
    path.unlink()
    target = tmp_path / "target"
    target.write_text("x")
    target.chmod(0o600)
    os.symlink(target, path)
    assert consume_unlock(udir) is False
    assert login(make_client(app)).status_code == 429
    assert auth.throttle.is_locked("127.0.0.1")
    assert "admin_unlocked" not in audit.events()


def test_audit_failure_does_not_block_unlock(udir: Path) -> None:
    app, auth, _audit = make_app()

    lock_global(auth)
    create_unlock(udir)
    client = make_client(app)
    # the real writer never raises; this proves the unlock state is cleared before the audit
    from ota_server.db.settings import DbSettings
    from ota_server.web.auth_audit import AuditWriter

    def opener(_s: DbSettings) -> object:
        raise RuntimeError("db down")

    auth.audit = AuditWriter(opener, DbSettings(device_id="test"))  # type: ignore[arg-type]
    assert login(client).status_code == 303


def test_no_route_exposes_unlock(udir: Path) -> None:
    app, _auth, _audit = make_app()
    paths = [getattr(r, "path", "") for r in app.routes]
    assert paths
    assert not [p for p in paths if "unlock" in p]


def test_cli_main_writes_file(udir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert admin_unlock_cli.main() == 0
    assert (udir / "unlock").stat().st_mode & 0o777 == 0o600
    assert capsys.readouterr().out.count("\n") == 1
    assert PASSWORD


def test_fresh_file_accepted(udir: Path) -> None:
    path = create_unlock(udir)
    os.utime(path, (time.time() - 300, time.time() - 300))
    assert consume_unlock(udir) is True
    assert not path.exists()


def test_stale_file_refused_and_removed(udir: Path) -> None:
    path = create_unlock(udir)
    old = time.time() - 11 * 60
    os.utime(path, (old, old))
    assert consume_unlock(udir) is False
    assert not path.exists()
