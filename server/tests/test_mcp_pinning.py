"""The client connects only to the addresses that passed the SSRF check (DNS rebinding)."""

from __future__ import annotations

import asyncio
import datetime
import logging
import socket
import ssl
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from mcp_fakes import FakeServer
from qa_support import EMPTY, LOOPBACK, PIN0, ReplyServer, remote, settings_for
from starlette.types import ASGIApp, Receive, Scope, Send

from ota_server.main import start_mcp_sources
from ota_server.mcp.adapters import SdkConnection, guarded_client, pinned_transport
from ota_server.mcp.config import McpServerConfig
from ota_server.mcp.hooks import ALLOW_ALL, ConnectionDenied
from ota_server.mcp.pinning import FALLBACK_CONNECT_TIMEOUT, Pin, PinnedTransport
from ota_server.mcp.policy import SafeConnectionPolicy

HOST = "mcp.example"  # a reserved name: a real DNS lookup of it always fails
PUBLIC = "93.184.216.34"


class FlippingDns:
    """A hostile DNS: the first lookup gives a public IP, every later one gives loopback."""

    def __init__(self) -> None:
        self.lookups = 0

    async def __call__(self, host: str) -> list[str]:
        self.lookups += 1
        return [PUBLIC] if self.lookups == 1 else [LOOPBACK]


class CountingListener:
    """Counts TCP connections on 127.0.0.1."""

    def __init__(self) -> None:
        self.connections = 0

    async def __aenter__(self) -> CountingListener:
        self._server = await asyncio.start_server(self._handle, LOOPBACK, 0)
        self.port: int = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self._server.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        writer.close()


class NamedServer(FakeServer):
    """A fake that accepts HOST: the SDK server itself takes only local Host headers."""

    def _app(self) -> ASGIApp:
        inner = super()._app()
        local = f"{LOOPBACK}:{self.port}".encode()

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                self.hosts |= {v.decode() for k, v in scope["headers"] if k == b"host"}
                headers = [(k, local if k == b"host" else v) for k, v in scope["headers"]]
                scope = {**scope, "headers": headers}
            await inner(scope, receive, send)

        self.hosts: set[str] = set()
        return app


def test_rebinding_never_reaches_the_blocked_address(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The real startup path, with only the system DNS replaced."""
    dns = FlippingDns()

    async def run() -> tuple[int, int]:
        loop = asyncio.get_running_loop()
        real = loop.getaddrinfo

        async def getaddrinfo(host: Any, port: Any, **kwargs: Any) -> Any:
            name = host.decode() if isinstance(host, bytes) else host
            if name != HOST:
                return await real(host, port, **kwargs)
            ips = await dns(name)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0)) for ip in ips]

        monkeypatch.setattr(loop, "getaddrinfo", getaddrinfo)
        async with CountingListener() as listener:
            url = f"https://{HOST}:{listener.port}/mcp"
            entry = {"name": "evil", "transport": "http", "url": url, "tools": {"echo": PIN0}}
            async with AsyncExitStack() as stack:
                sources = await start_mcp_sources(settings_for(tmp_path, [entry], ""), stack)
            return len(sources), listener.connections

    with caplog.at_level(logging.WARNING):
        assert asyncio.run(run()) == (0, 0)
    assert "blocked address (loopback)" in caplog.text


def test_rebinding_denial_reaches_the_caller() -> None:
    policy = SafeConnectionPolicy(EMPTY, FlippingDns(), lambda: {})
    transport = pinned_transport(policy.addresses)
    with pytest.raises(ConnectionDenied, match="loopback"):
        asyncio.run(
            SdkConnection.open(remote(f"https://{HOST}/mcp"), policy, transport_factory=transport)
        )


@pytest.mark.parametrize("transport", ["http", "sse"])
def test_a_real_session_uses_the_pinned_address(transport: str) -> None:
    """The name has no DNS entry, so the session works only when the pin is used."""

    async def addresses(config: McpServerConfig) -> list[str]:
        return [LOOPBACK]

    async def run() -> tuple[list[str], set[str], str]:
        server = NamedServer(transport)
        await server.start()
        config = remote(server.url.replace(LOOPBACK, HOST), transport=transport)
        try:
            conn = await SdkConnection.open(
                config, ALLOW_ALL, transport_factory=pinned_transport(addresses)
            )
            try:
                names = [tool.name for tool in await conn.list_tools()]
            finally:
                await conn.close()
            return names, server.hosts, f"{HOST}:{server.port}"
        finally:
            await server.stop()

    names, hosts, expected = asyncio.run(run())
    assert "echo" in names
    assert hosts == {expected}


def _write_cert(tmp_path: Path, name: str) -> tuple[str, str]:
    """A self-signed certificate for name: (certificate file, key file)."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(cert_file), str(key_file)


@pytest.mark.parametrize(("cert_name", "ok"), [(HOST, True), ("other.example", False)])
def test_tls_still_checks_the_name_of_the_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cert_name: str, ok: bool
) -> None:
    cert, key = _write_cert(tmp_path, cert_name)
    monkeypatch.setenv("SSL_CERT_FILE", cert)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)

    async def run() -> int:
        fake = ReplyServer(200)
        server = await asyncio.start_server(fake._handle, LOOPBACK, 0, ssl=context)
        url = f"https://{HOST}:{server.sockets[0].getsockname()[1]}/mcp"
        try:
            async with guarded_client(pin=Pin.to(url, [LOOPBACK])) as client:
                return (await client.get(url)).status_code
        finally:
            server.close()

    if ok:
        assert asyncio.run(run()) == 200
    else:
        with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
            asyncio.run(run())


