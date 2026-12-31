"""The Settings page: env values and the settings row, each with its source (rule 10).

POST /settings edits the row (decision D5). A save applies at once (live_settings.py).
"""

from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, Response

from ..config import Settings
from ..db.settings import DbSettings
from ..db.settings_write import update_settings
from . import queries, views
from .auth_deps import read_form
from .forms import SettingsError, parse_settings_form
from .page_data import (
    Opener,
    conn_factory,
    db_settings,
    env_settings,
    read,
    render,
)
from .writes import write_deps, write_transaction

router = APIRouter()
FORM_FIELDS = ("language", "voice", "volume", "retention_days", "memory_retention_days")


LOADED_FIELDS = ("language", "voice", "system_prompt", "volume", "speech_cap_s")


def restart_needed(request: Request, row: Mapping[Any, Any] | None) -> list[str]:
    """The names whose saved value is not the one that runs: a save that could not be applied,
    or a row edited by hand. The daily purge reads the retention days itself."""
    running = getattr(request.app.state, "voice_settings", None)
    if row is None or running is None:
        return []
    return [name for name in LOADED_FIELDS if row[name] != getattr(running, name)]


def form_values(row: Mapping[Any, Any] | None, submitted: Mapping[str, str]) -> dict[str, str]:
    """Current row values, overridden by what was just submitted. No system prompt."""
    base = {} if row is None else {n: str(row[n]) for n in FORM_FIELDS + ("speech_cap_s",)}
    return {**base, **submitted}


def show_page(
    request: Request,
    env: Settings,
    db: DbSettings,
    opener: Opener,
    status: int = 200,
    errors: tuple[str, ...] = (),
    submitted: Mapping[str, str] | None = None,
) -> Response:
    def page(row: Mapping[Any, Any] | None, configured: bool) -> Response:
        return render(
            request,
            "settings.html",
            "Settings",
            status,
            view=views.build_settings_view(env, row),
            configured=configured,
            restart_needed=restart_needed(request, row),
            values=form_values(row, submitted or {}),
            prompt_length=0 if row is None else len(row["system_prompt"]),
            errors=errors,
        )

    def fetch(conn: Connection) -> Mapping[Any, Any] | None:
        return queries.fetch_settings(conn)

    if db.database_url is None:
        return page(None, False)
    return read(request, "Settings", db, opener, fetch, lambda row: page(row, True))


@router.get("/settings")
def settings(
    request: Request,
    env: Settings = Depends(env_settings),
    db: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
) -> Response:
    return show_page(request, env, db, opener)


def save(request: Request, values: Mapping[str, str | int]) -> None:
    """One transaction: update, then one audit row with the key names (none if no change)."""
    detail: dict[str, str | int] = {}
    with write_transaction(request, "settings_changed", detail) as conn:
        changed = update_settings(conn, values)
        if not changed:
            raise HTTPException(status_code=303, detail="No change")
        detail["keys"] = ",".join(changed)


@router.post("/settings", dependencies=write_deps)
async def save_settings(
    request: Request,
    env: Settings = Depends(env_settings),
    db: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
) -> Response:
    form = await read_form(request)
    try:
        parsed = parse_settings_form(form)
    except SettingsError as exc:
        return await run_in_threadpool(
            show_page, request, env, db, opener, 422, exc.messages, exc.submitted
        )
    try:
        await run_in_threadpool(save, request, parsed.values())
    except HTTPException as exc:
        if exc.status_code != 303:
            raise
    live = getattr(request.app.state, "live_settings", None)  # absent without the lifespan
    if live is not None:
        await live.reload()  # also without a change: a second save repairs a failed one
    return RedirectResponse("/settings", status_code=303)
