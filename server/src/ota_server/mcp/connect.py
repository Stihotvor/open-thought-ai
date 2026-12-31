"""The one way to open a real MCP connection: only to the addresses that the policy checked."""

from functools import partial

from ota_server.mcp.adapters import SdkConnection, pinned_transport
from ota_server.mcp.policy import SafeConnectionPolicy
from ota_server.mcp.registry import Connect


def checked_connect(policy: SafeConnectionPolicy) -> Connect:
    """A name that changes its IP after the check cannot move the connection (DNS rebinding)."""
    return partial(SdkConnection.open, transport_factory=pinned_transport(policy.addresses))
