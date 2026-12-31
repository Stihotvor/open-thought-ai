"""Model endpoint settings, one per role (ADR 0002). Read once at startup.

Environment:
- OTA_MODEL_BASE_URL, OTA_MODEL_KEY: the default endpoint and its key.
- OTA_<ROLE>_BASE_URL, OTA_<ROLE>_KEY, OTA_<ROLE>_MODEL, OTA_<ROLE>_RATE, OTA_<ROLE>_BURST
  for ROLE in CHAT, STT, TTS, EMBEDDINGS. A role without a model is not used.
- OTA_TTS_MODEL_EN, OTA_TTS_MODEL_PL, OTA_TTS_MODEL_UK: the TTS model of one language, in place
  of OTA_TTS_MODEL. A Piper voice is a model of its own, so the voice name is not enough.
- OTA_ALLOW_INSECURE_MODEL_ENDPOINT=1 allows http:// to a private LAN IP (logs a warning).

Key rules (docs/security.md): a role with its own base URL needs its own key. A key is only
sent to the base URL of its role. https is required unless the host is loopback.
"""

import ipaddress
import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

CHAT, STT, TTS, EMBEDDINGS = "chat", "stt", "tts", "embeddings"
ROLES = (CHAT, STT, TTS, EMBEDDINGS)
VOICE_ROLES = (STT, CHAT, TTS)
INSECURE_FLAG = "OTA_ALLOW_INSECURE_MODEL_ENDPOINT"
MAX_BURST = 100
DEFAULT_RATE = "1"  # calls per second
DEFAULT_BURST = "1"
FLAG_ON = "1"


class ConfigError(Exception):
    """Model endpoint settings are not safe or not complete. The server must not start."""


@dataclass(frozen=True)
class RoleConfig:
    role: str
    base_url: str = field(repr=False)  # logs and reprs never show endpoints
    key: str = field(repr=False)
    model: str
    rate: float
    burst: int

    @property
    def host(self) -> str:
        return _host(self.base_url)


LAN_NETWORKS = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The IP of a literal host, with IPv4-mapped IPv6 unwrapped. None for a name."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped or ip


def _is_lan(ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None) -> bool:
    """RFC 1918 or unique-local only. No link-local (metadata), no unspecified."""
    return ip is not None and any(ip in net for net in LAN_NETWORKS)


def _is_loopback(host: str) -> bool:
    ip = _ip(host)
    return host == "localhost" or (ip is not None and ip.is_loopback)


def check_url(role: str, url: str, allow_insecure: bool) -> None:
    """Raise ConfigError when a key must not be sent to this URL."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(f"{role}: base URL must be http(s)://host")
    if parts.username or parts.password:
        raise ConfigError(f"{role}: base URL must not contain credentials")
    try:
        port = parts.port
    except ValueError:
        raise ConfigError(f"{role}: base URL has a bad port") from None
    if port == 0:
        raise ConfigError(f"{role}: base URL has a bad port")
    if parts.query or parts.fragment:
        raise ConfigError(f"{role}: base URL must not contain a query or fragment")
    if parts.scheme == "https" or _is_loopback(parts.hostname):
        return
    if not allow_insecure or not _is_lan(_ip(parts.hostname)):
        raise ConfigError(f"{role}: http:// needs loopback, or a private IP and {INSECURE_FLAG}")
    log.warning("role %s uses http:// on host %s", role, parts.hostname)


def _number[N: (int, float)](role: str, name: str, raw: str, kind: type[N]) -> N:
    try:
        value = kind(raw)
    except ValueError:
        raise ConfigError(f"{role}: {name} is not a number") from None
    if not math.isfinite(value) or value <= 0:
        raise ConfigError(f"{role}: {name} must be finite and > 0")
    return value


def _base_url(env: Mapping[str, str], name: str) -> str:
    return env.get(name, "").rstrip("/")


def load_roles(env: Mapping[str, str]) -> dict[str, RoleConfig]:
    """Build the role configs. Raise ConfigError on any unsafe or missing value."""
    allow_insecure = env.get(INSECURE_FLAG) == FLAG_ON
    default_url = _base_url(env, "OTA_MODEL_BASE_URL")
    default_key = env.get("OTA_MODEL_KEY", "")
    roles = {}
    for role in ROLES:
        prefix = f"OTA_{role.upper()}_"
        model = env.get(prefix + "MODEL", "")
        if not model:
            continue
        own_url = _base_url(env, prefix + "BASE_URL")
        own_key = env.get(prefix + "KEY", "")
        if own_url:
            url, key = own_url, own_key
            if not key:
                raise ConfigError(f"{role}: own base URL needs its own key")
        else:
            url, key = default_url, own_key or default_key
        if not url:
            raise ConfigError(f"{role}: no base URL")
        check_url(role, url, allow_insecure)
        if not key.isascii() or not key.isprintable() or " " in key:
            raise ConfigError(f"{role}: key must be printable ASCII without spaces")
        if not key and not _is_loopback(_host(url)):
            raise ConfigError(f"{role}: no key for a non-loopback endpoint")
        burst = _number(role, "burst", env.get(prefix + "BURST", DEFAULT_BURST), int)
        if burst > MAX_BURST:
            raise ConfigError(f"{role}: burst must be <= {MAX_BURST}")
        roles[role] = RoleConfig(
            role=role,
            base_url=url,
            key=key,
            model=model,
            rate=_number(role, "rate", env.get(prefix + "RATE", DEFAULT_RATE), float),
            burst=burst,
        )
    return roles


def voice_roles(env: Mapping[str, str], language: str) -> dict[str, RoleConfig]:
    """Check that the voice pipeline may start, and return its model roles for the language.
    Raises ConfigError when a role is missing."""
    roles = load_roles(env)
    missing = [role for role in VOICE_ROLES if role not in roles]
    if missing:
        raise ConfigError(f"the voice pipeline needs these roles: {', '.join(missing)}")
    if model := env.get(f"OTA_TTS_MODEL_{language.upper()}"):
        roles[TTS] = replace(roles[TTS], model=model)
    return roles
