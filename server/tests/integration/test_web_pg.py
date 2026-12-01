"""Web pages T7: the history pages against a real Postgres (decision rule 15, dba rules 2, 3, 4, 7).

One module-wide instance (roles, schema, migrations to head) holds 10,000 conversations and
200,000 turns. The app is the real app, called from loopback, using the app role. Skipped without
OTA_TEST_DATABASE_URL. Use a throw-away container only.

Measured numbers are recorded in the comments of the tests that take them (see
test_index_build_time and test_left_against_substr) and printed with -s.
"""

import html
import os
import re
import socket
import statistics
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from ota_server.config import Settings
from ota_server.db.migrate import migrate
from ota_server.db.names import quoted_schema_name
from ota_server.db.settings import DbSettings
from ota_server.db.setup import setup_instance
from ota_server.db.setup_settings import SetupSettings
from ota_server.main import create_app
from ota_server.web import queries, views
from ota_server.web.auth_deps import require_session
from ota_server.web.auth_password import hash_password
from ota_server.web.auth_sessions import Session
from ota_server.web.db import db_conn

CONVERSATIONS = 10_000
TURNS_PER_CONVERSATION = 20
TIE_GROUP = 100  # conversations that share one timestamp
BIG_TURNS = 20  # turns of the first conversation that hold large text
BIG_MD5_COUNT = 16_000  # 32 characters each: about 500 KB per large turn
DIGEST = "0" * 64
PAGES = ("/", "/mcp", "/tools", "/settings", "/history")
REPEATS = 50
P95_LIMIT_MS = 300.0
UUID_LINK = re.compile(r'href="/history/([0-9a-f-]{36})"')
NEXT_LINK = re.compile(r'href="(/history\?cursor=[^"]+)"')
READ_ONLY_SQLSTATE = "25006"


@dataclass(frozen=True)
class Big:
    schema: str  # quoted schema name
    app_url: str
    first_conversation: str  # the one whose turns are large


def _admin_engine() -> Engine:
    return create_engine(
        os.environ["OTA_TEST_DATABASE_URL"], poolclass=NullPool, isolation_level="AUTOCOMMIT"
    )


def _role_url(role: str, password: str) -> str:
    url = make_url(os.environ["OTA_TEST_DATABASE_URL"]).set(username=role, password=password)
    return url.render_as_string(hide_password=False)


def _seed(conn: Connection, schema: str) -> None:
    conn.execute(
        text(
            f"INSERT INTO {schema}.conversation (started_at, ended_at) "
            "SELECT t, CASE WHEN (g / :tie) % 10 = 0 THEN NULL ELSE t + interval '5 minutes' END "
            "FROM (SELECT g, timestamptz '2026-01-01' + (g / :tie) * interval '1 hour' "
            "+ interval '123456 microseconds' AS t "
            "FROM generate_series(0, CAST(:n AS integer) - 1) g) s"
        ),
        {"n": CONVERSATIONS, "tie": TIE_GROUP},
    )
    conn.execute(
        text(
            f"INSERT INTO {schema}.turn (conversation_id, role, content) "
            "SELECT c.id, CASE WHEN k % 2 = 1 THEN 'user' ELSE 'assistant' END, "
            "'turn ' || k || ' ' || repeat('word ', 20) "
            f"FROM {schema}.conversation c CROSS JOIN generate_series(1, :k) k"
        ),
        {"k": TURNS_PER_CONVERSATION},
    )
    conn.execute(text(f"ANALYZE {schema}.conversation"))
    conn.execute(text(f"ANALYZE {schema}.turn"))


def _make_big_turns(conn: Connection, schema: str) -> str:
    """Give the turns of one conversation about 500 KB of text each (not very compressible)."""
    cid = str(conn.execute(text(f"SELECT id FROM {schema}.conversation LIMIT 1")).scalar())
    conn.execute(
        text(
            f"UPDATE {schema}.turn SET content = "
            "(SELECT string_agg(md5(g::text || random()::text), '') "
            "FROM generate_series(1, :m) g) WHERE conversation_id = CAST(:c AS uuid)"
        ),
        {"m": BIG_MD5_COUNT, "c": cid},
    )
    size = conn.execute(
        text(
            f"SELECT min(length(content)) FROM {schema}.turn "
            "WHERE conversation_id = CAST(:c AS uuid)"
        ),
        {"c": cid},
    ).scalar()
    assert size is not None and size > 100_000, size
    conn.execute(text(f"VACUUM ANALYZE {schema}.turn"))
    return cid


def _drop_roles(engine: Engine, device_id: str) -> None:
    with engine.connect() as conn:
        for kind in ("app", "owner"):
            role = f"ota_{device_id}_{kind}"
            if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first():
                conn.execute(text(f'DROP OWNED BY "{role}" CASCADE'))
                conn.execute(text(f'DROP ROLE "{role}"'))


