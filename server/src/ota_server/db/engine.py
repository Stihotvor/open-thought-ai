"""Engine for migrations: one direct connection, no pool. The URL is never logged."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.pool import NullPool

from ota_server.db.settings import DbSettings

PACKAGE_DIR = Path(__file__).resolve().parent
CONNECT_TIMEOUT_SECONDS = 5


def build_engine(url: str, connect_timeout: int = CONNECT_TIMEOUT_SECONDS) -> Engine:
    """An engine with NullPool: it holds no connection, so one engine can live for the process."""
    return create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": connect_timeout})


def make_engine(settings: DbSettings) -> Engine:
    """Build an engine with NullPool. Raises ValueError when no database URL is set."""
    if settings.database_url is None:
        raise ValueError("OTA_DATABASE_URL is not set")
    return build_engine(settings.database_url.get_secret_value())


def connect(settings: DbSettings) -> Connection:
    """Open one direct connection."""
    return make_engine(settings).connect()


def base_config() -> Config:
    """Alembic config with the packaged ini file and migrations directory."""
    config = Config(str(PACKAGE_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(PACKAGE_DIR / "migrations"))
    return config
