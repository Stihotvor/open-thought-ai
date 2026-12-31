"""Backup and restore with the real tools: backup/backup.sh, then the commands of the guide.

With OTA_TEST_BACKUP_IMAGE (CI) the script runs in its image, as in the compose stack. The
memory part needs OTA_TEST_QDRANT_URL.
"""

import os
import re
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import URL, Engine, make_url, text

from ota_server.db.engine import connect
from ota_server.db.settings import DbSettings
from ota_server.db.setup import setup_instance

from .pg_support import AppInstance, owner_exec, seed_audit

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "backup" / "backup.sh"
IMAGE = os.environ.get("OTA_TEST_BACKUP_IMAGE", "")
QDRANT = os.environ.get("OTA_TEST_QDRANT_URL", "")
PASSWORD = "a%b@c:d/e\\n'"  # noqa: S105

Rows = dict[str, list[str]]


def url_of(settings: DbSettings) -> URL:
    assert settings.database_url
    return make_url(settings.database_url.get_secret_value())


def with_url(settings: DbSettings, url: URL) -> DbSettings:
    secret = SecretStr(url.render_as_string(hide_password=False))
    return settings.model_copy(update={"database_url": secret})


def run_backup(directory: Path, app: DbSettings, **env: str) -> subprocess.CompletedProcess[str]:
    env = {
        "OTA_DEVICE_ID": app.device_id,
        "OTA_DATABASE_URL": url_of(app).render_as_string(hide_password=False),
        **env,
    }
    if IMAGE:
        user = f"{os.getuid()}:{os.getgid()}"
        command = ["docker", "run", "--rm", "--init", "--network=host", "--read-only"]
        command += ["--cap-drop=ALL", "--tmpfs=/tmp", "--memory=64m", "--pids-limit=32"]
        command += [f"--user={user}", f"--volume={directory}:/backup"]
        command += [f"--env={name}" for name in env] + [IMAGE, "now"]
    else:
        command = [str(SCRIPT), "now"]
        env["OTA_BACKUP_DIR"] = str(directory)
    return subprocess.run(  # noqa: S603
        command, env=os.environ | env, capture_output=True, text=True, timeout=120
    )


def restore_command(device_id: str, file: Path, database: str) -> str:
    """The restore block of the guide, with the local tools in place of the container's."""
    guide = (ROOT / "docs" / "guides" / "backup.md").read_text(encoding="utf-8")
    match = re.search(r"```bash restore\n(.*?)```", guide, re.S)
    assert match, "no restore block"
    command = match.group(1).replace("docker compose exec -T postgres ", "")
    for old, new in (("<id>", device_id), ("FILE", str(file)), ("ota_restored", database)):
        assert old in command
        command = command.replace(old, new)
    return command


def all_rows(settings: DbSettings, schema: str) -> Rows:
    """Every row of every table, as text."""
    conn = connect(settings)
    try:
        tables = conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = :s"),
            {"s": f"ota_{settings.device_id}"},
        ).scalars()
        return {
            t: sorted(conn.execute(text(f'SELECT x::text FROM {schema}."{t}" x')).scalars())  # noqa: S608
            for t in list(tables)
        }
    finally:
        conn.close()


@pytest.fixture
def empty_database(admin_engine: Engine, app_instance: AppInstance) -> Iterator[str]:
    """Depends on app_instance: the database goes before the roles that own its tables."""
    name = "ota_restore_" + uuid.uuid4().hex[:12]
    with admin_engine.connect() as conn:
        conn.execute(text(f"CREATE DATABASE {name}"))
    yield name
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))


