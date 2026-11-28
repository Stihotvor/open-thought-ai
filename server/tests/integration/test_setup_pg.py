"""ota-db-setup against a real Postgres 16: rights, isolation, idempotency, secrets, failures.

Every test runs for a superuser admin and for a non-superuser CREATEROLE admin.
"""

import logging
import threading
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.pool import NullPool

from ota_server.db.migrate import migrate
from ota_server.db.settings import DbSettings
from ota_server.db.setup import SetupError, setup_instance
from ota_server.db.setup_cli import main
from ota_server.db.setup_settings import SetupSettings

MARKER = "MARKER-pw-7f3a"
AWKWARD = ["p'a\\ss\"é日本", "x'; DROP ROLE postgres; --"]
DENIED = "42501"
Urls = Callable[[str, str], str]
MakeCfg = Callable[..., SetupSettings]


def role_names(device_id: str) -> tuple[str, str]:
    return f"ota_{device_id}_owner", f"ota_{device_id}_app"


@pytest.fixture
def make_cfg(setup_admin_url: str, devices: list[str]) -> MakeCfg:
    def make(
        device_id: str | None = None,
        owner_pw: str | None = None,
        app_pw: str | None = None,
        admin_url: str | None = None,
    ) -> SetupSettings:
        if device_id is None:
            device_id = devices[0]
        elif device_id not in devices:
            devices.append(device_id)
        return SetupSettings(
            device_id=device_id,
            admin_database_url=SecretStr(admin_url or setup_admin_url),
            owner_db_password=SecretStr(owner_pw or uuid.uuid4().hex),
            app_db_password=SecretStr(app_pw or uuid.uuid4().hex),
        )

    return make


@pytest.fixture
def cfg(make_cfg: MakeCfg) -> SetupSettings:
    return make_cfg()


def second_device(devices: list[str]) -> str:
    ident = "t" + uuid.uuid4().hex[:16]
    devices.append(ident)
    return ident


def url_for(role_url: Urls, device_id: str, kind: str, cfg: SetupSettings) -> str:
    owner, app = role_names(device_id)
    if kind == "owner":
        return role_url(owner, cfg.owner_db_password.get_secret_value())
    return role_url(app, cfg.app_db_password.get_secret_value())


def engine_for(url: str) -> Engine:
    return create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 5})


