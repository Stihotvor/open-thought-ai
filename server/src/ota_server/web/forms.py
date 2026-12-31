"""Parse and check the settings form. Messages name the field, never the value.

The limits mirror the CHECK constraints of the settings table (decision amendment 12).
A field that is not sent is not changed. An empty system prompt is not sent; the
`clear_system_prompt` checkbox is the only way to clear it (the page never shows it).
"""

from dataclasses import dataclass, field

from starlette.datastructures import FormData

from ..db.voice_settings import LANGUAGES, MAX_PROMPT_CHARS, SPEECH_CAP_RANGE

MAX_VOICE_CHARS = 100
INT_LIMITS: dict[str, tuple[int, int]] = {
    "volume": (0, 100),
    "retention_days": (1, 3650),
    "memory_retention_days": (1, 3650),
    "speech_cap_s": SPEECH_CAP_RANGE,
}
COLUMN_ORDER = (
    "language",
    "voice",
    "system_prompt",
    "volume",
    "retention_days",
    "memory_retention_days",
    "speech_cap_s",
)


class SettingsError(Exception):
    """Invalid input. `messages` hold field names only; `submitted` is for the form."""

    def __init__(self, messages: tuple[str, ...], submitted: dict[str, str]) -> None:
        super().__init__("invalid settings form")
        self.messages = messages
        self.submitted = submitted


@dataclass(frozen=True)
class SettingsInput:
    language: str | None = None
    voice: str | None = None
    system_prompt: str | None = None
    volume: int | None = None
    retention_days: int | None = None
    memory_retention_days: int | None = None
    speech_cap_s: int | None = None
    submitted: dict[str, str] = field(default_factory=dict)

    def values(self) -> dict[str, str | int]:
        """The fields that were sent, in column order."""
        found = {name: getattr(self, name) for name in COLUMN_ORDER}
        return {name: value for name, value in found.items() if value is not None}


def _text(form: FormData, name: str) -> str | None:
    value = form.get(name)
    return value if isinstance(value, str) else None


def _parse_int(name: str, raw: str) -> tuple[int | None, str | None]:
    low, high = INT_LIMITS[name]
    text = raw.strip()
    if not (text.isascii() and text.isdigit()) or not low <= int(text) <= high:
        return None, f"{name} must be {low} to {high}"
    return int(text), None


def _check_text(name: str, raw: str, errors: list[str]) -> str | None:
    if name == "language" and raw not in LANGUAGES:
        errors.append("language is not allowed")
    elif name == "voice" and len(raw) > MAX_VOICE_CHARS:
        errors.append(f"voice is longer than {MAX_VOICE_CHARS} characters")
    elif name == "system_prompt" and len(raw) > MAX_PROMPT_CHARS:
        errors.append(f"system_prompt is longer than {MAX_PROMPT_CHARS} characters")
    else:
        return raw
    return None


def _prompt(form: FormData) -> str | None:
    if form.get("clear_system_prompt"):
        return ""
    # A browser sends each line break as CRLF but counts it as one character (maxlength).
    return (_text(form, "system_prompt") or "").replace("\r\n", "\n") or None


def parse_settings_form(form: FormData) -> SettingsInput:
    """Return the checked fields, or raise SettingsError."""
    errors: list[str] = []
    found: dict[str, str | int | None] = {}
    raw = {name: _text(form, name) for name in COLUMN_ORDER}
    raw["system_prompt"] = _prompt(form)
    for name, value in raw.items():
        if value is None:
            continue
        if name in INT_LIMITS:
            found[name], message = _parse_int(name, value)
            if message:
                errors.append(message)
        else:
            found[name] = _check_text(name, value, errors)
    if errors:
        submitted = {n: v for n, v in raw.items() if v is not None and n != "system_prompt"}
        raise SettingsError(tuple(errors), submitted)
    return SettingsInput(**found)  # type: ignore[arg-type]
