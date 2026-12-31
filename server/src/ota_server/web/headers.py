"""Security headers on every web-path response, also 404 and 500 (decision rule 6)."""

import logging

from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger(__name__)

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    # Not no-referrer: a browser then posts every form with "Origin: null", which origin_ok refuses.
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}
FLASHER_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
FLASHER_PATH = "/flasher"
WEB_PREFIXES = (
    "/mcp",
    "/tools",
    "/settings",
    "/history",
    "/static",
    "/login",
    "/logout",
    "/reauth",
    "/flasher",
    "/firmware",
    "/device",
)


def is_web_path(path: str) -> bool:
    return path == "/" or path.startswith(WEB_PREFIXES)


def is_flasher(scope: Scope) -> bool:
    return bool(scope["path"] == FLASHER_PATH)


class SecurityHeadersMiddleware:
    """Pure ASGI, so it can also answer a route that raises. Non-web paths pass untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_web_path(scope["path"]):
            await self.app(scope, receive, send)
            return
        started = False
        fixed = (
            {**HEADERS, "Content-Security-Policy": FLASHER_CSP} if is_flasher(scope) else HEADERS
        )

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                for name, value in fixed.items():
                    headers[name] = value
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.error("web request failed: %s", type(exc).__name__)  # class name only
            if started:
                raise
            await PlainTextResponse("Internal Server Error", 500)(scope, receive, send_with_headers)