@pytest.fixture(scope="module")
def big() -> Iterator[Big]:
    engine = _admin_engine()
    device_id = "t" + uuid.uuid4().hex[:16]
    owner_pw, app_pw = uuid.uuid4().hex, uuid.uuid4().hex
    cfg = SetupSettings(
        device_id=device_id,
        admin_database_url=SecretStr(os.environ["OTA_TEST_DATABASE_URL"]),
        owner_db_password=SecretStr(owner_pw),
        app_db_password=SecretStr(app_pw),
    )
    schema = quoted_schema_name(device_id).as_string()
    try:
        setup_instance(cfg)
        owner_url = _role_url(f"ota_{device_id}_owner", owner_pw)
        owner = DbSettings(device_id=device_id, database_url=owner_url)  # type: ignore[arg-type]
        migrate(owner)
        with engine.connect() as conn:
            _seed(conn, schema)
            cid = _make_big_turns(conn, schema)
        app_url = _role_url(f"ota_{device_id}_app", app_pw)
        yield Big(schema, app_url, cid)
    finally:
        with engine.connect() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        _drop_roles(engine, device_id)
        engine.dispose()


class WithPeer:
    """ASGI wrapper that sets the TCP peer address the guard sees."""

    def __init__(self, app: FastAPI, peer: str) -> None:
        self.app = app
        self.peer = peer

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": (self.peer, 5000)}
        await self.app(scope, receive, send)


def _use_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, url: str) -> None:
    monkeypatch.chdir(tmp_path)  # no .env file and no servers file here
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", hash_password("Tr0ub4dor-test-9"))
    monkeypatch.setenv("OTA_DATABASE_URL", url)


def _client() -> TestClient:
    app = create_app(Settings())  # type: ignore[call-arg]  # values come from the environment
    session = Session("test-sid", "test-csrf", 0.0, 0.0, 0.0)
    app.dependency_overrides[require_session] = lambda: session  # not about login
    return TestClient(WithPeer(app, "127.0.0.1"), raise_server_exceptions=False)


