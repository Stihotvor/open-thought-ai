"""The fake MCP server of the tests, behind a bearer token."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

import uvicorn
from mcp_fakes import build_fake, free_port

SECRET = "Bearer t0k"


class Guarded:
    """Answers 401 without the secret."""

    def __init__(self) -> None:
        self.app = build_fake().streamable_http_app()

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[no-untyped-def]
        if (
            scope["type"] == "http"
            and dict(scope["headers"]).get(b"authorization") != SECRET.encode()
        ):
            await send({"type": "http.response.start", "status": 401, "headers": []})
            await send({"type": "http.response.body", "body": b"PRIVATE"})
            return
        await self.app(scope, receive, send)


@contextmanager
def serve_mcp() -> Iterator[str]:
    """The URL of a running server."""
    port = free_port()
    config = uvicorn.Config(
        Guarded(),
        host="127.0.0.1",
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=1,  # the server under test may still be connected
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
