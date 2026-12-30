"""Tools: the device's own, with and without a spoken yes, and an MCP server."""

import json
import sys

import pytest
from mcp_fakes import STDIO_SCRIPT
from mcp_qa_support import KNOWN_PINS

from .fake_device import Device, Reply
from .fake_models import FakeModels, ToolRequest
from .stack import Stack

SET_VOLUME = ToolRequest("device__set_volume", {"level": 30})


def ask_for_confirm(device: Device, models: FakeModels) -> Reply:
    """A turn in which the model wants a tool that needs a yes."""
    models.heard.append("Volume thirty.")
    models.replies.append(SET_VOLUME)
    reply = device.listen(device.speak(), until=("confirm.request", "error"))
    assert reply.end["type"] == "confirm.request", reply.end
    assert reply.end["tool"] == "device__set_volume"
    assert reply.flow[-3:] == ["reply.end", "confirm", "confirm.request"]
    assert "set_volume with level 30" in models.spoken_text()
    assert device.tool_calls == []  # nothing runs before the answer
    return reply


def test_a_tool_runs_after_a_spoken_yes(server: Stack, models: FakeModels) -> None:
    with server.device() as device:
        ask_for_confirm(device, models)
        models.heard.append("Yes.")
        reply = device.ask()
        assert reply.end["reason"] == "done"
        assert device.tool_calls == [("set_volume", {"level": 30})]
    assert models.spoken[-1]["input"] == "Done."
    assert len(models.chats) == 1  # the answer turn asks no model


def test_a_tool_does_not_run_after_another_answer(server: Stack, models: FakeModels) -> None:
    with server.device() as device:
        ask_for_confirm(device, models)
        models.heard.append("Better not.")
        assert device.ask().end["reason"] == "done"
        assert device.tool_calls == []
        assert models.spoken[-1]["input"] == "Cancelled."
        models.heard.append("Yes.")  # a late yes is a normal turn
        device.ask()
        assert device.tool_calls == []


def test_a_tool_result_reaches_the_model(server: Stack, models: FakeModels) -> None:
    models.replies.extend([ToolRequest("device__get_status", {}), "The signal is good."])
    with server.device() as device:
        device.on_tool = lambda _name, _args: {"rssi": -48}
        assert device.ask().end["reason"] == "done"
        assert device.tool_calls == [("get_status", {})]
    result = models.chats[1]["messages"][-1]
    assert (result["role"], result["tool_call_id"]) == ("tool", "call-1")
    assert "-48" in result["content"]
    assert models.spoken_text() == "The signal is good."


@pytest.fixture
def mcp_server(stack: Stack) -> Stack:
    """The running stack with one MCP server; its echo tool needs no yes."""
    entry = {
        "name": "home",
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(STDIO_SCRIPT)],
        "tools": {"echo": KNOWN_PINS["echo"]},
        "no_confirm": ["echo"],
    }
    servers = stack.folder / "servers.json"
    servers.write_text(json.dumps([entry]))
    stack.env["OTA_MCP_SERVERS_FILE"] = str(servers)
    stack.start()
    return stack


def test_an_mcp_tool(mcp_server: Stack, models: FakeModels) -> None:
    models.replies.extend([ToolRequest("home__echo", {"text": "lights on"}), "The lights are on."])
    with mcp_server.device() as device:
        assert device.ask().end["reason"] == "done"
        assert device.tool_calls == []
    offered = [tool["function"]["name"] for tool in models.chats[0]["tools"]]
    assert "home__echo" in offered
    assert "home__pid" not in offered  # not pinned by the owner
    assert "lights on" in models.chats[1]["messages"][-1]["content"]
    with mcp_server.browser() as browser:
        browser.login()
        assert "echo" in browser.client.get("/tools").text


def test_the_next_turn_shows_the_model_its_tool_call(server: Stack, models: FakeModels) -> None:
    """Issue #145: without the call in the history, a model claims the work and calls nothing."""
    models.replies.extend([ToolRequest("device__get_status", {}), "All good.", "Hi."])
    with server.device() as device:
        device.on_tool = lambda _name, _args: {"note": "PRIVATE"}
        device.ask()
        device.ask()
    past = models.chats[2]["messages"][1:-1]
    assert [m["role"] for m in past] == ["user", "assistant", "tool", "assistant"]
    assert past[1]["tool_calls"][0]["function"]["name"] == "device__get_status"
    assert past[2]["content"] == "ok"  # the tool's own text is for one turn only
