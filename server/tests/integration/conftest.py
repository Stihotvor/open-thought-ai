"""Postgres integration fixtures. All tests skip unless OTA_TEST_DATABASE_URL is set."""

import os
import shutil
import uuid
from collections.abc import Callable, Iterator

import pytest
from pg_support import MARKER_DATABASE, SECRET_MARKER, Instance, pg_connect, seed, with_database
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from ota_server.db.migrate import migrate
from ota_server.db.names import quoted_schema_name
from ota_server.db.settings import DbSettings
from ota_server.db.setup import setup_instance

TEST_URL_VAR = "OTA_TEST_DATABASE_URL"
SCRATCH_URL_VAR = "OTA_SCRATCH_ADMIN_URL"
QDRANT_URL_VAR = "OTA_TEST_QDRANT_URL"
QDRANT_KEY_VAR = "OTA_TEST_QDRANT_API_KEY"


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


# --- backup and restore fixtures (the scratch server and Qdrant are opt-in per test) ---


@pytest.fixture
def pg_tools() -> None:
    if shutil.which("pg_dump") is None or shutil.which("pg_restore") is None:
        pytest.skip("pg_dump and pg_restore are not on PATH")


@pytest.fixture
def scratch_admin_url() -> str:
    """OTA_SCRATCH_ADMIN_URL. Skips without it, or when the server has no marker database."""
    url = os.environ.get(SCRATCH_URL_VAR)
    if not url:
        pytest.skip(f"{SCRATCH_URL_VAR} is not set")
    with pg_connect(url, autocommit=True) as connection:
        found = connection.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (MARKER_DATABASE,)
        ).fetchone()
    if found is None:
        pytest.skip(f"the scratch server has no {MARKER_DATABASE} database")
    return url


@pytest.fixture
def scratch_db(scratch_admin_url: str) -> Iterator[Callable[[], str]]:
    """Factory: create an ota_scratch_<random> database. Returns its URL. Dropped afterwards."""
    created: list[str] = []

    def make() -> str:
        name = "ota_scratch_" + uuid.uuid4().hex[:16]
        with pg_connect(scratch_admin_url, autocommit=True) as connection:
            connection.execute(f'CREATE DATABASE "{name}"')
        created.append(name)
        return with_database(scratch_admin_url, name)

    yield make
    with pg_connect(scratch_admin_url, autocommit=True) as connection:
        for name in created:
            connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def qdrant_url() -> str:
    url = os.environ.get(QDRANT_URL_VAR)
    if not url:
        pytest.skip(f"{QDRANT_URL_VAR} is not set")
    return url


@pytest.fixture
def qdrant_api_key() -> str | None:
    return os.environ.get(QDRANT_KEY_VAR) or None


@pytest.fixture
def instance(admin_url: str, admin_engine: Engine, device_id: str) -> Iterator[Instance]:
    """Roles, schema and grants by setup_instance, tables by migrate, seed rows by the app role.

    Passwords hold SECRET_MARKER so tests can prove it never leaks. Roles are dropped after.
    """
    owner_pw, app_pw = f"{SECRET_MARKER}-{uuid.uuid4().hex}", f"{SECRET_MARKER}-{uuid.uuid4().hex}"
    owner_name, app_name = f"ota_{device_id}_owner", f"ota_{device_id}_app"

    def url(role: str, password: str) -> str:
        return make_url(admin_url).set(username=role, password=password).render_as_string(False)

    found = Instance(
        device_id, admin_url, url(owner_name, owner_pw), url(app_name, app_pw), owner_pw, app_pw
    )
    try:
        setup_instance(found.setup_settings())
        migrate(DbSettings(device_id=device_id, database_url=found.owner_url))  # type: ignore[arg-type]
        seed(found.app_url)
        yield found
    finally:
        for role in (app_name, owner_name):
            _drop_role_cascade(admin_engine, role)
