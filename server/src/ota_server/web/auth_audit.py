"""Audit trail of the admin login (decision rule 11). `record` never raises; `record_strict` does.

On a missing database URL or any error the event goes to the log instead: event name and
IP only, plus the error class name. No URL, SQL, secret or error message is logged.
"""

import ipaddress
import json
import logging
from collections.abc import Callable, Mapping

from sqlalchemy import Connection, text

from ota_server.db.settings import DbSettings

log = logging.getLogger(__name__)

EVENTS = (
    "login_ok",
    "login_failed",
    "lockout",
    "logout",
    "reauth_ok",
    "reauth_failed",
    "csrf_rejected",
    "settings_changed",
    "token_regenerated",
    "tool_deleted",
    "admin_unlocked",
    "history_deleted",
    "mcp_server_added",
    "mcp_server_changed",
    "mcp_server_deleted",
    "mcp_tools_changed",
)
DETAIL_KEYS = (
    "reason",
    "locked_for",
    "keys",
    "tool_id",
    "count",
    "ips",
    "since",
    "until",
    "deleted",
    "server",
    "tools",
)
STATEMENT_TIMEOUT_SQL = "SET LOCAL statement_timeout = '3s'"
INSERT_SQL = (
    "INSERT INTO admin_audit (event, client_ip, detail) "
    "VALUES (:event, CAST(:ip AS inet), CAST(:detail AS jsonb))"
)

Opener = Callable[[DbSettings], Connection]


def _clean_ip(client_ip: str | None) -> str | None:
    if client_ip is None:
        return None
    try:
        return str(ipaddress.ip_address(client_ip))
    except ValueError:
        return None


def _clean_detail(detail: Mapping[str, str | int] | None) -> str:
    kept = {
        key: value
        for key, value in (detail or {}).items()
        if key in DETAIL_KEYS and isinstance(value, str | int) and not isinstance(value, bool)
    }
    return json.dumps(kept)


class AuditWriter:
    def __init__(self, opener: Opener, db_settings: DbSettings) -> None:
        self._opener = opener
        self._settings = db_settings

    def record(
        self,
        event: str,
        client_ip: str | None,
        detail: Mapping[str, str | int] | None = None,
    ) -> None:
        """Insert one audit row. Never raises."""
        ip = _clean_ip(client_ip)
        try:
            if event not in EVENTS:
                raise ValueError("unknown audit event")
            if self._settings.database_url is None:
                raise LookupError("no database url")
            self._insert(event, ip, _clean_detail(detail))
        except Exception as exc:
            log.warning("audit event=%s ip=%s (%s)", _safe(event), ip, type(exc).__name__)

    def record_strict(
        self,
        conn: Connection,
        event: str,
        client_ip: str | None,
        detail: Mapping[str, str | int] | None = None,
    ) -> None:
        """Insert one audit row on the caller's connection. Raises; never commits."""
        if event not in EVENTS:
            raise ValueError("unknown audit event")
        params = {"event": event, "ip": _clean_ip(client_ip), "detail": _clean_detail(detail)}
        conn.execute(text(STATEMENT_TIMEOUT_SQL))
        conn.execute(text(INSERT_SQL), params)

    def _insert(self, event: str, ip: str | None, detail: str) -> None:
        connection = self._opener(self._settings)
        try:
            connection.execute(text(STATEMENT_TIMEOUT_SQL))
            connection.execute(text(INSERT_SQL), {"event": event, "ip": ip, "detail": detail})
            connection.commit()
        finally:
            connection.close()


def _safe(event: str) -> str:
    """The event name for the log: known names only, so no caller text reaches the log."""
    return event if event in EVENTS or event.isidentifier() else "invalid"
