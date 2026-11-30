"""Server-rendered admin pages (issue #35). Off by default; see mount_web."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from starlette.templating import Jinja2Templates

from ..config import Settings
from .headers import SecurityHeadersMiddleware
from .routes import build_router

HERE = Path(__file__).parent


def mount_web(app: FastAPI, settings: Settings) -> None:
    """Add the middleware, templates, static files and the guarded router. Nothing if disabled."""
    if not settings.web_enabled:
        return
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True)
    app.state.web_settings = settings
    app.state.web_allowed_clients = settings.allowed_clients
    app.state.web_templates = Jinja2Templates(env=env)
    app.add_middleware(SecurityHeadersMiddleware)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.include_router(build_router())
