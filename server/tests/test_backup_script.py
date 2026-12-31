"""backup/backup.sh with stand-ins for pg_dump, pg_restore, curl and sleep.

The real tools run in integration/test_backup_pg.py.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "backup" / "backup.sh"
PASSWORD = r"p%w\n:x"  # noqa: S105  # in the URL: p%25w\n%3Ax
KEY = 'qd"rant\\key'
COLLECTION = "ota_t_mem_embed-one"
OTHERS = ["ota_t2_mem_embed-one", "ota_t_mem_a_mem_b", "notes"]

PG_DUMP = """#!/bin/bash
echo "pg_dump $*" >> "$TOOLS/args"
printf %s "$PGPASSWORD" > "$TOOLS/password"
echo half > "${@: -1}"
[[ ! -e $TOOLS/pg_dump_fails ]] || { echo "connection refused" >&2; exit 1; }
"""
PG_RESTORE = """#!/bin/bash
[[ ! -e $TOOLS/pg_restore_fails ]]
"""
CURL = """#!/bin/bash
echo "curl $*" >> "$TOOLS/args"
while (($#)); do
    case "$1" in
        -X) method="$2"; shift ;;
        -o) out="$2"; shift ;;
        -H) cat "${2#@}" > "$TOOLS/header"; shift ;;
        http*) url="$1" ;;
    esac
    shift
done
[[ ! -e $TOOLS/qdrant_down ]] || exit 7
case "$method $url" in
    "GET "*/collections) cat "$TOOLS/collections" ;;
    "POST "*) cat "$TOOLS/created" ;;
    "GET "*) printf snapshot > "$out" ;;