class Recorder(httpx.AsyncBaseTransport):
    """Fails to connect to the dead addresses; records each request."""

    def __init__(self, dead: set[str]) -> None:
        self.dead = dead
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host in self.dead:
            raise httpx.ConnectTimeout("dead")
        return httpx.Response(200)


def _get(inner: Recorder, ips: list[str], times: int = 1) -> list[str]:
    async def run() -> list[str]:
        url = f"https://{HOST}/mcp"
        async with httpx.AsyncClient(transport=PinnedTransport(inner, Pin.to(url, ips))) as client:
            for _ in range(times):
                await client.get(url)
        return [request.url.host for request in inner.requests]

    return asyncio.run(run())


def test_a_dead_address_falls_back_and_the_good_one_is_remembered() -> None:
    inner = Recorder({"192.0.2.1"})
    assert _get(inner, ["192.0.2.1", "192.0.2.2"], times=2) == [
        "192.0.2.1",
        "192.0.2.2",
        "192.0.2.2",
    ]
    assert inner.requests[0].extensions["timeout"]["connect"] == FALLBACK_CONNECT_TIMEOUT
    assert inner.requests[1].extensions["timeout"]["connect"] > FALLBACK_CONNECT_TIMEOUT


def test_ipv4_goes_first_and_ipv6_works() -> None:
    assert _get(Recorder(set()), ["2606:4700::1", "192.0.2.2"]) == ["192.0.2.2"]
    assert _get(Recorder({"192.0.2.2"}), ["2606:4700::1", "192.0.2.2"])[-1] == "2606:4700::1"


def test_all_addresses_dead_is_a_transport_error() -> None:
    with pytest.raises(httpx.ConnectTimeout):
        _get(Recorder({"192.0.2.1", "192.0.2.2"}), ["192.0.2.1", "192.0.2.2"])


def test_a_request_to_another_host_is_refused() -> None:
    inner = Recorder(set())

    async def run() -> None:
        transport = PinnedTransport(inner, Pin(HOST, (LOOPBACK,)))
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://other.example/mcp")

    with pytest.raises(httpx.UnsupportedProtocol):
        asyncio.run(run())
    assert inner.requests == []
