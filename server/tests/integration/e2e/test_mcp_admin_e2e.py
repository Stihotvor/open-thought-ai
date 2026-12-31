"""An MCP server from the web page to a voice turn: add, check, allow, restart, use, remove."""

import re
import threading
from collections.abc import Iterator

import pytest
import uvicorn
from mcp_fakes import build_fake, free_port
from sqlalchemy import text

from ota_server.db.engine import connect

from .fake_models import FakeModels, ToolRequest
from .stack import Browser, Stack

OFFERED = re.compile(r'name="allow" value="((\w+):sha256:[0-9a-f]{64})"')


class Guarded:
    """The fake MCP server behind a bearer token."""

    def __init__(self) -> None:
        self.app = build_fake().streamable_http_app()

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[no-untyped-def]
        if (
            scope["type"] == "http"
            and dict(scope["headers"]).get(b"authorization") != b"Bearer t0k"
        ):
            await send({"type": "http.response.start", "status": 401, "headers": []})
            await send({"type": "http.response.body", "body": b"PRIVATE"})
            return
        await self.app(scope, receive, send)


@pytest.fixture
def mcp_url() -> Iterator[str]:
    port = free_port()
    config = uvicorn.Config(Guarded(), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def add(browser: Browser, url: str) -> str:
    """Add the server; returns the path of its page."""
    fields = {"transport": "http", "timeout_s": "10", "headers": "Authorization: MCP_SECRET_HOME"}
    response = browser.submit("/mcp", "/mcp/servers", name="home", url=url, **fields)
    assert response.status_code == 303, response.text
    return str(response.headers["location"])


def test_add_allow_use_and_remove(stack: Stack, models: FakeModels, mcp_url: str) -> None:
    stack.env.update(OTA_MCP_ALLOWED_HOSTS="127.0.0.1", MCP_SECRET_HOME="Bearer t0k")
    stack.start()
    with stack.browser() as browser:
        browser.login()
        page = add(browser, mcp_url)
        offered = {name: value for value, name in OFFERED.findall(
            browser.submit(page, f"{page}/check").text
        )}  # fmt: skip
        assert set(offered) == {"echo", "hidden"}
        saved = browser.submit(page, f"{page}/tools", allow=offered["echo"], no_confirm="echo")
        assert saved.status_code == 303
        assert "Restart needed" in browser.client.get(page).text

    stack.restart()
    with stack.browser() as browser:
        browser.login()
        shown = browser.client.get("/mcp").text
        assert "<td>connected</td>" in shown and "Restart needed" not in shown
    models.replies.extend([ToolRequest("home__echo", {"text": "lights on"}), "The lights are on."])
    with stack.device() as device:
        assert device.ask().end["reason"] == "done"
    names = [tool["function"]["name"] for tool in models.chats[0]["tools"]]
    assert "home__echo" in names and "home__hidden" not in names
    assert "lights on" in models.chats[1]["messages"][-1]["content"]

    with stack.browser() as browser:
        browser.login()
        assert browser.submit(page, f"{page}/delete").status_code == 303
        assert "Restart needed" in browser.client.get("/mcp").text
    stack.restart()
    with stack.browser() as browser:
        browser.login()
        assert "No MCP servers configured" in browser.client.get("/mcp").text
    with connect(stack.instance.app) as conn:
        events = conn.execute(text("SELECT event FROM admin_audit ORDER BY id")).scalars().all()
    assert [e for e in events if e.startswith("mcp_")] == [
        "mcp_server_added",
        "mcp_tools_changed",
        "mcp_server_deleted",
    ]
    assert mcp_url not in stack.log() and "t0k" not in stack.log()


def test_an_address_that_is_not_allowed_and_a_wrong_secret(stack: Stack, mcp_url: str) -> None:
    stack.start()
    with stack.browser() as browser:
        browser.login()
        fields = {"name": "home", "transport": "http", "timeout_s": "10", "headers": ""}
        refused = browser.submit(
            "/mcp", "/mcp/servers", url=mcp_url.replace("http:", "https:"), **fields
        )
        assert refused.status_code == 422 and "blocked address (loopback)" in refused.text
    stack.env.update(OTA_MCP_ALLOWED_HOSTS="127.0.0.1", MCP_SECRET_HOME="Bearer wrong")
    stack.restart()
    with stack.browser() as browser:
        browser.login()
        page = add(browser, mcp_url)
        answer = browser.submit(page, f"{page}/check").text
        assert "cannot list the tools" in answer and "PRIVATE" not in answer
