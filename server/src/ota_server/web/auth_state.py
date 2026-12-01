"""The admin login state of one app: stores, checker, audit and flags (decision rule 2)."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from ota_server.config import Settings
from ota_server.db import engine
from ota_server.db.settings import DbSettings

from .auth_audit import AuditWriter
from .auth_password import PasswordChecker
from .auth_sessions import SessionStore
from .auth_throttle import LoginThrottle

MAX_VERIFIES = 2  # argon2 uses much memory: at most two checks at the same time


@dataclass
class AuthState:
    checker: PasswordChecker
    sessions: SessionStore
    throttle: LoginThrottle
    audit: AuditWriter
    clock: Callable[[], float]
    verify_slots: threading.BoundedSemaphore
    cookie_secure: bool


def build_auth_state(settings: Settings, clock: Callable[[], float] = time.monotonic) -> AuthState:
    """Stores on one clock. The audit writer opens its own plain connection, not the web one."""
    db = DbSettings()  # type: ignore[call-arg]  # values come from the environment
    return AuthState(
        checker=PasswordChecker(settings.admin_password_hash),
        sessions=SessionStore(clock),
        throttle=LoginThrottle(clock),
        audit=AuditWriter(engine.connect, db),
        clock=clock,
        verify_slots=threading.BoundedSemaphore(MAX_VERIFIES),
        cookie_secure=settings.web_cookie_secure,
    )
