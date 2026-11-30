"""The Settings page: env values and the settings row, each with its source (rule 10)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Connection
from starlette.responses import Response

from ..config import Settings
from ..db.settings import DbSettings
from . import queries, views
from .page_data import (
    Opener,
    conn_factory,
    db_settings,
    env_settings,
    read,
    render,
)

router = APIRouter()


@router.get("/settings")
def settings(
    request: Request,
    env: Settings = Depends(env_settings),
    db: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
) -> Response:
    def fetch(conn: Connection) -> views.SettingsView:
        return views.build_settings_view(env, queries.fetch_settings(conn))

    def show(view: views.SettingsView) -> Response:
        return render(request, "settings.html", "Settings", view=view, configured=True)

    if db.database_url is None:
        view = views.build_settings_view(env, None)
        return render(request, "settings.html", "Settings", view=view, configured=False)
    return read(request, "Settings", db, opener, fetch, show)
