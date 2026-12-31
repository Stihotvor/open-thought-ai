"""An httpx transport that connects only to addresses that passed the SSRF check.

Without it, httpx resolves the host again after the check, and a hostile DNS server can answer
with a blocked address the second time (DNS rebinding). The Host header and the TLS name stay
the original host, so virtual hosts and certificates work as before.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

# Seconds to wait for one address when there is another one to try. The whole start or
# reconnect has 5 s, so one dead address must not use all of it.
FALLBACK_CONNECT_TIMEOUT = 1.5


@dataclass(frozen=True)
class Pin:
    """The host of a server and the checked IPs for it."""

    host: str
    ips: tuple[str, ...]

    @classmethod
    def to(cls, url: str, ips: list[str]) -> Pin:
        """IPv4 first: many containers have no IPv6 route, and we do not race the addresses."""
        return cls(httpx.URL(url).host, tuple(sorted(ips, key=lambda ip: ":" in ip)))


class PinnedTransport(httpx.AsyncBaseTransport):
    """Sends each request to one of pin.ips. Remembers the address that worked."""

    def __init__(self, inner: httpx.AsyncBaseTransport, pin: Pin) -> None:
        self._inner = inner
        self._host = pin.host
        self._ips = list(pin.ips)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != self._host:
            raise httpx.UnsupportedProtocol("request to a host without a pinned address")
        ips = list(self._ips)
        for ip in ips[:-1]:
            try:
                response = await self._inner.handle_async_request(self._to(request, ip, True))
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue  # nothing was sent yet, so the next address gets the same request
            self._prefer(ip)
            return response
        response = await self._inner.handle_async_request(self._to(request, ips[-1], False))
        self._prefer(ips[-1])
        return response

    def _prefer(self, ip: str) -> None:
        self._ips.sort(key=lambda other: other != ip)

    def _to(self, request: httpx.Request, ip: str, more: bool) -> httpx.Request:
        extensions = dict(request.extensions)
        if ip != self._host:
            extensions["sni_hostname"] = request.url.raw_host.decode("ascii")
        if more:
            timeout = dict(extensions.get("timeout", {}))
            limit = timeout.get("connect")
            timeout["connect"] = min(limit or FALLBACK_CONNECT_TIMEOUT, FALLBACK_CONNECT_TIMEOUT)
            extensions["timeout"] = timeout
        return httpx.Request(
            request.method,
            request.url.copy_with(host=ip),
            headers=request.headers,  # keeps the original Host header
            stream=request.stream,
            extensions=extensions,
        )

    async def aclose(self) -> None:
        await self._inner.aclose()
