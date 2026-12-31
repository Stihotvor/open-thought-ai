"""Parse the forms of the MCP pages. Messages name the field or the header, never a value.

The rules of a server entry (name, URL, secret names, address) are checked by mcp/config.py and
mcp/ssrf.py; this module only turns form text into fields.
"""

import re

from starlette.datastructures import FormData

from ..db.mcp_servers import TRANSPORT_TO_DB, AllowedTool, ServerFields
from ..hub.types import TOOL_NAME
from ..mcp.config import PIN, SECRET_VAR

MAX_URL_CHARS = 1000
MAX_HEADERS = 10
MAX_TOOLS = 100  # shown and allowed per server; the form stays under MAX_TOOLS_FORM_BYTES
TIMEOUT_RANGE = (1, 60)
PRINTABLE = re.compile(r"[!-~]+")
HEADER_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


class McpFormError(ValueError):
    """Invalid input. The message is safe to show."""


def text_of(form: FormData, name: str) -> str:
    value = form.get(name)
    return value.strip() if isinstance(value, str) else ""


def parse_headers(raw: str) -> dict[str, str]:
    """One "Header-Name: MCP_SECRET_NAME" per line. The variable name is checked later."""
    headers: dict[str, str] = {}
    for line in filter(None, (part.strip() for part in raw.splitlines())):
        header, _, variable = (part.strip() for part in line.partition(":"))
        if not HEADER_NAME.fullmatch(header) or not variable:
            raise McpFormError("write each header as Header-Name: MCP_SECRET_NAME, one per line")
        if header.lower() in (name.lower() for name in headers):
            raise McpFormError(f"header {header!r} is there twice")
        headers[header] = variable
    if len(headers) > MAX_HEADERS:
        raise McpFormError(f"at most {MAX_HEADERS} headers")
    return headers


def parse_server(form: FormData, current_url: str = "") -> ServerFields:
    """The fields of a server. An empty URL keeps current_url."""
    transport = text_of(form, "transport")
    if transport not in TRANSPORT_TO_DB:
        raise McpFormError("transport must be http or sse")
    url = text_of(form, "url") or current_url
    if not PRINTABLE.fullmatch(url) or len(url) > MAX_URL_CHARS:
        raise McpFormError(f"url is required: at most {MAX_URL_CHARS} characters, no spaces")
    low, high = TIMEOUT_RANGE
    timeout = text_of(form, "timeout_s")
    if not (timeout.isascii() and timeout.isdigit()) or not low <= int(timeout) <= high:
        raise McpFormError(f"timeout must be {low} to {high} seconds")
    return ServerFields(transport, url, parse_headers(text_of(form, "headers")), int(timeout))


def submitted(form: FormData) -> dict[str, str]:
    """The input to show again after an error. The headers only when they hold no secret value."""
    values = {name: text_of(form, name) for name in ("name", "transport", "url", "timeout_s")}
    try:
        headers = parse_headers(text_of(form, "headers"))
    except McpFormError:
        return values
    if all(SECRET_VAR.fullmatch(variable) for variable in headers.values()):
        values["headers"] = text_of(form, "headers")
    return values


def parse_tools(form: FormData) -> tuple[AllowedTool, ...]:
    """The ticked tools. `allow` holds "<name>:<pin>": the pin of what the admin saw."""
    no_confirm = set(form.getlist("no_confirm"))
    tools: dict[str, AllowedTool] = {}
    for value in form.getlist("allow"):
        name, _, pin = str(value).partition(":")
        if not TOOL_NAME.fullmatch(name) or not PIN.fullmatch(pin):
            raise McpFormError("the list of tools is not valid, check the tools again")
        tools[name] = AllowedTool(name, pin, confirm=name not in no_confirm)
    if len(tools) > MAX_TOOLS:
        raise McpFormError(f"at most {MAX_TOOLS} tools")
    return tuple(tools.values())
