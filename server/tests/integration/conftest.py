"""Postgres integration fixtures. All tests skip unless OTA_TEST_DATABASE_URL is set."""

import os
import uuid
from collections.abc import Callable, Iterator

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from ota_server.db.migrate import migrate
from ota_server.db.names import quoted_schema_name
from ota_server.db.settings import DbSettings
from ota_server.db.setup import setup_instance
from ota_server.db.setup_settings import SetupSettings

from .pg_support import AppInstance

TEST_URL_VAR = "OTA_TEST_DATABASE_URL"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "slow: waits more than 10 s (runs by default)")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get(TEST_URL_VAR):
        return
    skip = pytest.mark.skip(reason=f"{TEST_URL_VAR} is not set")
    for item in items:
        if "integration" in item.path.parts:
            item.add_marker(skip)


@pytest.fixture
def admin_url() -> str:
    return os.environ[TEST_URL_VAR]


@pytest.fixture
def admin_engine(admin_url: str) -> Iterator[Engine]:
    engine = create_engine(admin_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    yield engine
    engine.dispose()


@pytest.fixture
def device_id(admin_engine: Engine) -> Iterator[str]:
    """A unique DEVICE_ID per test. The schema is dropped afterwards."""
    ident = "t" + uuid.uuid4().hex[:16]
    yield ident
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quoted_schema_name(ident).as_string()} CASCADE"))


@pytest.fixture
def settings(admin_url: str, device_id: str) -> DbSettings:
    return DbSettings(device_id=device_id, database_url=admin_url)  # type: ignore[arg-type]


@pytest.fixture
def role_url(admin_url: str) -> Callable[[str, str], str]:
    def build(role: str, password: str) -> str:
        url = make_url(admin_url).set(username=role, password=password)
        return url.render_as_string(hide_password=False)

    return build


def _drop_role_cascade(engine: Engine, role: str) -> None:
    """Drop one role and what it owns or was granted. Superuser connection, autocommit."""
    with engine.connect() as conn:
        found = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first()
        if found is not None:
            conn.execute(text(f'DROP OWNED BY "{role}" CASCADE'))
            conn.execute(text(f'DROP ROLE "{role}"'))


@pytest.fixture
def temp_role(admin_engine: Engine) -> Iterator[Callable[[str], tuple[str, str]]]:
    """Factory: create a LOGIN role with the given extra flags. Returns (name, password)."""
    created: list[str] = []

    def make(flags: str) -> tuple[str, str]:
        name, password = "ota_adm_" + uuid.uuid4().hex[:12], uuid.uuid4().hex
        with admin_engine.connect() as conn:
            conn.execute(text(f"CREATE ROLE {name} LOGIN {flags} PASSWORD '{password}'"))
            if "CREATEROLE" in flags.split():
                # The admin creates the schema, so it needs CREATE on the database.
                # The owner role never gets this right.
                db = conn.engine.url.database
                conn.execute(text(f'GRANT CREATE ON DATABASE "{db}" TO {name}'))
        created.append(name)
        return name, password

    yield make
    for name in reversed(created):
        _drop_role_cascade(admin_engine, name)


@pytest.fixture(params=["superuser", "createrole"])
def setup_admin_url(
    request: pytest.FixtureRequest,
    admin_url: str,
    role_url: Callable[[str, str], str],
    temp_role: Callable[[str], tuple[str, str]],
) -> str:
    """The admin URL for setup: the test superuser, or a non-superuser CREATEROLE role."""
    if request.param == "superuser":
        return admin_url
    name, password = temp_role("CREATEROLE NOSUPERUSER")
    return role_url(name, password)


@pytest.fixture
def devices(admin_engine: Engine, device_id: str, setup_admin_url: str) -> Iterator[list[str]]:
    """Unique DEVICE_IDs of the test. Their schemas and cluster-wide roles are dropped after.

    Depends on setup_admin_url so the admin role is dropped last.
    """
    ids = [device_id]
    yield ids
    for ident in ids:
        schema = quoted_schema_name(ident).as_string()
        with admin_engine.connect() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        for kind in ("owner", "app"):
            _drop_role_cascade(admin_engine, f"ota_{ident}_{kind}")


def _drop_roles(engine: Engine, device_id: str) -> None:
    with engine.connect() as conn:
        for kind in ("app", "owner"):
            role = f"ota_{device_id}_{kind}"
            if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first():
                conn.execute(text(f'DROP OWNED BY "{role}" CASCADE'))
                conn.execute(text(f'DROP ROLE "{role}"'))


@pytest.fixture
def app_instance(
    admin_url: str, admin_engine: Engine, device_id: str, role_url: Callable[[str, str], str]
) -> Iterator[AppInstance]:
    owner_pw, app_pw = uuid.uuid4().hex, uuid.uuid4().hex
    cfg = SetupSettings(
        device_id=device_id,
        admin_database_url=SecretStr(admin_url),
        owner_db_password=SecretStr(owner_pw),
        app_db_password=SecretStr(app_pw),
    )
    try:
        setup_instance(cfg)
        owner_url = role_url(f"ota_{device_id}_owner", owner_pw)
        migrate(DbSettings(device_id=device_id, database_url=owner_url))  # type: ignore[arg-type]
        app_url = role_url(f"ota_{device_id}_app", app_pw)
        app = DbSettings(device_id=device_id, database_url=app_url)  # type: ignore[arg-type]
        owner = DbSettings(device_id=device_id, database_url=owner_url)  # type: ignore[arg-type]
        yield AppInstance(app, quoted_schema_name(device_id).as_string(), owner, cfg)
    finally:
        _drop_roles(admin_engine, device_id)
