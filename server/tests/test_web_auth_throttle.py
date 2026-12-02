"""LoginThrottle with a fake clock (admin login rules 2 and 9)."""

import threading

from ota_server.web.auth_throttle import LoginThrottle


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make() -> tuple[LoginThrottle, Clock]:
    clock = Clock()
    return LoginThrottle(clock), clock


def fail(t: LoginThrottle, ip: str, n: int) -> list[str]:
    return [t.record_failure(ip) for _ in range(n)]


def test_open_by_default() -> None:
    t, _ = make()
    assert t.check("1.1.1.1") == 0


def test_ip_lock_on_fifth_failure() -> None:
    t, clock = make()
    assert fail(t, "a", 4) == ["none"] * 4
    assert t.check("a") == 0
    assert t.record_failure("a") == "ip_lock"
    assert t.check("a") == 900
    assert t.check("b") == 0
    clock.now += 100
    assert t.check("a") == 800


def test_ip_lock_expires() -> None:
    t, clock = make()
    fail(t, "a", 5)
    clock.now += 900
    assert t.check("a") == 0
    assert fail(t, "a", 4) == ["none"] * 4  # fresh budget


def test_failures_outside_window_do_not_count() -> None:
    """QA-106: failures older than 5 minutes do not count."""
    t, clock = make()
    fail(t, "a", 4)
    clock.now += 301
    assert t.record_failure("a") == "none"
    assert t.check("a") == 0


def test_failures_while_locked_do_not_retrigger() -> None:
    t, _ = make()
    fail(t, "a", 5)
    assert t.record_failure("a") == "none"
    assert t.check("a") == 900


def test_success_clears_ip() -> None:
    t, _ = make()
    fail(t, "a", 4)
    t.record_success("a")
    assert fail(t, "a", 4) == ["none"] * 4
    t.record_success("unknown")


def test_global_lock_across_ips() -> None:
    """QA-108: 20 failures from 20 IPs lock every IP."""
    t, clock = make()
    results = []
    for i in range(20):
        results.append(t.record_failure(f"ip{i}"))
        clock.now += 10  # 190 s total, inside 900
    assert results[:19] == ["none"] * 19
    assert results[19] == "global_lock"
    assert t.check("fresh") > 0
    assert t.check("ip0") > 0
    clock.now += 900
    assert t.check("fresh") == 0


def test_global_window_expiry() -> None:
    t, clock = make()
    for i in range(19):
        t.record_failure(f"ip{i}")
    clock.now += 901
    assert t.record_failure("x") == "none"
    assert t.check("x") == 0


def test_success_does_not_clear_global() -> None:
    t, _ = make()
    for i in range(19):
        t.record_failure(f"ip{i}")
        t.record_success(f"ip{i}")
    assert t.record_failure("z") == "global_lock"


def test_check_returns_longest_lock() -> None:
    t, clock = make()
    fail(t, "a", 5)
    clock.now += 500
    for i in range(20):
        t.record_failure(f"g{i}")
    assert t.check("a") == 900


def test_table_cap_drops_oldest() -> None:
    """QA-112: the per-IP table is capped at 1,024 keys."""
    t, clock = make()
    for i in range(1100):
        clock.now += 0.001
        t.record_failure(f"ip{i}")
    assert t.tracked_ips() <= 1024


def test_repr_has_no_ips() -> None:
    t, _ = make()
    t.record_failure("10.9.8.7")
    assert "10.9.8.7" not in repr(t)


def test_threaded_failures() -> None:
    t, _ = make()
    threads = [threading.Thread(target=lambda: fail(t, "a", 10)) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert t.check("a") == 900


def test_begin_reserves_attempts_in_flight() -> None:
    t, _ = make()
    assert [t.begin("a") for _ in range(5)] == [0] * 5
    assert t.begin("a") > 0  # in-flight alone fills the budget
    assert t.begin("b") == 0
    t.record_failure("a")  # one finished: failure replaces its reservation
    assert t.begin("a") > 0
    t.record_success("b")
    assert t.begin("b") == 0


def test_release_frees_a_reservation() -> None:
    t, _ = make()
    for _ in range(5):
        assert t.begin("a") == 0
    t.release("a")
    assert t.begin("a") == 0


def test_begin_returns_lock_wait_when_locked() -> None:
    t, _ = make()
    fail(t, "a", 5)
    assert t.begin("a") == 900


def test_trim_never_evicts_locked_bucket() -> None:
    from ota_server.web import auth_throttle

    t, _ = make()
    fail(t, "locked", 5)
    for i in range(auth_throttle.MAX_IPS + 50):
        t.record_failure(f"ip{i}")
    assert t.check("locked") == 900
    assert t.tracked_ips() <= auth_throttle.MAX_IPS


def test_full_table_of_locks_refuses_new_ips() -> None:
    from ota_server.web import auth_throttle

    auth_throttle.MAX_IPS = 3
    try:
        t, _ = make()
        for ip in ("a", "b", "c"):
            fail(t, ip, 5)
        assert t.begin("new") == 60
        assert t.tracked_ips() == 3
        assert t.begin("a") == 900
    finally:
        auth_throttle.MAX_IPS = 1024
