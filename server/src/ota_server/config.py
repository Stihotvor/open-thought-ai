"""Server settings, read from environment variables with the OTA_ prefix."""

import os
from functools import lru_cache
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network
from typing import Literal
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = ".env"


def parse_clients(text: str) -> frozenset[IPv4Address | IPv6Address]:
    """Split on commas, strip, drop blanks, parse each as an IP (ValueError on a bad one)."""
    parts = (part.strip() for part in text.split(","))
    return frozenset(ip_address(part) for part in parts if part)


def parse_networks(text: str) -> frozenset[IPv4Network | IPv6Network]:
    """Comma list of IPs or CIDR ranges (ValueError on a bad one). A bare IP is a /32 or /128."""
    parts = (part.strip() for part in text.split(","))
    return frozenset(ip_network(part, strict=False) for part in parts if part)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OTA_", env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    device_id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    # SHA-256 hex digest of the device token. The plain token is never stored on the server.
    device_token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    # Turn starts per device: protects the provider quota from a stuck button or a replay loop.
    turns_per_minute: float = Field(default=6, gt=0, le=600)
    turn_burst: int = Field(default=3, ge=1, le=20)
    # Reply source: "echo" (M2 test mode) or "voice" (STT -> chat -> TTS, needs the model roles).
    pipeline: Literal["echo", "voice"] = "echo"
    # Chat memory: the last N turns of one device connection, in memory only. 0 turns it off.
    history_turns: int = Field(default=15, ge=0, le=100)
    # Long-term memory (on with OTA_QDRANT_URL): seconds without a turn before it learns.
    memory_idle_s: float = Field(default=60, ge=0, le=3600)
    # Local time for the assistant: an IANA name, for example Europe/Warsaw.
    timezone: str = "UTC"
    # External MCP servers: path to a JSON list of servers (mcp/config.py). Empty means none.
    mcp_servers_file: str = ""
    # Hosts that skip the MCP SSRF check: comma-separated names or IPs (env OTA_MCP_ALLOWED_HOSTS).
    # A plain str: pydantic-settings would JSON-decode a collection field (D8).
    mcp_allowed_hosts: str = ""

    # Web pages (issue #35): off by default. Peers that may open them: comma-separated IPs.
    # A plain str for the same reason as mcp_allowed_hosts. A bad IP stops startup.
    web_enabled: bool = False
    web_allowed_clients: str = "127.0.0.1,::1"

    # Admin login: argon2id hash of the password (made by ota-admin-hash). Checked by mount_web.
    admin_password_hash: str = ""
    web_cookie_secure: bool = False
    # Reverse proxies whose X-Forwarded-* headers are believed: IPs or CIDR ranges. Plain str.
    web_trusted_proxies: str = ""
    # Failed logins (all IPs together) that start the global lock. 0 turns the global lock off.
    web_login_global_limit: int = Field(default=20, ge=0, le=1000)

    # Turn deadline in seconds (a CPU model needs more than 8) and the TTS voice per language,
    # used when the voice setting is empty (first-manual-test D7).
    turn_deadline_s: float = Field(default=8.0, gt=0, le=300)
    tts_voice_en: str = ""
    tts_voice_pl: str = ""
    tts_voice_uk: str = ""

    def voice_for(self, language: str) -> str:
        """The env voice of a language, "" (provider default) when none is set."""
        return {"en": self.tts_voice_en, "pl": self.tts_voice_pl, "uk": self.tts_voice_uk}.get(
            language, ""
        )

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (OSError, ValueError, KeyError):  # ZoneInfoNotFoundError is a KeyError
            raise ValueError("must be an IANA time zone, for example Europe/Warsaw") from None
        return value

    @field_validator("web_trusted_proxies")
    @classmethod
    def _check_proxies(cls, value: str) -> str:
        try:
            parse_networks(value)
        except ValueError:
            raise ValueError("must be a comma list of IP addresses or CIDR ranges") from None
        return value

    @property
    def trusted_proxies(self) -> frozenset[IPv4Network | IPv6Network]:
        return parse_networks(self.web_trusted_proxies)

    @field_validator("web_allowed_clients")
    @classmethod
    def _check_clients(cls, value: str) -> str:
        try:
            parse_clients(value)
        except ValueError:
            raise ValueError("must be a comma list of IP addresses") from None
        return value

    @property
    def allowed_clients(self) -> frozenset[IPv4Address | IPv6Address]:
        return parse_clients(self.web_allowed_clients)

    @property
    def allowed_hosts(self) -> frozenset[str]:
        """The allowlist: split on commas, stripped, lowercase, blanks dropped."""
        parts = (part.strip().lower() for part in self.mcp_allowed_hosts.split(","))
        return frozenset(part for part in parts if part)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment


def model_env() -> dict[str, str]:
    """The environment for endpoints.load_roles, read the same way as Settings:
    process variables win over the env file."""
    from_file = {k: v for k, v in dotenv_values(ENV_FILE).items() if v is not None}
    return {**from_file, **os.environ}
