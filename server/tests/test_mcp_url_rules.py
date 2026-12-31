"""The shared URL rules: parse_url and check_url (used by the file, the policy and web forms)."""

import asyncio

import pytest
from qa_support import EMPTY, FakeResolver

from ota_server.mcp.ssrf import check_url, parse_url

PUBLIC = "93.184.216.34"
LAN = frozenset({"n8n", "192.168.1.50", "n8n.lan", "host.docker.internal", "127.0.0.1"})


def _check(url: object, allowed: frozenset[str] = EMPTY, ips: tuple[str, ...] = (PUBLIC,)) -> str:
    resolver = FakeResolver({"t.example.org": list(ips)})
    return asyncio.run(check_url(url, allowed, resolver)) or ""


@pytest.mark.parametrize(
    ("url", "message"),
    [
        (None, "required"),
        ("ftp://t.example.org/", "http or https"),
        ("https:///mcp", "http or https"),
        ("https://[::1/mcp", "not valid"),
        ("https://user:hunter2@t.example.org/mcp", "user info"),
        ("https://t.example.org/mcp?token=hunter2", "query"),
        ("https://t.example.org:99999/mcp", "port"),
        ("https://t.example.org:0/mcp", "port"),
        ("https://t.example.org:hunter2/mcp", "port"),
        (" https://t.example.org/mcp", "outer spaces"),
        ("https://t.exam\tple.org/mcp", "control"),
        ("https://t.exam ple.org/mcp", "host"),
        ("https://t.example.org/mcp\r\nX-Evil: hunter2", "control"),
        ("https://t.example.org\\@10.0.0.1/mcp", "backslashes"),
        ("https://t.example.org/\u202emcp", "control"),
    ],
)
def test_bad_url_text_is_refused_without_showing_it(url: object, message: str) -> None:
    with pytest.raises(ValueError, match=message) as caught:
        parse_url(url)
    assert "hunter2" not in str(caught.value) and "example.org" not in str(caught.value)
    assert _check(url) == str(caught.value)


@pytest.mark.parametrize(
    ("ip", "reason"),
    [
        ("168.63.129.16", "metadata"),
        ("::ffff:168.63.129.16", "metadata"),
        ("fd00:ec2::254", "private"),
        ("::7f00:1", "non-global"),  # IPv4-compatible 127.0.0.1
        ("::a00:1", "non-global"),  # IPv4-compatible 10.0.0.1
        ("fec0::1", "non-global"),  # old site-local
        ("4000::1", "non-global"),
    ],
)
def test_newly_blocked_addresses(ip: str, reason: str) -> None:
    assert _check("https://t.example.org/mcp", ips=(ip,)) == f"blocked address ({reason})"
    literal = f"[{ip}]" if ":" in ip else ip
    assert _check(f"https://{literal}/mcp") == f"blocked address ({reason})"


def test_public_http_needs_https() -> None:
    assert _check("http://t.example.org/mcp") == "http needs https"


@pytest.mark.parametrize("ip", [PUBLIC, "2606:4700::1", "64:ff9b::5db8:d822"])
def test_public_https_is_allowed(ip: str) -> None:
    assert _check("https://t.example.org:8443/mcp", ips=(ip,)) == ""


@pytest.mark.parametrize(
    "url",
    [
        "http://n8n:5678/mcp/abc",
        "http://192.168.1.50:5678/mcp",
        "https://n8n.lan/mcp",
        "http://host.docker.internal:5678/mcp",
        "http://127.0.0.1:9000/mcp",
    ],
)
def test_allowlisted_local_setups_still_work(url: str) -> None:
    assert _check(url, LAN) == ""
