"""The voice keys from the settings row, read at startup and after a save (live_settings.py).

Errors name the key or the exception class only, never a value.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text

from ota_server.db.engine import make_engine
from ota_server.db.settings import DbSettings

LANGUAGES = ("en", "pl", "uk")
MAX_PROMPT_CHARS = 2000
SPEECH_CAP_RANGE = (5, 600)  # seconds
SELECT_SQL = "SELECT language, voice, system_prompt, volume, updated_at, speech_cap_s FROM settings"


@dataclass(frozen=True)
class VoiceSettings:
    language: str
    voice: str
    system_prompt: str
    volume: int
    source: str = "default"  # "db" or "default"
    updated_at: datetime | None = None
    speech_cap_s: int = 60  # a reply longer than this ends with reason "cap"


# Equal to the column defaults of migration 0001.
DEFAULT_VOICE_SETTINGS = VoiceSettings(language="en", voice="", system_prompt="", volume=50)


class VoiceSettingsError(Exception):
    """The settings row missing, unreadable or invalid. The message holds no values."""


def _check(key: str, ok: bool) -> None:
    if not ok:
        raise VoiceSettingsError(f"invalid settings value: {key}")


def _from_row(row: Any) -> VoiceSettings:
    language, voice, prompt, volume, updated_at, speech_cap_s = row
    _check("language", isinstance(language, str) and language in LANGUAGES)
    _check("voice", isinstance(voice, str))
    _check("system_prompt", isinstance(prompt, str) and len(prompt) <= MAX_PROMPT_CHARS)
    _check(
        "volume",
        isinstance(volume, int) and not isinstance(volume, bool) and 0 <= volume <= 100,
    )
    low, high = SPEECH_CAP_RANGE
    _check(
        "speech_cap_s",
        isinstance(speech_cap_s, int)
        and not isinstance(speech_cap_s, bool)
        and low <= speech_cap_s <= high,
    )
    return VoiceSettings(language, voice, prompt, volume, "db", updated_at, speech_cap_s)


def _read_row(db_settings: DbSettings) -> Any:
    try:
        with make_engine(db_settings).connect() as connection:
            row = connection.execute(text(SELECT_SQL)).first()
    except Exception as exc:
        raise VoiceSettingsError(f"cannot read settings ({type(exc).__name__})") from None
    if row is None:
        raise VoiceSettingsError("settings row missing")
    return row


def load_voice_settings(db_settings: DbSettings) -> VoiceSettings:
    """Return the defaults without a database URL, else the row. Raises VoiceSettingsError."""
    if db_settings.database_url is None:
        return DEFAULT_VOICE_SETTINGS
    return _from_row(_read_row(db_settings))
