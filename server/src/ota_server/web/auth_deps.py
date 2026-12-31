"""Dependencies of the admin login: session, CSRF, Origin, recent auth (rules 5, 7, 10)."""

import hmac
import logging
import re
from urllib.parse import parse_qsl, quote, urlsplit

from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.responses import Response

from .auth_sessions import Session
from .auth_state import AuthState
from .client import ClientInfo, client_info

log = logging.getLogger(__name__)
MAX_FORM_BYTES = 4096
MAX_TOOLS_FORM_BYTES = 65536  # the form with one line per tool of an MCP server
# 2000 characters of system prompt: a Cyrillic letter is 6 bytes in a form, an emoji 12.
MAX_SETTINGS_FORM_BYTES = 32768
SESSION_COOKIE = "ota_session"
LOGIN_URL = "/login"
REAUTH_WINDOW_S = 300.0
# `next` can only be one of these exact paths. Anything else becomes "/".
NEXT_PATHS: tuple[str, ...] = ("/", "/mcp", "/tools", "/settings", "/history", "/device")
_UUID = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
MCP_SERVER_PATH = re.compile(f"/mcp/servers/{_UUID}")  # the one page with an id in its path
MCP_TOOLS_PATH = re.compile(f"/mcp/servers/{_UUID}/tools")


def auth_state(request: Request) -> AuthState:
    state: AuthState = request.app.state.auth
    return state


def request_client(request: Request) -> ClientInfo:
    """Address, scheme and host; forwarded values count only from a trusted proxy."""
    return client_info(request, getattr(request.app.state, "web_trusted_proxies", ()))


def client_ip(request: Request) -> str:
    """The client address: the TCP peer, or the forwarded one when the peer is trusted."""
    return request_client(request).ip


def _secure(state: AuthState, request: Request | None) -> bool:
    return state.cookie_secure or (
        request is not None and request_client(request).scheme == "https"
    )


def put_cookie(
    response: Response,
    state: AuthState,
    name: str,
    value: str,
    path: str,
    request: Request | None = None,
) -> None:
    response.set_cookie(
        name, value, path=path, httponly=True, samesite="strict", secure=_secure(state, request)
    )


def drop_cookie(
    response: Response, state: AuthState, name: str, path: str, request: Request | None = None
) -> None:
    response.delete_cookie(
        name, path=path, httponly=True, samesite="strict", secure=_secure(state, request)
    )


def clear_session_header(state: AuthState) -> str:
    response = Response()
    drop_cookie(response, state, SESSION_COOKIE, "/")
    return response.headers["set-cookie"]


def redirect_error(location: str, cookie: str | None = None) -> HTTPException:
    headers = {"Location": location}
    if cookie is not None:
        headers["Set-Cookie"] = cookie
    return HTTPException(status_code=303, detail="See other", headers=headers)


def require_session(request: Request) -> Session:
    """The live session, or 303 to /login with the stale cookie cleared."""
    state = auth_state(request)
    sid = request.cookies.get(SESSION_COOKIE)
    session = state.sessions.get(sid) if sid else None
    if session is None:
        raise redirect_error(LOGIN_URL, clear_session_header(state))
    request.state.session = session
    return session


def safe_next(value: str | None) -> str:
    if value is None:
        return "/"
    return value if value in NEXT_PATHS or MCP_SERVER_PATH.fullmatch(value) else "/"


def reauth_page(path: str) -> str:
    """The GET page of a write route: /device/token returns to /device, and so on."""
    if path in NEXT_PATHS:
        return path
    if server := MCP_SERVER_PATH.match(path):
        return server.group()
    return "/" + path.lstrip("/").split("/", 1)[0]


def recently_authed(request: Request, session: Session) -> bool:
    """A password check in the last 5 minutes."""
    return auth_state(request).clock() - session.reauth_at < REAUTH_WINDOW_S


def require_recent_auth(request: Request, session: Session = Depends(require_session)) -> Session:
    """For dangerous actions: a password check in the last 5 minutes, else 303 to /reauth."""
    if not recently_authed(request, session):
        target = quote(safe_next(reauth_page(request.url.path)), safe="")
        raise redirect_error(f"/reauth?next={target}")
    return session


def _netloc(url: str | None) -> str | None:
    if not url:
        return None
    return urlsplit(url).netloc.lower() or None


def origin_allowed(host: str | None, origin: str | None, referer: str | None) -> bool:
    """Origin, else the Referer host, must equal Host. Both absent: refuse."""
    if host is None:
        return False
    source = origin if origin is not None else referer
    return _netloc(source) == host.lower()


def origin_ok(request: Request) -> bool:
    headers = request.headers
    host = request_client(request).host or None
    return origin_allowed(host, headers.get("origin"), headers.get("referer"))


async def record(state: AuthState, event: str, ip: str, **detail: str | int) -> None:
    """Audit off the event loop: the writer does blocking database work."""
    await run_in_threadpool(state.audit.record, event, ip, detail)


async def record_failure(state: AuthState, event: str, ip: str, **detail: str | int) -> None:
    """Audit a failed attempt: a row of its own, or a log line and a place in the summary."""
    if state.failure_audits.admit(event, ip):
        await record(state, event, ip, **detail)
    else:
        log.info("audit event=%s ip=%s (rate limited)", event, ip)


async def write_failure_summaries(state: AuthState, everything: bool = False) -> None:
    """One row for each ended window that had more failures than rows. `everything`: all windows."""
    for summary in state.failure_audits.take(everything):
        count, ips = summary.detail["count"], summary.detail["ips"]
        log.warning("audit event=%s rate limited: count=%s ips=%s", summary.event, count, ips)
        await run_in_threadpool(state.audit.record, summary.event, summary.ip, summary.detail)


def csrf_matches(sent: object, expected: str) -> bool:
    if not isinstance(sent, str) or not expected:
        return False
    return hmac.compare_digest(sent.encode(), expected.encode())


async def reject(state: AuthState, ip: str) -> HTTPException:
    if state.csrf_audit_allowed():
        await record(state, "csrf_rejected", ip)
    else:
        log.info("audit event=csrf_rejected ip=%s (rate limited)", ip)
    return HTTPException(status_code=403, detail="Forbidden")


def form_limit(path: str) -> int:
    if path == "/settings":
        return MAX_SETTINGS_FORM_BYTES
    return MAX_TOOLS_FORM_BYTES if MCP_TOOLS_PATH.fullmatch(path) else MAX_FORM_BYTES


async def read_form(request: Request) -> FormData:
    """The urlencoded body as a form, capped per route (413 before any parsing)."""
    cached = getattr(request.state, "admin_form", None)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    limit = form_limit(request.url.path)
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail="Request too large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(status_code=413, detail="Request too large")
    pairs: list[tuple[str, str | UploadFile]] = [
        (k, v) for k, v in parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True)
    ]
    form = FormData(pairs)
    request.state.admin_form = form
    return form


async def require_csrf(request: Request, session: Session = Depends(require_session)) -> None:
    """Session routes: the per-session token in the form and a matching Origin."""
    form = await read_form(request)
    if origin_ok(request) and csrf_matches(form.get("csrf"), session.csrf):
        return
    raise await reject(auth_state(request), client_ip(request))
