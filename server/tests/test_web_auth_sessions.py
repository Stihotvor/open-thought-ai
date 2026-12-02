"""SessionStore with a fake clock (admin login rules 2 and 6)."""

import threading

from ota_server.web.auth_sessions import SessionStore


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(max_sessions: int = 64) -> tuple[SessionStore, Clock]:
    clock = Clock()
    return SessionStore(clock, max_sessions=max_sessions), clock


def test_create_and_get() -> None:
    store, _ = make()
    s = store.create()
    assert len(s.id) >= 43 and len(s.csrf) >= 43 and s.id != s.csrf
    got = store.get(s.id)
    assert got is not None and got.csrf == s.csrf


def test_unknown_id() -> None:
    store, _ = make()
    assert store.get("nope") is None


def test_idle_expiry_and_touch() -> None:
    store, clock = make()
    s = store.create()
    clock.now += 1700
    assert store.get(s.id) is not None
    clock.now += 1700
    assert store.get(s.id) is not None  # touched, so still alive
    clock.now += 1801
    assert store.get(s.id) is None
    assert len(store) == 0


def test_absolute_expiry_even_if_active() -> None:
    store, clock = make()
    s = store.create()
    for _ in range(16):
        clock.now += 1700
        assert store.get(s.id) is not None
    clock.now += 1700  # 28900 s since creation
    assert store.get(s.id) is None


def test_rotate_new_id_and_csrf_old_deleted() -> None:
    store, clock = make()
    s = store.create()
    clock.now += 10
    new = store.rotate(s.id)
    assert new is not None
    assert new.id != s.id and new.csrf != s.csrf
    assert new.reauth_at == clock.now
    assert store.get(s.id) is None
    assert store.get(new.id) is not None


def test_rotate_unknown_or_expired() -> None:
    store, clock = make()
    assert store.rotate("nope") is None
    s = store.create()
    clock.now += 5000
    assert store.rotate(s.id) is None


def test_delete_and_mark_reauth() -> None:
    store, clock = make()
    s = store.create()
    clock.now += 5
    store.mark_reauth(s.id)
    got = store.get(s.id)
    assert got is not None and got.reauth_at == clock.now
    store.delete(s.id)
    store.delete(s.id)
    assert store.get(s.id) is None
    store.mark_reauth("nope")


def test_cap_evicts_oldest() -> None:
    store, clock = make(max_sessions=3)
    ids = []
    for _ in range(4):
        clock.now += 1
        ids.append(store.create().id)
    assert len(store) == 3
    assert store.get(ids[0]) is None
    assert all(store.get(i) is not None for i in ids[1:])


def test_sweep_removes_expired() -> None:
    store, clock = make()
    old = store.create()
    clock.now += 2000
    fresh = store.create()
    assert store.sweep() == 1
    assert store.get(old.id) is None
    assert store.get(fresh.id) is not None


def test_repr_hides_secrets() -> None:
    store, _ = make()
    s = store.create()
    for text in (repr(s), str(s), repr(store), str(store)):
        assert s.id not in text and s.csrf not in text


def test_threaded_creates_respect_cap() -> None:
    store, _ = make(max_sessions=10)
    threads = [
        threading.Thread(target=lambda: [store.create() for _ in range(20)]) for _ in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(store) == 10
