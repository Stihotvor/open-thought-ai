"""Break-glass unlock file (decision D6): a tmpfs file only a shell in the container can make."""

import os
import stat
import time
from pathlib import Path

UNLOCK_DIR = Path("/run/ota")
UNLOCK_FILE = UNLOCK_DIR / "unlock"
ENV_DIR = "OTA_UNLOCK_DIR"  # tests only: a directory in place of the tmpfs mount
NAME = "unlock"
UNLOCK_TTL_S = 600  # a file older than this is stale: refused and removed


def unlock_dir() -> Path:
    override = os.environ.get(ENV_DIR)
    return Path(override) if override else UNLOCK_DIR


def create_unlock(directory: Path | None = None) -> Path:
    """Make the directory (0700) if absent and write the file (0600). Returns the path."""
    base = directory if directory is not None else unlock_dir()
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = base / NAME
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)
    return path


def consume_unlock(directory: Path | None = None) -> bool:
    """True and the file removed when it is a fresh regular 0600 file of this uid. Else False.

    A file older than UNLOCK_TTL_S is removed and refused."""
    path = (directory if directory is not None else unlock_dir()) / NAME
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        return False
    stale = time.time() - info.st_mtime > UNLOCK_TTL_S
    try:
        path.unlink()
    except OSError:
        return False
    return not stale
