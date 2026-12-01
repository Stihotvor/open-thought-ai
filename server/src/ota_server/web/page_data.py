"""Shared pieces of the database-backed pages: dependencies and the three page states."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import Connection
from starlette.responses import Response

from ..config import Settings
from ..db.settings import DbSettings
from .db import db_conn

Opener = Callable[[DbSettings], AbstractContextManager[Connection]]


def db_settings() -> DbSettings:
    return DbSettings()  # type: ignore[call-arg]  # values come from the environment


def env_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.web_settings
    return settings


def live_sources(request: Request) -> list[Any]:
    sources: list[Any] = getattr(request.app.state, "mcp_sources", None) or []
    return sources


def conn_factory() -> Opener:
    return db_conn


def render(
    request: Request, template: str, title: str, status: int = 200, **context: Any
) -> Response:
    templates = request.app.state.web_templates
    session = getattr(request.state, "session", None)  # set by require_session
    base = {"title": title, "csrf_token": session.csrf if session else ""}
    response: Response = templates.TemplateResponse(
        request, template, {**base, **context}, status_code=status
    )
    return response


def state_page(request: Request, title: str, message: str, status: int) -> Response:
    return render(request, "state.html", title, status, message=message)


def read[T](
    request: Request,
    title: str,
    settings: DbSettings,
    opener: Opener,
    fetch: Callable[[Connection], T],
    show: Callable[[T], Response],
) -> Response:
    """Run one read. No URL gives 200, a 503 from the connection gives the 503 page.

    Other HTTP errors (the 404 of an unknown conversation) pass through."""
    if settings.database_url is None:
        return state_page(request, title, "Database not configured", 200)
    try:
        with opener(settings) as conn:
            data = fetch(conn)
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        return state_page(request, title, "Database unavailable", 503)
    return show(data)
