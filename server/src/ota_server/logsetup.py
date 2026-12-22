"""One logging setup for the server and the CLIs (issue #85).

No exception message goes into a traceback: it can hold a transcript, a tool argument or a
database URL.
"""

import contextlib
import json
import logging
import re
import traceback
from datetime import UTC, datetime
from typing import Literal, TextIO, get_args

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Level = Literal["DEBUG", "INFO", "WARNING", "ERROR"]
Format = Literal["text", "json"]

MAX_EXCEPTIONS = 20
CYCLE_LINE = "(exception chain has a cycle)"
LIMIT_LINE = "(more exceptions not shown)"
CAUSE_LINE = "The above exception was the direct cause of the following exception:"
CONTEXT_LINE = "During handling of the above exception, another exception occurred:"
FORMAT_ERROR = "log record could not be formatted"
# Control characters and Unicode line breaks. A client value with one could forge a text line
# or drive the terminal (issue #123). A tab can do neither.
_UNSAFE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")


class LogSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OTA_", extra="ignore", hide_input_in_errors=True, env_ignore_empty=True
    )

    log_level: Level = "INFO"
    log_format: Format = "text"

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("log_format", mode="before")
    @classmethod
    def _lower(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value


def load_log_settings(env_file: str | None) -> LogSettings:
    """Read the settings. A bad value raises a ValueError that never holds the input."""
    try:
        return LogSettings(_env_file=env_file)  # type: ignore[call-arg]
    except ValidationError as error:
        allowed = {"log_level": get_args(Level), "log_format": get_args(Format)}
        bad = [str(item["loc"][0]) for item in error.errors()]
        problems = [f"OTA_{name.upper()} must be one of {', '.join(allowed[name])}" for name in bad]
        raise ValueError("; ".join(problems)) from None


def _type_name(exc: BaseException) -> str:
    kind = type(exc)
    if kind.__module__ == "builtins":
        return kind.__qualname__
    return f"{kind.__module__}.{kind.__qualname__}"


def _own_lines(exc: BaseException) -> list[str]:
    lines: list[str] = []
    if exc.__traceback__ is not None:
        lines.append("Traceback (most recent call last):")
        for frame in traceback.extract_tb(exc.__traceback__).format():
            lines.extend(frame.rstrip("\n").split("\n"))
    lines.append(_type_name(exc))
    return lines


def _prior_lines(exc: BaseException, seen: set[int]) -> list[str]:
    if exc.__cause__ is not None:
        prior, connector = exc.__cause__, CAUSE_LINE
    elif exc.__context__ is not None and not exc.__suppress_context__:
        prior, connector = exc.__context__, CONTEXT_LINE
    else:
        return []
    return [*_chain_lines(prior, seen), "", connector, ""]


def _member_lines(group: BaseExceptionGroup[BaseException], seen: set[int]) -> list[str]:
    lines: list[str] = []
    for number, member in enumerate(group.exceptions, start=1):
        if len(seen) >= MAX_EXCEPTIONS:
            lines.append(f"  {LIMIT_LINE}")
            break
        lines.append(f"  member {number}:")
        lines.extend(f"    {line}" for line in _chain_lines(member, seen))
    return lines


def _chain_lines(exc: BaseException, seen: set[int]) -> list[str]:
    if id(exc) in seen:
        return [CYCLE_LINE]
    if len(seen) >= MAX_EXCEPTIONS:
        return [LIMIT_LINE]
    seen.add(id(exc))
    lines = [*_prior_lines(exc, seen), *_own_lines(exc)]
    if isinstance(exc, BaseExceptionGroup):
        lines.extend(_member_lines(exc, seen))
    return lines


def safe_traceback(exc: BaseException) -> str:
    """Frames and type names of the exception and its chain, without any message."""
    return "\n".join(_chain_lines(exc, set()))


def _message(record: logging.LogRecord) -> str:
    """The message. A logger that is not ours keeps its first line only."""
    message = record.getMessage()
    if record.name == "ota_server" or record.name.startswith("ota_server."):
        return message
    lines = message.strip("\r\n").splitlines()
    if len(lines) < 2:
        return "".join(lines)
    return f"{lines[0]} [+{len(lines) - 1} lines cut]"


def _escape(text: str) -> str:
    return _UNSAFE.sub(lambda match: repr(match[0])[1:-1], text)


def _exception(record: logging.LogRecord) -> str | None:
    error = record.exc_info[1] if record.exc_info else None
    return None if error is None else safe_traceback(error)


# Both formatters replace format(), so they never read or set exc_text and drop stack_info.
class _TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = _escape(_message(record))
        line = f"{self.formatTime(record)} {record.levelname} {record.name} {message}"
        trace = _exception(record)
        return line if trace is None else f"{line}\n{trace}"


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        created = datetime.fromtimestamp(record.created, UTC)
        entry = {
            "ts": created.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": _message(record),
        }
        trace = _exception(record)
        if trace is not None:
            entry["exc"] = trace
        return json.dumps(entry)


class LogHandler(logging.StreamHandler[TextIO]):
    """The stderr handler of this module. The class is its mark."""

    def handleError(self, record: logging.LogRecord) -> None:
        # Never write msg, args or the error text: they can hold a secret.
        with contextlib.suppress(Exception):
            fixed = logging.makeLogRecord(
                {"name": record.name, "levelname": "ERROR", "msg": FORMAT_ERROR}
            )
            self.stream.write(self.format(fixed) + self.terminator)
            self.flush()


def _install_handler(log_format: Format) -> None:
    root = logging.getLogger()
    for old in [h for h in root.handlers if isinstance(h, LogHandler)]:
        root.removeHandler(old)
    handler = LogHandler()
    handler.setFormatter(_JsonFormatter() if log_format == "json" else _TextFormatter())
    root.addHandler(handler)


def _take_over(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
    logger.propagate = True


def configure_logging(settings: LogSettings, library_floor: int = logging.INFO) -> None:
    """Send every record to one stderr handler. A second call replaces that handler."""
    level = logging.getLevelNamesMapping()[settings.log_level]
    _install_handler(settings.log_format)
    logging.getLogger().setLevel(max(library_floor, level))
    logging.getLogger("ota_server").setLevel(level)
    for name in ("httpx", "httpcore", "mcp"):
        logging.getLogger(name).setLevel(max(logging.WARNING, library_floor, level))
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        _take_over(logger)
        logger.setLevel(max(logging.INFO, level))
    access = logging.getLogger("uvicorn.access")
    if access.handlers:
        _take_over(access)
    logging.captureWarnings(True)