@pytest.fixture
def web(big: Big, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    _use_env(monkeypatch, tmp_path, big.app_url)
    return _client()


@pytest.fixture
def app_settings(big: Big) -> DbSettings:
    return DbSettings(device_id="test", database_url=big.app_url)  # type: ignore[arg-type]


def _plan(conn: Connection, sql: str, params: dict[str, Any], options: str = "") -> str:
    rows = conn.execute(text(f"EXPLAIN {options} {sql}"), params)
    return "\n".join(str(r[0]) for r in rows)


def _page_two_cursor(settings: DbSettings) -> dict[str, str]:
    with db_conn(settings) as conn:
        rows = queries.list_conversations(conn, None)
    page = views.build_history_page(rows)
    assert page.next_cursor is not None
    cursor = views.decode_cursor(page.next_cursor)
    assert cursor is not None
    return {"ts": cursor[0], "id": cursor[1]}


# --- plans ---


def test_list_uses_the_index(app_settings: DbSettings) -> None:
    params = _page_two_cursor(app_settings)
    with db_conn(app_settings) as conn:
        plan = _plan(conn, queries.LIST_NEXT_SQL, params)
    print("\n" + plan)
    assert "Index Scan Backward" in plan, plan
    assert "ix_conversation_last_activity_id" in plan, plan
    assert "Sort" not in plan, plan
    index_cond = [line for line in plan.splitlines() if "Index Cond" in line]
    assert index_cond, plan  # the row compare is the index condition, not a filter
    assert "id" in index_cond[0] and "<" in index_cond[0], plan


def test_first_page_uses_the_index(app_settings: DbSettings) -> None:
    with db_conn(app_settings) as conn:
        plan = _plan(conn, queries.LIST_FIRST_SQL, {})
    assert "Index Scan Backward" in plan, plan
    assert "Sort" not in plan, plan


def test_turn_query_uses_an_index(big: Big, app_settings: DbSettings) -> None:
    params = {"id": big.first_conversation, "after": 0}
    with db_conn(app_settings) as conn:
        plan = _plan(conn, queries.TURNS_SQL, params)
    assert "Seq Scan" not in plan, plan
    assert "Index" in plan, plan


# --- measurements ---


def test_index_build_time(big: Big) -> None:
    """Rebuild the index of migration 0002 on 10,000 rows and time it, as the migration runs it.

    MEASURED (2026-11-30, throw-away container): CREATE INDEX CONCURRENTLY took 15.3 ms.
    """
    engine = _admin_engine()
    schema = big.schema
    name = "ix_conversation_last_activity_id"
    try:
        with engine.connect() as conn:
            conn.execute(text(f"DROP INDEX {schema}.{name}"))
            started = time.perf_counter()
            conn.execute(
                text(
                    f"CREATE INDEX CONCURRENTLY {name} ON {schema}.conversation "
                    "((coalesce(ended_at, started_at)), id)"
                )
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            valid = conn.execute(
                text("SELECT indisvalid FROM pg_index WHERE indexrelid = CAST(:n AS regclass)"),
                {"n": f"{schema}.{name}"},
            ).scalar()
            conn.execute(text(f"ANALYZE {schema}.conversation"))
    finally:
        engine.dispose()
    print(f"\nindex build (CONCURRENTLY, 10,000 rows): {elapsed_ms:.1f} ms")
    assert valid is True
    assert elapsed_ms < 10_000


def _execution_ms(plan: str) -> float:
    match = re.search(r"Execution Time: ([0-9.]+) ms", plan)
    assert match, plan
    return float(match.group(1))


def _median_ms(conn: Connection, sql: str, params: dict[str, Any]) -> tuple[float, str]:
    runs = [_plan(conn, sql, params, "(ANALYZE, BUFFERS)") for _ in range(7)]
    return statistics.median(_execution_ms(r) for r in runs), runs[-1]


def test_left_against_substr(big: Big, app_settings: DbSettings) -> None:
    """EXPLAIN (ANALYZE, BUFFERS) of the turn query on 20 turns of about 500 KB each.

    Decision: keep left() unless substr() is clearly cheaper.

    MEASURED (2026-11-30, throw-away container, median of 7, 20 turns of about 500 KB, all
    buffers cached): left 0.19 ms, substr 0.16 ms. Both plans are the same (bitmap scan of
    ix_turn_conversation_id_id, then Sort on id). The difference is noise, so left() stays.
    """
    params = {"id": big.first_conversation, "after": 0}
    substr_sql = queries.TURNS_SQL.replace(
        f"left(content, {queries.CUT + 1})", f"substr(content, 1, {queries.CUT + 1})"
    )
    assert substr_sql != queries.TURNS_SQL
    with db_conn(app_settings) as conn:
        left_ms, left_plan = _median_ms(conn, queries.TURNS_SQL, params)
        substr_ms, substr_plan = _median_ms(conn, substr_sql, params)
    print(f"\nleft:   median {left_ms:.2f} ms\n{left_plan}")
    print(f"substr: median {substr_ms:.2f} ms\n{substr_plan}")
    assert left_ms > 0 and substr_ms > 0
    assert left_ms < 1000  # far below the 3 s statement timeout


# --- behaviour through the real app ---


def test_latency_p95_per_page(web: TestClient) -> None:
    for path in PAGES:
        web.get(path)  # warm up
        times: list[float] = []
        for _ in range(REPEATS):
            started = time.perf_counter()
            response = web.get(path)
            times.append((time.perf_counter() - started) * 1000)
            assert response.status_code == 200, path
        p95 = sorted(times)[int(0.95 * REPEATS) - 1]
        print(f"p95 {path}: {p95:.1f} ms (median {statistics.median(times):.1f} ms)")
        assert p95 < P95_LIMIT_MS, path


def test_conversation_page_with_large_turns(web: TestClient, big: Big) -> None:
    response = web.get(f"/history/{big.first_conversation}")
    assert response.status_code == 200
    assert len(response.text) < 200_000  # 20 turns of 500 KB are cut to 500 characters each
    assert "truncated" in response.text


def test_one_connection_per_request(web: TestClient) -> None:
    opened: list[object] = []

    def count(dbapi_connection: object, record: object) -> None:
        opened.append(dbapi_connection)

    event.listen(Engine, "connect", count)
    try:
        response = web.get("/history")
    finally:
        event.remove(Engine, "connect", count)
    assert response.status_code == 200
    assert len(opened) <= 1
    assert len(opened) == 1  # and the page did read the database


def test_connection_is_read_only(app_settings: DbSettings) -> None:
    with pytest.raises(DBAPIError) as caught, db_conn(app_settings) as conn:
        conn.execute(text("INSERT INTO conversation DEFAULT VALUES"))
    orig = caught.value.orig
    assert getattr(orig, "sqlstate", None) == READ_ONLY_SQLSTATE
    assert "read-only" in str(orig)


def _history_ids(web: TestClient) -> list[str]:
    ids: list[str] = []
    target: str | None = "/history"
    while target:
        response = web.get(target)
        assert response.status_code == 200
        ids += UUID_LINK.findall(response.text)
        link = NEXT_LINK.search(response.text)
        target = html.unescape(link.group(1)) if link else None
    return ids


def test_equal_timestamps_across_pages(web: TestClient, big: Big) -> None:
    ids = _history_ids(web)
    assert len(ids) == CONVERSATIONS
    assert len(set(ids)) == CONVERSATIONS  # none repeated, none skipped
    engine = create_engine(big.app_url, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            stored = {str(r[0]) for r in conn.execute(text("SELECT id FROM conversation"))}
    finally:
        engine.dispose()
    assert set(ids) == stored


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_database_down(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    url = make_url(os.environ["OTA_TEST_DATABASE_URL"]).set(
        username="nobody", password="x", host="127.0.0.1", port=_closed_port()
    )
    _use_env(monkeypatch, tmp_path, url.render_as_string(hide_password=False))
    web = _client()
    assert web.get("/healthz").json() == {"status": "ok"}
    assert web.get("/history").status_code == 503
