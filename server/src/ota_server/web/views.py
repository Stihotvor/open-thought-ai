"""Secret-free page models and the paging rules (decision rule 13)."""

import base64
import binascii
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from ..config import Settings
from .queries import CUT, PAGE_SIZE

USED = "used"
NOT_USED = "not used yet"
ENV_FIELDS = ("pipeline",)
DB_FIELDS = (
    "language",
    "voice",
    "system_prompt",
    "volume",
    "retention_days",
    "memory_retention_days",
    "speech_cap_s",
)
USED_SETTINGS = frozenset(DB_FIELDS)


def encode_cursor(ts: datetime, ident: UUID) -> str:
    """Full-microsecond ISO text and the uuid string, as url-safe text."""
    raw = json.dumps({"ts": ts.isoformat(), "id": str(ident)}).encode()
    return base64.urlsafe_b64encode(raw).decode()


def decode_cursor(token: str | None) -> tuple[str, str] | None:
    """Return (ts text, id text), or None for a missing or bad cursor (page 1)."""
    if not token:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(token.encode()))
        ts, ident = data["ts"], data["id"]
        datetime.fromisoformat(ts)
        UUID(ident)
    except (ValueError, KeyError, TypeError, binascii.Error):
        return None
    return str(ts), str(ident)


@dataclass(frozen=True)
class ConversationItem:
    id: str
    started_at: datetime
    ended_at: datetime | None


@dataclass(frozen=True)
class HistoryPage:
    items: tuple[ConversationItem, ...]
    next_cursor: str | None


def build_history_page(rows: Sequence[Mapping[Any, Any]]) -> HistoryPage:
    page = rows[:PAGE_SIZE]
    items = tuple(ConversationItem(str(r["id"]), r["started_at"], r["ended_at"]) for r in page)
    cursor = None
    if len(rows) > PAGE_SIZE:
        last = page[-1]
        cursor = encode_cursor(last["last_activity"], UUID(str(last["id"])))
    return HistoryPage(items, cursor)


@dataclass(frozen=True)
class TurnView:
    id: int
    role: str
    text: str
    truncated: bool
    created_at: datetime
    error: str | None = None
    details: tuple[str, ...] = ()  # response time, model and tool calls


@dataclass(frozen=True)
class TurnPage:
    items: tuple[TurnView, ...]
    next_after: int | None


def _details(row: Mapping[Any, Any]) -> tuple[str, ...]:
    """One line for each value that the turn has."""
    details = []
    if row["latency_ms"] is not None:
        details.append(f"First sound after {row['latency_ms'] / 1000:.1f} s")
    if row["provider_model"]:
        details.append(f"Model: {row['provider_model']}")
    if row["tool_calls"]:
        calls = ", ".join(f"{call['name']} ({call['result']})" for call in row["tool_calls"])
        details.append(f"Tools: {calls}")
    return tuple(details)


def build_turn(row: Mapping[Any, Any]) -> TurnView:
    content: str = row["content"] or ""
    cut = len(content) > CUT
    return TurnView(
        id=row["id"],
        role=row["role"],
        text=content[:CUT],
        truncated=cut or bool(row["stored_truncated"]),
        created_at=row["created_at"],
        error=row["error_code"],
        details=_details(row),
    )


def build_turn_page(rows: Sequence[Mapping[Any, Any]]) -> TurnPage:
    page = rows[:PAGE_SIZE]
    items = tuple(build_turn(r) for r in page)
    return TurnPage(items, items[-1].id if len(rows) > PAGE_SIZE else None)


@dataclass(frozen=True)
class SettingItem:
    name: str
    value: str
    source: str  # "env" or "db"
    status: str  # "used" or "not used yet"


@dataclass(frozen=True)
class SettingsView:
    items: tuple[SettingItem, ...]


def _item(name: str, value: object, source: str) -> SettingItem:
    used = source == "env" or name in USED_SETTINGS
    status = USED if used else NOT_USED
    return SettingItem(name, str(value), source, status)


def build_settings_view(env: Settings, row: Mapping[Any, Any] | None) -> SettingsView:
    """Env values and the DB row, each labelled. No URL; the system prompt is its length."""
    items = [_item(name, getattr(env, name), "env") for name in ENV_FIELDS]
    if row is not None:
        for name in DB_FIELDS:
            value = f"{len(row[name])} characters" if name == "system_prompt" else row[name]
            items.append(_item(name, value, "db"))
    return SettingsView(tuple(items))
