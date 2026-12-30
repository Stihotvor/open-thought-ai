"""ota-setup-env: three private env files with generated secrets."""

import hashlib
import re
import stat
from pathlib import Path

import pytest

from ota_server.setup_env import main

NAMES = (".env", ".env.migrate", ".env.setup")


def _value(path: Path, key: str) -> str:
    match = re.search(rf"^{key}=(.*)$", path.read_text(), re.MULTILINE)
    assert match is not None, key
    return match.group(1)


def _db_password(path: Path, role: str) -> str:
    url = _value(path, "OTA_DATABASE_URL")
    match = re.search(rf"//{role}:([^@]+)@", url)
    assert match is not None
    return match.group(1)


def _run(tmp_path: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> str:
    assert main(["--out", str(tmp_path), *extra]) == 0
    return capsys.readouterr().out


def test_writes_three_files_mode_0600(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _run(tmp_path, capsys)
    for name in NAMES:
        assert (tmp_path / name).is_file()
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


def test_refuses_without_force(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("keep")
    assert main(["--out", str(tmp_path)]) == 1
    assert (tmp_path / ".env").read_text() == "keep"
    assert not (tmp_path / ".env.migrate").exists()
    assert not (tmp_path / ".env.setup").exists()


def test_force_overwrites(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _run(tmp_path, capsys)
    first = _value(tmp_path / ".env", "OTA_DEVICE_TOKEN_SHA256")
    _run(tmp_path, capsys, "--force")
    assert _value(tmp_path / ".env", "OTA_DEVICE_TOKEN_SHA256") != first


def test_prints_token_and_password_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _run(tmp_path, capsys)
    token = re.search(r"Device token: (\S+)", out)
    password = re.search(r"Admin password: (\S+)", out)
    assert token is not None and password is not None
    assert out.count(token.group(1)) == 1
    assert out.count(password.group(1)) == 1
    app = _db_password(tmp_path / ".env", "ota_kitchen_app")
    owner = _db_password(tmp_path / ".env.migrate", "ota_kitchen_owner")
    assert app not in out and owner not in out
    assert _value(tmp_path / ".env.setup", "POSTGRES_PASSWORD") not in out


def test_db_passwords_only_in_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _run(tmp_path, capsys)
    app = _db_password(tmp_path / ".env", "ota_kitchen_app")
    owner = _db_password(tmp_path / ".env.migrate", "ota_kitchen_owner")
    assert app != owner
    texts = {name: (tmp_path / name).read_text() for name in NAMES}
    assert app in texts[".env"] and app in texts[".env.setup"]
    assert app not in texts[".env.migrate"]
    assert owner in texts[".env.migrate"] and owner in texts[".env.setup"]
    assert owner not in texts[".env"]


def test_env_holds_hash_not_token(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _run(tmp_path, capsys)
    match = re.search(r"Device token: (\S+)", out)
    assert match is not None
    token = match.group(1)
    env = tmp_path / ".env"
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert _value(env, "OTA_DEVICE_TOKEN_SHA256") == digest
    # Compose reads $ in an unquoted value as a variable, so the hash must be single-quoted.
    assert re.fullmatch(r"'\$argon2id\$[^']+'", _value(env, "OTA_ADMIN_PASSWORD_HASH"))
    assert all(token not in (tmp_path / n).read_text() for n in NAMES)


def test_setup_file_sets_postgres_db_matching_admin_url(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _run(tmp_path, capsys)
    setup = tmp_path / ".env.setup"
    assert _value(setup, "POSTGRES_DB") == "ota"
    assert _value(setup, "OTA_ADMIN_DATABASE_URL").endswith("/ota")
    assert "POSTGRES_DB=ota" in (Path(__file__).parents[2] / ".env.setup.example").read_text()


def test_force_replaces_symlink_and_old_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (tmp_path / ".env").symlink_to(victim)
    old = tmp_path / ".env.migrate"
    old.write_text("old")
    old.chmod(0o644)
    assert main(["--out", str(tmp_path), "--force"]) == 0
    assert "docker compose down -v" in capsys.readouterr().err
    assert victim.read_text() == "keep"
    assert not (tmp_path / ".env").is_symlink()
    for name in NAMES:
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


def test_polish_and_ukrainian_get_their_own_voice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _run(tmp_path, capsys)
    assert "pl_PL" in _value(tmp_path / ".env", "OTA_TTS_MODEL_PL")
    assert "uk_UA" in _value(tmp_path / ".env", "OTA_TTS_MODEL_UK")


def test_the_time_zone_of_the_host(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _run(tmp_path, capsys, "--timezone", "Europe/Kyiv")
    assert _value(tmp_path / ".env", "OTA_TIMEZONE") == "Europe/Kyiv"