esac
"""
# Notes the pause. The file `after` can change the scene. The second call ends the loop.
SLEEP = """#!/bin/bash
echo "$1" >> "$TOOLS/sleeps"
[[ ! -e $TOOLS/after ]] || . "$TOOLS/after"
(($(wc -l < "$TOOLS/sleeps") < 2)) || kill "$PPID"
"""

pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("bash", "jq", "flock")),
    reason="bash, jq or flock is missing",
)


class Backup:
    def __init__(self, tmp: Path) -> None:
        self.dir, self.tools = tmp / "backups", tmp / "tools"
        self.dir.mkdir()
        self.tools.mkdir()
        for name, text in (
            ("pg_dump", PG_DUMP),
            ("pg_restore", PG_RESTORE),
            ("curl", CURL),
            ("sleep", SLEEP),
        ):
            (self.tools / name).write_text(text)
            (self.tools / name).chmod(0o755)
        names = [{"name": n} for n in [COLLECTION, *OTHERS]]
        (self.tools / "collections").write_text(json.dumps({"result": {"collections": names}}))
        self.created(hashlib.sha256(b"snapshot").hexdigest())
        self.env = {
            "PATH": f"{self.tools}:{os.environ['PATH']}",
            "TOOLS": str(self.tools),
            "OTA_BACKUP_DIR": str(self.dir),
            "OTA_DEVICE_ID": "t",
            "OTA_DATABASE_URL": r"postgresql+psycopg://ota_t_app:p%25w\n%3Ax@db:5432/ota",
        }

    def created(self, checksum: str | None, size: int = 8) -> None:
        result = {"name": "s-1.snapshot", "size": size, "checksum": checksum}
        (self.tools / "created").write_text(json.dumps({"result": result}))

    def flag(self, name: str, text: str = "") -> None:
        (self.tools / name).write_text(text)

    def memory(self) -> None:
        self.env |= {"OTA_QDRANT_URL": "http://qdrant:6333/", "OTA_QDRANT_KEY": KEY}

    def run(self, mode: str = "now") -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            [str(SCRIPT), mode], env=self.env, capture_output=True, text=True, timeout=30
        )

    def names(self) -> list[str]:
        """The files without their time, hidden ones too."""
        found = (p.name for p in self.dir.iterdir() if p.name != ".lock")
        return sorted(name.rsplit("_", 1)[0] + "." + name.rsplit(".", 1)[1] for name in found)

    def add(self, name: str, ext: str, **age: float) -> Path:
        time = datetime.now(UTC) - timedelta(**age)
        path = self.dir / f"{name}_{time:%Y%m%dT%H%M%SZ}.{ext}"
        path.write_text("old")
        return path

    def sleeps(self) -> list[int]:
        return [int(n) for n in (self.tools / "sleeps").read_text().split()]

    def dumps_made(self) -> int:
        args = self.tools / "args"
        return args.read_text().count("pg_dump ") if args.exists() else 0


@pytest.fixture
def backup(tmp_path: Path) -> Backup:
    return Backup(tmp_path)


def test_files_are_private_and_no_secret_shows(backup: Backup) -> None:
    backup.memory()
    backup.dir.chmod(0o755)
    result = backup.run()
    assert result.returncode == 0, result.stderr
    assert backup.names() == ["ota_t.dump", f"{COLLECTION}.snapshot"]
    assert backup.dir.stat().st_mode & 0o777 == 0o700
    assert {p.stat().st_mode & 0o777 for p in backup.dir.iterdir()} == {0o600}
    # The tools got the secrets, but not in their arguments, and the log has none.
    assert (backup.tools / "password").read_text() == PASSWORD
    assert (backup.tools / "header").read_text() == f"api-key: {KEY}\n"
    shown = (backup.tools / "args").read_text() + result.stderr + result.stdout
    for secret in (PASSWORD, r"p%25w", KEY):
        assert secret not in shown
    assert "-n ota_t -Fc --no-owner --no-acl" in shown
    snapshots = f"http://qdrant:6333/collections/{COLLECTION}/snapshots"
    assert re.search(rf"-X DELETE .* {snapshots}/s-1.snapshot", shown)


def test_without_memory_qdrant_is_not_called(backup: Backup) -> None:
    assert backup.run().returncode == 0
    assert "curl" not in (backup.tools / "args").read_text()


@pytest.mark.parametrize("tool", ["pg_dump", "pg_restore"])
def test_a_failed_dump_leaves_no_file(backup: Backup, tool: str) -> None:
    backup.memory()
    backup.flag(f"{tool}_fails")
    result = backup.run()
    assert result.returncode == 1
    assert "ERROR backup failed: ota_t_" in result.stderr
    assert backup.names() == [f"{COLLECTION}.snapshot"]  # one failure does not stop the other


@pytest.mark.parametrize(("checksum", "size"), [("0" * 64, 8), (None, 9)])
def test_a_damaged_snapshot_leaves_no_file(backup: Backup, checksum: str | None, size: int) -> None:
    backup.memory()
    backup.created(checksum, size)
    result = backup.run()
    assert result.returncode == 1
    assert f"ERROR backup failed: {COLLECTION}_" in result.stderr
    assert backup.names() == ["ota_t.dump"]
    assert "-X DELETE" in (backup.tools / "args").read_text()


def test_qdrant_down_keeps_the_dump(backup: Backup) -> None:
    backup.memory()
    backup.flag("qdrant_down")
    result = backup.run()
    assert result.returncode == 1
    assert "ERROR backup failed: cannot list the memory collections" in result.stderr
    assert backup.names() == ["ota_t.dump"]


def test_old_files_are_deleted(backup: Backup) -> None:
    backup.memory()
    old = [backup.add("ota_t", "dump", days=8), backup.add(COLLECTION, "snapshot", days=8)]
    kept = [
        backup.add("ota_t", "dump", days=6),
        backup.add("ota_t2", "dump", days=99),  # another device
        backup.dir / "ota_t_before-update.dump",  # named by the owner
    ]
    kept[-1].write_text("mine")
    part = backup.dir / ".ota_t_20260101T000000Z.dump.partial"
    part.write_text("a killed run")
    result = backup.run()
    assert result.returncode == 0, result.stderr
    assert not any(p.exists() for p in [*old, part])
    assert all(p.exists() for p in kept)


def test_the_newest_good_backup_always_stays(backup: Backup) -> None:
    older, newest = (backup.add("ota_t", "dump", days=d) for d in (99, 98))
    backup.flag("pg_dump_fails")
    assert backup.run().returncode == 1
    assert (older.exists(), newest.exists()) == (False, True)


def _at(backup: Backup, **ago: float) -> None:
    backup.env["OTA_BACKUP_TIME"] = f"{datetime.now(UTC) - timedelta(**ago):%H:%M}"


def test_nightly_catches_up_then_waits_for_the_time(backup: Backup) -> None:
    _at(backup, hours=2)
    backup.add("ota_t", "dump", hours=3)
    backup.run("nightly")
    assert backup.dumps_made() == 1  # the second round finds the new file
    assert all(22 * 3600 - 90 < pause <= 22 * 3600 for pause in backup.sleeps())


def test_nightly_makes_no_second_backup_after_a_restart(backup: Backup) -> None:
    _at(backup, hours=2)
    backup.add("ota_t", "dump", hours=1)
    backup.run("nightly")
    assert backup.dumps_made() == 0


def test_nightly_uses_the_local_time(backup: Backup) -> None:
    backup.env["TZ"] = "UTC-5"  # POSIX: 5 h ahead of UTC
    _at(backup, hours=-4)  # 1 h ago there
    backup.run("nightly")
    assert all(23 * 3600 - 90 < pause <= 23 * 3600 for pause in backup.sleeps())


def test_nightly_retries_only_the_failed_part_after_an_hour(backup: Backup) -> None:
    _at(backup, hours=2)
    backup.memory()
    backup.flag("qdrant_down")
    backup.flag("after", 'rm -f "$TOOLS/qdrant_down"')
    result = backup.run("nightly")
    first, second = backup.sleeps()
    assert first == 3600 < second
    assert "the backup is not complete, next try in 3600 s" in result.stderr
    assert backup.names() == ["ota_t.dump", f"{COLLECTION}.snapshot"]
    assert backup.dumps_made() == 1


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OTA_DEVICE_ID", "../x"),
        ("OTA_DEVICE_ID", ""),
        ("OTA_BACKUP_KEEP_DAYS", "0"),
        ("OTA_BACKUP_TIME", "24:00"),
        ("OTA_DATABASE_URL", ""),
        ("OTA_DATABASE_URL", "postgresql://db/ota?user=u&password=hunter2"),
    ],
)
def test_a_bad_setting_stops_it(backup: Backup, name: str, value: str) -> None:
    backup.env[name] = value
    result = backup.run()
    assert result.returncode == 1
    assert f"ERROR backup {name}" in result.stderr
    assert "hunter2" not in result.stderr
    assert backup.names() == []


def test_a_missing_directory_stops_it(backup: Backup) -> None:
    backup.env["OTA_BACKUP_DIR"] = str(backup.dir / "none")
    result = backup.run()
    assert result.returncode == 1
    assert "ERROR backup cannot use the backup directory" in result.stderr
