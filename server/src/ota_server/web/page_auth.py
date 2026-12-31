"""Login, logout and re-auth routes (decision rules 7, 8, 10, 11)."""

import logging
import secrets

from fastapi import APIRouter, Depends, Query, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData
from starlette.responses import RedirectResponse, Response

from .auth_deps import (
    LOGIN_URL,
    SESSION_COOKIE,
    auth_state,
    client_ip,
    csrf_matches,
    drop_cookie,
    origin_ok,
    put_cookie,
    read_form,
    record,
    record_failure,
    reject,
    require_csrf,
    require_session,
    safe_next,
)
from .auth_sessions import Session
from .auth_state import MAX_VERIFIES, MAX_WAITERS, AuthState
from .auth_throttle import GLOBAL_LOCK, IP_LOCK
from .page_data import render
from .unlock import consume_unlock

public_router = APIRouter()
session_router = APIRouter()

log = logging.getLogger(__name__)

LOGIN_CSRF_COOKIE = "ota_login_csrf"
MAX_PASSWORD = 1024
# The login error text shown to the user, not a credential.
BAD_PASSWORD = "Invalid password"  # nosec B105
LOCKED = "Too many attempts. Try again later."


def _verify(state: AuthState, password: str) -> bool:
    with state.verify_slots:
        return state.checker.verify(password)


async def _break_glass(state: AuthState, ip: str) -> None:
    """Only while a lock holds: a valid unlock file clears all throttle state (decision D6)."""
    if state.throttle.is_locked(ip) and consume_unlock():
        state.throttle.clear()
        try:
            await record(state, "admin_unlocked", ip)
        except Exception as exc:  # a failed audit must not block the unlock
            log.warning("audit event=admin_unlocked not written (%s)", type(exc).__name__)


async def attempt(state: AuthState, ip: str, password: str) -> tuple[str, int]:
    """Rule 8: reserve an attempt, verify (threadpool, bounded), re-check the lock, decide.

    Returns ("locked", seconds), ("ok", 0) or ("bad", 0). A lock made while the verify ran
    (by concurrent failures) refuses even a matching password."""
    if state.verify_waiting >= MAX_VERIFIES + MAX_WAITERS:
        return "locked", 1
    await _break_glass(state, ip)
    wait = state.throttle.begin(ip)
    if wait > 0:
        return "locked", wait
    state.verify_waiting += 1
    reserved = True
    try:
        matched = await run_in_threadpool(_verify, state, password)
        wait = state.throttle.check(ip)
        if wait > 0:
            return "locked", wait
        if matched:
            reserved = False
            state.throttle.record_success(ip)
            return "ok", 0
        reserved = False  # note_failure books the failure and ends the reservation
        return "bad", 0
    finally:
        state.verify_waiting -= 1
        if reserved:
            state.throttle.release(ip)


async def note_failure(state: AuthState, ip: str, event: str) -> None:
    lock = state.throttle.record_failure(ip)
    await record_failure(state, event, ip, reason="bad_password")
    if lock == "global_lock":  # at most one per GLOBAL_LOCK, so it needs no limit
        await record(state, "lockout", ip, reason=lock, locked_for=int(GLOBAL_LOCK))
    elif lock == "ip_lock":
        await record_failure(state, "lockout", ip, reason=lock, locked_for=int(IP_LOCK))


def password_of(form: FormData) -> str:
    value = form.get("password")
    return value if isinstance(value, str) and len(value) <= MAX_PASSWORD else ""


def _with_retry(response: Response, wait: int) -> Response:
    if wait > 0:
        response.headers["Retry-After"] = str(wait)
    return response


def _login_page(
    request: Request, state: AuthState, status: int = 200, message: str = "", wait: int = 0
) -> Response:
    """The form with a fresh double-submit token, in the page and in a cookie."""
    token = secrets.token_urlsafe(32)
    response = render(request, "login.html", "Log in", status, login_token=token, message=message)
    put_cookie(response, state, LOGIN_CSRF_COOKIE, token, LOGIN_URL, request)
    return _with_retry(response, wait)


def _signed_in(request: Request, state: AuthState, session: Session, target: str) -> Response:
    """303 with the new session cookie. The login token cookie is dropped."""
    response = RedirectResponse(target, status_code=303)
    put_cookie(response, state, SESSION_COOKIE, session.id, "/", request)
    drop_cookie(response, state, LOGIN_CSRF_COOKIE, LOGIN_URL, request)
    return response


@public_router.get("/login")
def login_form(request: Request) -> Response:
    return _login_page(request, auth_state(request))


@public_router.post("/login")
async def login_submit(request: Request) -> Response:
    state, ip = auth_state(request), client_ip(request)
    form = await read_form(request)
    expected = request.cookies.get(LOGIN_CSRF_COOKIE, "")
    if not (origin_ok(request) and csrf_matches(form.get("csrf"), expected)):
        raise await reject(state, ip)
    outcome, wait = await attempt(state, ip, password_of(form))
    if outcome == "locked":
        return _login_page(request, state, 429, LOCKED, wait)
    if outcome == "bad":
        await note_failure(state, ip, "login_failed")
        return _login_page(request, state, 401, BAD_PASSWORD)
    await record(state, "login_ok", ip)
    old = request.cookies.get(SESSION_COOKIE)
    if old:
        state.sessions.delete(old)
    return _signed_in(request, state, state.sessions.create(), "/")


def _logged_out(request: Request, state: AuthState) -> Response:
    response = RedirectResponse(LOGIN_URL, status_code=303)
    drop_cookie(response, state, SESSION_COOKIE, "/", request)
    return response


@session_router.post("/logout", dependencies=[Depends(require_csrf)])
async def logout(request: Request, session: Session = Depends(require_session)) -> Response:
    state = auth_state(request)
    state.sessions.delete(session.id)
    await record(state, "logout", client_ip(request))
    return _logged_out(request, state)


def _reauth_page(
    request: Request, target: str, status: int = 200, message: str = "", wait: int = 0
) -> Response:
    response = render(
        request, "reauth.html", "Confirm password", status, next_path=target, message=message
    )
    return _with_retry(response, wait)


def _next_of(form: FormData) -> str:
    value = form.get("next")
    return safe_next(value if isinstance(value, str) else None)


@session_router.get("/reauth")
def reauth_form(request: Request, target: str | None = Query(None, alias="next")) -> Response:
    return _reauth_page(request, safe_next(target))


@session_router.post("/reauth", dependencies=[Depends(require_csrf)])
async def reauth_submit(request: Request, session: Session = Depends(require_session)) -> Response:
    state, ip = auth_state(request), client_ip(request)
    form = await read_form(request)
    target = _next_of(form)
    outcome, wait = await attempt(state, ip, password_of(form))
    if outcome == "locked":
        return _reauth_page(request, target, 429, message=LOCKED, wait=wait)
    if outcome == "bad":
        await note_failure(state, ip, "reauth_failed")
        return _reauth_page(request, target, 401, message=BAD_PASSWORD)
    fresh = state.sessions.rotate(session.id)
    if fresh is None:
        return _logged_out(request, state)
    state.sessions.mark_reauth(fresh.id)
    await record(state, "reauth_ok", ip)
    return _signed_in(request, state, fresh, target)
