"""The address rules for external MCP servers (D1). Every caller uses these, so there is one
set of rules: the config file, the connection policy and any form that saves a server.

parse_url checks the text of a URL and needs no network. check_url adds the scheme rule and
the DNS and IP check, and returns None or a short deny reason. vetted_ips returns the checked
addresses, so the client can connect to exactly those. Nothing here logs. Stdlib only.
"""

import asyncio
import ipaddress
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import SplitResult, urlsplit

Resolver = Callable[[str], Awaitable[list[str]]]

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_BLOCKED_CLASSES: tuple[str, ...] = (
    "loopback",
    "link_local",
    "unspecified",
    "multicast",
    "private",
)

DNS_TIMEOUT = 3.0
NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
# The only IPv6 range with public hosts. ipaddress calls some addresses outside it global, such
# as the IPv4-compatible ::127.0.0.1 and the old site-local fec0::/10.
GLOBAL_UNICAST = ipaddress.IPv6Network("2000::/3")
# Cloud metadata services on a public address (Azure). The others are link-local or private.
METADATA = frozenset({ipaddress.IPv4Address("168.63.129.16")})


class HostBlocked(Exception):
    """A host may not be contacted. The message is the short deny reason."""


def parse_url(url: Any) -> SplitResult:
    """Check the text of an http or sse server URL and return its parts.

    Raise ValueError with a message that never holds the URL, so it is safe to show.
    """
    if not isinstance(url, str):
        raise ValueError("url is required for http and sse")
    # urlsplit drops some of these characters, so the check would see another URL.
    if "\\" in url or not url.isprintable() or url != url.strip():
        raise ValueError("url must not hold control characters, backslashes or outer spaces")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ValueError("url is not valid") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("url must be http or https with a host")
    if " " in parts.netloc:
        raise ValueError("url host is not valid")
    if parts.username is not None or parts.password is not None:
        raise ValueError("url must not hold user info")
    if parts.query:
        raise ValueError("url must not hold a query string")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("url port is not valid") from exc
    if port == 0:
        raise ValueError("url port is not valid")
    return parts


async def default_resolver(host: str) -> list[str]:
    """Resolve host with the event loop and return the unique IP strings.

    A lookup slower than DNS_TIMEOUT raises TimeoutError, which check_host treats as a
    DNS failure (deny).
    """
    async with asyncio.timeout(DNS_TIMEOUT):
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def _parse_ip(text: str) -> IpAddress | None:
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def _unwrap(ip: IpAddress) -> IpAddress:
    """Return the IPv4 address embedded by IPv4-mapped, NAT64 (64:ff9b::/96) or 6to4."""
    if not isinstance(ip, ipaddress.IPv6Address):
        return ip
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip in NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip.sixtofour is not None:
        return ip.sixtofour
    return ip


def _blocked_class(ip: IpAddress) -> str | None:
    ip = _unwrap(ip)
    for name in _BLOCKED_CLASSES:
        if getattr(ip, f"is_{name}"):
            return name.replace("_", "-")
    if ip in METADATA:
        return "metadata"
    if not ip.is_global or (ip.version == 6 and ip not in GLOBAL_UNICAST):
        return "non-global"
    return None


async def _resolve(host: str, resolver: Resolver) -> list[IpAddress] | None:
    try:
        texts = await resolver(host)
    except Exception:
        return None
    ips = [_parse_ip(t) for t in texts]
    if not ips or any(ip is None for ip in ips):
        return None
    return [ip for ip in ips if ip is not None]


def plain_http_allowed(host: str, allowed_hosts: frozenset[str]) -> bool:
    """Return True if plain http may reach host: a loopback literal or an allowlisted host."""
    host = host.lower()
    if host in allowed_hosts:
        return True
    literal = _parse_ip(host)
    return literal is not None and literal.is_loopback


async def vetted_ips(
    host: str, allowed_hosts: frozenset[str], resolver: Resolver = default_resolver
) -> list[str] | None:
    """Return the checked IPs of host, or None for an allowlisted host, which has no IP check.

    Raise HostBlocked when any address of host is not allowed.
    """
    host = host.lower()
    if host in allowed_hosts:
        return None
    literal = _parse_ip(host)
    if literal is not None:
        ips = [literal]
    elif "." not in host:
        raise HostBlocked("single-label host")
    else:
        resolved = await _resolve(host, resolver)
        if resolved is None:
            raise HostBlocked("dns failure")
        ips = resolved
    for ip in ips:
        cls = _blocked_class(ip)
        if cls is not None:
            raise HostBlocked(f"blocked address ({cls})")
    return [str(ip) for ip in ips]


async def check_host(
    host: str, allowed_hosts: frozenset[str], resolver: Resolver = default_resolver
) -> str | None:
    """Return None if host is allowed, otherwise a short deny reason."""
    try:
        await vetted_ips(host, allowed_hosts, resolver)
    except HostBlocked as exc:
        return str(exc)
    return None


async def check_url(
    url: Any, allowed_hosts: frozenset[str], resolver: Resolver = default_resolver
) -> str | None:
    """Return None if a server at url may be contacted, otherwise a short deny reason."""
    try:
        parts = parse_url(url)
    except ValueError as exc:
        return str(exc)
    host = parts.hostname or ""
    if parts.scheme != "https" and not plain_http_allowed(host, allowed_hosts):
        return "http needs https"
    return await check_host(host, allowed_hosts, resolver)
