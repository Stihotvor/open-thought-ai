"""The real client of a request: address, scheme and host, trusted only from a trusted peer."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address
from typing import Any

Networks = Iterable[IPv4Network | IPv6Network]
Address = IPv4Address | IPv6Address


@dataclass(frozen=True)
class ClientInfo:
    ip: str
    scheme: str
    host: str


def _parse(text: str) -> Address | None:
    try:
        return ip_address(text.strip())
    except ValueError:
        return None


def _in(addr: Address, trusted: Networks) -> bool:
    return any(addr in net for net in trusted if net.version == addr.version)


def _scope_of(source: Any) -> Mapping[str, Any]:
    scope = getattr(source, "scope", source)
    return scope  # type: ignore[no-any-return]


def _header(scope: Mapping[str, Any], name: bytes) -> str:
    """The first value of a header, latin-1 decoded, or empty."""
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return ""


def _peer(scope: Mapping[str, Any]) -> str:
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


def _forwarded_ip(header: str, peer: Address, trusted: list[IPv4Network | IPv6Network]) -> str:
    """Right-most entry not in trusted. Bad entries are skipped. None left: the peer."""
    for part in reversed(header.split(",")):
        addr = _parse(part)
        if addr is not None and not _in(addr, trusted):
            return str(addr)
    return str(peer)


def client_info(source: Any, trusted: Networks) -> ClientInfo:
    """Request or ASGI scope in. X-Forwarded-* is read only when the TCP peer is trusted."""
    scope = _scope_of(source)
    nets = list(trusted)
    host = _header(scope, b"host")
    scheme = str(scope.get("scheme", "http"))
    if scheme not in ("http", "https"):
        scheme = "http"
    peer_text = _peer(scope)
    peer = _parse(peer_text)
    if peer is None or not _in(peer, nets):
        return ClientInfo(peer_text, scheme, host)
    proto = _header(scope, b"x-forwarded-proto").split(",")[0].strip().lower()
    fwd_host = _header(scope, b"x-forwarded-host").split(",")[0].strip()
    return ClientInfo(
        _forwarded_ip(_header(scope, b"x-forwarded-for"), peer, nets),
        proto if proto in ("http", "https") else scheme,
        fwd_host or host,
    )