def can_login(url: str) -> bool:
    engine = engine_for(url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except OperationalError:
        return False
    finally:
        engine.dispose()


def migrate_as_owner(role_url: Urls, cfg: SetupSettings, **kwargs: Any) -> None:
    url = url_for(role_url, cfg.device_id, "owner", cfg)
    migrate(DbSettings(device_id=cfg.device_id, database_url=url), **kwargs)  # type: ignore[arg-type]


def prepare(role_url: Urls, cfg: SetupSettings) -> None:
    """Setup, then migrate as the owner role."""
    setup_instance(cfg)
    migrate_as_owner(role_url, cfg)


def run_denied(engine: Engine, statement: str) -> None:
    with pytest.raises(DBAPIError) as info, engine.connect() as conn:
        conn.execute(text(statement))
    assert getattr(info.value.orig, "sqlstate", None) == DENIED, statement


def role_count(admin_engine: Engine, device_id: str) -> int:
    with admin_engine.connect() as conn:
        found = conn.execute(
            text("SELECT count(*) FROM pg_roles WHERE rolname = ANY(:n)"),
            {"n": list(role_names(device_id))},
        )
        return int(found.scalar() or 0)


def snapshot(admin_engine: Engine, device_id: str) -> list[str]:
    """Roles (with password verifiers), schema owner and ACLs, default ACLs, database ACL."""
    schema = f"ota_{device_id}"
    queries = [
        "SELECT a.rolname, a.rolpassword, s.setconfig, a.rolsuper, a.rolcreatedb, "
        "a.rolcreaterole, a.rolinherit FROM pg_authid a "
        "LEFT JOIN pg_db_role_setting s ON s.setrole = a.oid AND s.setdatabase = 0 "
        "WHERE a.rolname = ANY(:n) ORDER BY 1",
        "SELECT nspname, pg_get_userbyid(nspowner), nspacl FROM pg_namespace WHERE nspname = :s",
        "SELECT defaclrole::regrole::text, defaclobjtype, defaclacl FROM pg_default_acl "
        "WHERE defaclnamespace = to_regnamespace(:s) ORDER BY 1, 2",
        "SELECT datacl FROM pg_database WHERE datname = current_database()",
    ]
    out: list[str] = []
    with admin_engine.connect() as conn:
        for query in queries:
            params = {"n": list(role_names(device_id)), "s": schema}
            bound = {k: v for k, v in params.items() if f":{k}" in query}
            out.append(str([tuple(r) for r in conn.execute(text(query), bound)]))
    return out


# --- app role rights ---


def test_app_dml_works_and_ddl_is_denied(
    cfg: SetupSettings, admin_engine: Engine, role_url: Urls
) -> None:
    prepare(role_url, cfg)
    app = engine_for(url_for(role_url, cfg.device_id, "app", cfg))
    with app.begin() as conn:
        new_id = conn.execute(text("INSERT INTO conversation DEFAULT VALUES RETURNING id")).scalar()
        assert conn.execute(text("SELECT count(*) FROM conversation")).scalar() == 1
        conn.execute(text("UPDATE settings SET volume = 60"))
        assert conn.execute(text("SELECT volume FROM settings")).scalar() == 60
        conn.execute(text("DELETE FROM conversation WHERE id = :i"), {"i": new_id})
    for statement in (
        "CREATE TABLE t1 (id int)",
        "DROP TABLE conversation",
        "ALTER TABLE conversation ADD COLUMN extra int",
        "CREATE TABLE public.x (id int)",
    ):
        run_denied(app, statement)
    app.dispose()


def test_app_role_settings(cfg: SetupSettings, role_url: Urls) -> None:
    setup_instance(cfg)
    app = engine_for(url_for(role_url, cfg.device_id, "app", cfg))
    with app.connect() as conn:
        assert conn.execute(text("SHOW statement_timeout")).scalar() == "10s"
        assert conn.execute(text("SHOW idle_in_transaction_session_timeout")).scalar() == "30s"
        assert conn.execute(text("SHOW search_path")).scalar() == f"ota_{cfg.device_id}"
    app.dispose()


def test_later_tables_reach_the_app_role(cfg: SetupSettings, role_url: Urls) -> None:
    prepare(role_url, cfg)
    owner = engine_for(url_for(role_url, cfg.device_id, "owner", cfg))
    with owner.begin() as conn:
        conn.execute(text("CREATE TABLE later (id serial PRIMARY KEY, v int)"))
    app = engine_for(url_for(role_url, cfg.device_id, "app", cfg))
    with app.begin() as conn:
        conn.execute(text("INSERT INTO later (v) VALUES (1)"))
    owner.dispose()
    app.dispose()


# --- cross instance ---


def test_cross_instance_denied(make_cfg: MakeCfg, devices: list[str], role_url: Urls) -> None:
    kitchen, kids = make_cfg(), make_cfg(second_device(devices))
    for item in (kitchen, kids):
        prepare(role_url, item)
    pairs = [(kitchen, kids), (kids, kitchen)]
    for mine, other in pairs:
        app = engine_for(url_for(role_url, mine.device_id, "app", mine))
        schema = f"ota_{other.device_id}"
        for statement in (
            f"SELECT 1 FROM {schema}.conversation",
            f"INSERT INTO {schema}.conversation DEFAULT VALUES",
            f"UPDATE {schema}.settings SET volume = 1",
            f"DELETE FROM {schema}.conversation",
            f"CREATE TABLE {schema}.x (id int)",
        ):
            run_denied(app, statement)
        app.dispose()


def test_app_role_cannot_log_in_with_other_password(
    make_cfg: MakeCfg, devices: list[str], role_url: Urls
) -> None:
    kitchen, kids = make_cfg(), make_cfg(second_device(devices))
    setup_instance(kitchen)
    setup_instance(kids)
    wrong = role_url(role_names(kitchen.device_id)[1], kids.app_db_password.get_secret_value())
    assert not can_login(wrong)


# --- idempotent, parallel ---


def test_second_run_changes_nothing(cfg: SetupSettings, admin_engine: Engine) -> None:
    first = setup_instance(cfg)
    assert "create_owner_role" in first and "create_schema" in first
    before = snapshot(admin_engine, cfg.device_id)
    second = setup_instance(cfg)
    assert not [s for s in second if s.startswith(("create_", "rotate_"))]
    assert snapshot(admin_engine, cfg.device_id) == before


def test_cli_second_run_exits_zero(cfg: SetupSettings) -> None:
    assert main([], load=lambda: cfg) == 0
    assert main([], load=lambda: cfg) == 0


def test_two_parallel_runs(cfg: SetupSettings, admin_engine: Engine) -> None:
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def run() -> None:
        try:
            barrier.wait()
            setup_instance(cfg)
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert errors == []
    assert role_count(admin_engine, cfg.device_id) == 2


# --- migrate as owner ---


def test_migrate_cycle_as_owner_without_database_create(
    cfg: SetupSettings, admin_engine: Engine, role_url: Urls
) -> None:
    setup_instance(cfg)
    owner = role_names(cfg.device_id)[0]
    with admin_engine.connect() as conn:
        can_create = conn.execute(
            text("SELECT has_database_privilege(:r, current_database(), 'CREATE')"), {"r": owner}
        ).scalar()
    assert can_create is False
    migrate_as_owner(role_url, cfg)
    migrate_as_owner(role_url, cfg, downgrade=True, allow_downgrade=True)
    migrate_as_owner(role_url, cfg)


def test_rerun_after_migrate_as_the_admin(
    cfg: SetupSettings, admin_engine: Engine, role_url: Urls
) -> None:
    """T2 hint: GRANT ON ALL TABLES must not fail when the owner made the tables."""
    prepare(role_url, cfg)
    setup_instance(cfg)
    app = engine_for(url_for(role_url, cfg.device_id, "app", cfg))
    with app.begin() as conn:
        conn.execute(text("INSERT INTO conversation DEFAULT VALUES"))
    app.dispose()


# --- secrets ---


def check_no_marker(caplog: pytest.LogCaptureFixture, *items: object) -> None:
    assert MARKER not in caplog.text
    for item in items:
        assert MARKER not in str(item)
        assert MARKER not in repr(item)


def test_marker_absent_on_success(make_cfg: MakeCfg, caplog: pytest.LogCaptureFixture) -> None:
    marked = make_cfg(owner_pw=MARKER + "-o", app_pw=MARKER + "-a")
    caplog.set_level(logging.DEBUG)
    setup_instance(marked)
    assert main(["--rotate-passwords"], load=lambda: marked) == 0
    check_no_marker(caplog, marked)


def test_marker_absent_on_failure(
    make_cfg: MakeCfg, admin_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    marked = make_cfg(owner_pw=MARKER + "-o", app_pw=MARKER + "-a")
    _, app = role_names(marked.device_id)
    with admin_engine.connect() as conn:
        conn.execute(text(f"CREATE ROLE {app} LOGIN CREATEDB"))
    caplog.set_level(logging.DEBUG)
    with pytest.raises(SetupError) as info:
        setup_instance(marked)
    assert main([], load=lambda: marked) == 1
    check_no_marker(caplog, marked, info.value)


def test_marker_admin_password_absent_when_login_fails(
    make_cfg: MakeCfg, admin_url: str, role_url: Urls, caplog: pytest.LogCaptureFixture
) -> None:
    bad = make_cfg(admin_url=role_url("postgres", MARKER + "-wrong"))
    caplog.set_level(logging.DEBUG)
    with pytest.raises(SetupError) as info:
        setup_instance(bad)
    assert main([], load=lambda: bad) == 1
    check_no_marker(caplog, bad, info.value)


# --- failures ---


def test_admin_without_createrole(
    make_cfg: MakeCfg,
    admin_engine: Engine,
    role_url: Urls,
    temp_role: Callable[[str], tuple[str, str]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    name, password = temp_role("NOCREATEROLE NOSUPERUSER")
    limited = make_cfg(admin_url=role_url(name, password))
    caplog.set_level(logging.INFO)
    with pytest.raises(SetupError, match="CREATEROLE"):
        setup_instance(limited)
    assert main([], load=lambda: limited) == 1
    assert "CREATEROLE" in caplog.text
    assert role_count(admin_engine, limited.device_id) == 0


@pytest.mark.parametrize("password", AWKWARD)
def test_awkward_password_can_log_in(
    make_cfg: MakeCfg, role_url: Urls, admin_engine: Engine, password: str
) -> None:
    awkward = make_cfg(owner_pw=password, app_pw=password)
    setup_instance(awkward)
    for kind in ("owner", "app"):
        assert can_login(url_for(role_url, awkward.device_id, kind, awkward))
    with admin_engine.connect() as conn:
        assert conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname='postgres'")).first()


def test_foreign_owned_schema_aborts(cfg: SetupSettings, admin_engine: Engine) -> None:
    schema = f"ota_{cfg.device_id}"
    with admin_engine.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema} AUTHORIZATION CURRENT_USER"))
    before = snapshot(admin_engine, cfg.device_id)
    with pytest.raises(SetupError, match="another owner"):
        setup_instance(cfg)
    assert role_count(admin_engine, cfg.device_id) == 0
    assert snapshot(admin_engine, cfg.device_id) == before


def test_role_with_wrong_flags_aborts(cfg: SetupSettings, admin_engine: Engine) -> None:
    owner, app = role_names(cfg.device_id)
    with admin_engine.connect() as conn:
        conn.execute(text(f"CREATE ROLE {app} LOGIN CREATEDB"))
    before = snapshot(admin_engine, cfg.device_id)
    with pytest.raises(SetupError, match="unexpected flags"):
        setup_instance(cfg)
    assert role_count(admin_engine, cfg.device_id) == 1
    assert snapshot(admin_engine, cfg.device_id) == before
    with admin_engine.connect() as conn:
        flag = conn.execute(
            text("SELECT rolcreatedb FROM pg_roles WHERE rolname = :r"), {"r": app}
        ).scalar()
    assert flag is True
    assert owner


def test_role_member_of_another_role_aborts(cfg: SetupSettings, admin_engine: Engine) -> None:
    _, app = role_names(cfg.device_id)
    with admin_engine.connect() as conn:
        conn.execute(text(f"CREATE ROLE {app} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"))
        conn.execute(text(f"GRANT pg_read_all_data TO {app}"))
    before = snapshot(admin_engine, cfg.device_id)
    with pytest.raises(SetupError, match="unexpected flags; nothing was changed"):
        setup_instance(cfg)
    assert role_count(admin_engine, cfg.device_id) == 1
    assert snapshot(admin_engine, cfg.device_id) == before


# --- rotate ---


def test_rotate_passwords(make_cfg: MakeCfg, role_url: Urls) -> None:
    old = make_cfg(owner_pw="oldOwner1", app_pw="oldPw1")
    setup_instance(old)
    new = make_cfg(owner_pw="newOwner2", app_pw="newPw2")
    setup_instance(new)
    assert can_login(url_for(role_url, old.device_id, "app", old))
    assert not can_login(url_for(role_url, new.device_id, "app", new))
    assert main(["--rotate-passwords"], load=lambda: new) == 0
    assert can_login(url_for(role_url, new.device_id, "app", new))
    assert not can_login(url_for(role_url, old.device_id, "app", old))
    assert can_login(url_for(role_url, new.device_id, "owner", new))
    assert main(["--rotate-passwords"], load=lambda: new) == 0
    assert can_login(url_for(role_url, new.device_id, "app", new))
