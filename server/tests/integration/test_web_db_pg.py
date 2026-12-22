"""Web page database reads on a real Postgres: the cached engine against a new engine per read.

Measured on postgres:16 in a throw-away container (see docs/design/web-pages-followups):
the numbers print with -s. The test only fails if the cached engine is clearly slower.
"""

import statistics
import time

from ota_server.db.engine import make_engine
from ota_server.web import db as web_db

from .pg_support import AppInstance

READS = 40


def _median_ms(read: object, n: int = READS) -> float:
    times = []
    for _ in range(n):
        started = time.perf_counter()
        read()  # type: ignore[operator]
        times.append((time.perf_counter() - started) * 1000)
    return statistics.median(times)


def test_cached_engine_is_not_slower_than_a_new_engine(app_instance: AppInstance) -> None:
    settings = app_instance.app
    web_db._engine.cache_clear()

    def fresh() -> None:
        with make_engine(settings).connect() as conn:
            conn.exec_driver_sql("SELECT 1")

    def cached() -> None:
        with web_db.db_conn(settings) as conn:
            conn.exec_driver_sql("SELECT 1")

    cached()  # warm up both paths once
    fresh()
    fresh_ms, cached_ms = _median_ms(fresh), _median_ms(cached)
    print(f"median per read: new engine {fresh_ms:.2f} ms, cached engine {cached_ms:.2f} ms")
    assert cached_ms < fresh_ms * 1.5
    web_db._engine.cache_clear()
