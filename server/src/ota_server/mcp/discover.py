"""One short connection to list the tools of a saved server, so the admin can allow them.

It uses the same connection policy as the hub (address check, secret headers) and calls no tool.
"""

import asyncio

from ota_server.mcp import registry
from ota_server.mcp.adapters import RedirectBlocked
from ota_server.mcp.config import McpServerConfig
from ota_server.mcp.connect import checked_connect
from ota_server.mcp.hooks import ConnectionDenied
from ota_server.mcp.policy import SafeConnectionPolicy
from ota_server.mcp.port import RawTool


class DiscoverError(Exception):
    """The list failed. The message is safe to show: it never holds text of the server."""


async def discover_tools(
    config: McpServerConfig,
    policy: SafeConnectionPolicy,
    connect: registry.Connect | None = None,
) -> list[RawTool]:
    connect = connect or checked_connect(policy)
    conn = None
    try:
        async with asyncio.timeout(registry.CONNECT_TIMEOUT):
            conn = await connect(config, policy)
            return await conn.list_tools()
    except ConnectionDenied as exc:
        raise DiscoverError(f"connection refused by the server rules: {exc}") from None
    except TimeoutError:
        raise DiscoverError(f"no answer within {registry.CONNECT_TIMEOUT:g} seconds") from None
    except RedirectBlocked:
        raise DiscoverError("the server answered with a redirect, which is not allowed") from None
    except Exception as exc:
        raise DiscoverError(f"cannot list the tools ({type(exc).__name__})") from None
    finally:
        if conn is not None:
            await conn.close()
