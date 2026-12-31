"""The admin login state of one app: stores, checker, audit and flags (decision rule 2)."""

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from ota_server.config import Settings
from ota_server.db import engine
from ota_server.db.settings import DbSettings

from .audit_limit import FailureAuditLimiter
from .auth_audit import AuditWriter
from .auth_password import PasswordChecker
from .auth_sessions import SessionStore
from .auth_throttle import LoginThrottle

MAX_WAITERS = 8  # more requests than this waiting for a verify slot get 429 at once
CSRF_AUDITS_PER_MINUTE = 10
MAX_VERIFIES = 2  # argon2 uses much memory: at most two checks at the same time


@dataclass
class AuthState:
    checker: PasswordChecker
    sessions: SessionStore
    throttle: LoginThrottle
    audit: AuditWriter
    failure_audits: FailureAuditLimiter
    clock: Callable[[], float]
    verify_slots: threading.BoundedSemaphore
    cookie_secure: bool
    verify_waiting: int = 0  # verifies running or queued; touched on the event loop only
    csrf_audit_times: deque[float] = field(default_factory=deque)

    def csrf_audit_allowed(self) -> bool:
        """At most CSRF_AUDITS_PER_MINUTE csrf_rejected audit rows per process."""
        now = self.clock()
        while self.csrf_audit_times and now - self.csrf_audit_times[0] >= 60.0:
            self.csrf_audit_times.popleft()
        if len(self.csrf_audit_times) >= CSRF_AUDITS_PER_MINUTE:
            return False
        self.csrf_audit_times.append(now)
        return True


def build_auth_state(settings: Settings, clock: Callable[[], float] = time.monotonic) -> AuthState:
    """Stores on one clock. The audit writer opens its own plain connection, not the web one."""
    db = DbSettings()  # type: ignore[call-arg]  # values come from the environment
    return AuthState(
        checker=PasswordChecker(settings.admin_password_hash),
        sessions=SessionStore(clock),
        throttle=LoginThrottle(clock, settings.web_login_global_limit),
        audit=AuditWriter(engine.connect, db),
        failure_audits=FailureAuditLimiter(clock),
        clock=clock,
        verify_slots=threading.BoundedSemaphore(MAX_VERIFIES),
        cookie_secure=settings.web_cookie_secure,
    )
