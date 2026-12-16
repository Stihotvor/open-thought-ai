"""The active device token hash, swappable without a restart (decision D5).

Single event loop, so a plain attribute swap needs no lock. Errors never carry a value.
"""

from sqlalchemy import text

from ..db.engine import make_engine
from ..db.settings import DbSettings

SELECT_SQL = "SELECT device_token_sha256 FROM settings WHERE id"


class TokenHolder:
    def __init__(self, env_sha256: str) -> None:
        self._value = env_sha256

    def set(self, sha256: str) -> None:
        self._value = sha256

    def value(self) -> str:
        return self._value


def read_db_hash(db_settings: DbSettings) -> str | None:
    """The stored hash, or None when the column is NULL or the row is missing."""
    with make_engine(db_settings).connect() as connection:
        value = connection.execute(text(SELECT_SQL)).scalar()
    return value if isinstance(value, str) else None


def load_token_hash(db_settings: DbSettings, env_hash: str) -> str:
    """The DB value when set, else the env value. No database URL means the env value."""
    if db_settings.database_url is None:
        return env_hash
    return read_db_hash(db_settings) or env_hash