def test_backup_and_restore_into_an_empty_database(
    app_instance: AppInstance,
    admin_engine: Engine,
    admin_url: str,
    empty_database: str,
    tmp_path: Path,
) -> None:
    schema, device_id = app_instance.schema, app_instance.app.device_id
    owner_exec(
        app_instance,
        f"""
        INSERT INTO {schema}.conversation DEFAULT VALUES;
        INSERT INTO {schema}.turn (conversation_id, role, content)
            SELECT id, 'user', E'Привіт, \\\\ "żółw"\\n' || n
            FROM {schema}.conversation, generate_series(1, 50) n;
        UPDATE {schema}.settings SET retention_days = 17;
        """,
    )
    seed_audit(app_instance, 3, 1)
    # A password with characters that are special in a URL and in a shell.
    with admin_engine.connect() as conn:
        quoted = PASSWORD.replace("'", "''")
        conn.execute(
            text(f"ALTER ROLE ota_{device_id}_app PASSWORD '{quoted}'".replace(":", r"\:"))
        )
    app = with_url(app_instance.app, url_of(app_instance.app).set(password=PASSWORD))
    before = all_rows(app, schema)
    assert (len(before["turn"]), len(before["admin_audit"])) == (50, 3)

    result = run_backup(tmp_path, app)
    assert result.returncode == 0, result.stderr
    (file,) = tmp_path.glob("*.dump")
    assert file.stat().st_mode & 0o777 == 0o600

    admin = make_url(admin_url).set(database=empty_database)
    new_url = SecretStr(admin.render_as_string(hide_password=False))
    setup_instance(
        app_instance.setup_cfg.model_copy(
            update={"admin_database_url": new_url, "app_db_password": SecretStr(PASSWORD)}
        )
    )
    new_app = with_url(app, url_of(app).set(database=empty_database))
    assert all_rows(new_app, schema) == {}
    pg_env = {
        "PGHOST": str(admin.host),
        "PGPORT": str(admin.port or 5432),
        "PGPASSWORD": str(admin.password),
    }
    restored = subprocess.run(  # noqa: S603
        ["bash", "-o", "pipefail", "-c", restore_command(device_id, file, empty_database)],  # noqa: S607
        env=os.environ | pg_env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert restored.returncode == 0, restored.stderr
    assert all_rows(new_app, schema) == before
    # The server can go on: the app role has its rights and the ids do not start again.
    conn = connect(new_app)
    try:
        insert = (
            f"INSERT INTO {schema}.turn (conversation_id, role, content) "  # noqa: S608
            f"SELECT id, 'user', 'next' FROM {schema}.conversation RETURNING id"
        )
        assert conn.execute(text(insert)).scalar_one() == 51
    finally:
        conn.close()


def test_a_refused_login_leaves_no_file(app_instance: AppInstance, tmp_path: Path) -> None:
    wrong = url_of(app_instance.app).set(password="wrong-secret")
    result = run_backup(tmp_path, with_url(app_instance.app, wrong))
    assert result.returncode == 1
    assert "ERROR backup failed" in result.stderr
    assert "wrong-secret" not in result.stderr
    assert [p.name for p in tmp_path.iterdir()] == [".lock"]


@pytest.mark.skipif(not QDRANT, reason="OTA_TEST_QDRANT_URL is not set")
def test_memory_snapshot_and_restore(app_instance: AppInstance, tmp_path: Path) -> None:
    name = f"ota_{app_instance.app.device_id}_mem_embed-one"
    path = f"/collections/{name}"
    points = [{"id": n, "vector": [1.0, n], "payload": {"text": f"fact {n}"}} for n in range(5)]
    with httpx.Client(base_url=QDRANT, trust_env=False, timeout=30) as client:

        def facts() -> list[dict[str, object]]:
            body = {"limit": 100, "with_payload": True, "with_vector": True}
            answer = client.post(f"{path}/points/scroll", json=body).raise_for_status()
            found: list[dict[str, object]] = answer.json()["result"]["points"]
            return found

        try:
            vectors = {"vectors": {"size": 2, "distance": "Dot"}}
            client.put(path, json=vectors).raise_for_status()
            client.put(f"{path}/points?wait=true", json={"points": points}).raise_for_status()
            before = facts()
            assert len(before) == 5
            result = run_backup(tmp_path, app_instance.app, OTA_QDRANT_URL=QDRANT)
            assert result.returncode == 0, result.stderr
            (file,) = tmp_path.glob(f"{name}_*.snapshot")
            assert client.get(f"{path}/snapshots").json()["result"] == []
            client.delete(path).raise_for_status()
            with file.open("rb") as stream:
                client.post(
                    f"{path}/snapshots/upload?priority=snapshot", files={"snapshot": stream}
                ).raise_for_status()
            assert facts() == before
        finally:
            client.delete(path)
