"""SafeConnectionPolicy (D2): scheme rule, SSRF host check and secret headers.

It keeps no state, so every connect and reconnect re-runs the check (F2). Each denial logs
one WARNING with the server, the host and the reason, never a header value (T12).
"""

import logging
import os
from collections.abc import Callable, Mapping
from typing import NoReturn
from urllib.parse import urlsplit

from ota_server.mcp.config import McpServerConfig
from ota_server.mcp.hooks import ConnectionDenied
from ota_server.mcp.ssrf import HostBlocked, Resolver, check_url, default_resolver, vetted_ips

log = logging.getLogger(__name__)

Environ = Callable[[], Mapping[str, str]]  # read on each connect, so a rotated secret applies


class SafeConnectionPolicy:
    """A ConnectionPolicy for external MCP servers (T5, T6, T9)."""

    def __init__(
        self,
        allowed_hosts: frozenset[str],
        resolver: Resolver = default_resolver,
        environ: Environ = lambda: os.environ,
    ) -> None:
        self._allowed = allowed_hosts
        self._resolver = resolver
        self._environ = environ

    async def before_connect(self, config: McpServerConfig) -> dict[str, str]:
        """Check the connection and return its secret headers.

        Raise ConnectionDenied (logged) on denial.
        """
        if config.transport == "stdio":
            return {}
        host = _host(config)
        reason = await check_url(config.url, self._allowed, self._resolver)
        if reason is not None:
            self._deny(config, host, reason)
        return self._headers(config, host, self._environ())

    async def addresses(self, config: McpServerConfig) -> list[str] | None:
        """The checked IPs the client must connect to, or None for an allowlisted host.

        Raise ConnectionDenied (logged) when the host now has a blocked address.
        """
        host = _host(config)
        try:
            return await vetted_ips(host, self._allowed, self._resolver)
        except HostBlocked as exc:
            self._deny(config, host, str(exc))

    def _headers(
        self, config: McpServerConfig, host: str, environ: Mapping[str, str]
    ) -> dict[str, str]:
        headers: dict[str, str] = {}
        for header, var in config.headers.items():
            value = environ.get(var)
            if not value:
                self._deny(config, host, f"missing variable {var}")
            headers[header] = value
        return headers

    @staticmethod
    def _deny(config: McpServerConfig, host: str, reason: str) -> NoReturn:
        log.warning("mcp %s: connection denied (host %s): %s", config.name, host, reason)
        raise ConnectionDenied(reason)


def _host(config: McpServerConfig) -> str:
    return (urlsplit(config.url).hostname or "").lower()
