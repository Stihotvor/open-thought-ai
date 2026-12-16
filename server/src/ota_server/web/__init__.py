"""Server-rendered admin pages (issues #35, #36). Off by default; see mount_web."""

import logging
from pathlib import Path

from fastapi import FastAPI
from jinja2 import Environment, FileSystemLoader
from starlette.templating import Jinja2Templates

from ..config import Settings
from .auth_password import validate_hash
from .auth_state import build_auth_state
from .guard import GuardedStaticFiles
from .headers import SecurityHeadersMiddleware
from .routes import build_router

HERE = Path(__file__).parent
log = logging.getLogger(__name__)


def _warn_plain_cookie(settings: Settings) -> None:
    """Warn when a remote client may log in over a cookie that is not Secure."""
    remote = [str(a) for a in settings.allowed_clients if not a.is_loopback]
    if remote and not settings.web_cookie_secure:
        log.warning(
            "web: OTA_WEB_COOKIE_SECURE is false and the allowlist holds non-loopback "
            "addresses (%s): the session cookie can cross the network in clear text",
            ", ".join(sorted(remote)),
        )


def mount_web(app: FastAPI, settings: Settings) -> None:
    """Add the middleware, templates, static files and the guarded router. Nothing if disabled."""
    if not settings.web_enabled:
        return
    validate_hash(settings.admin_password_hash)  # raises, naming the setting only
    _warn_plain_cookie(settings)
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True)
    app.state.web_settings = settings
    app.state.web_allowed_clients = settings.allowed_clients
    app.state.web_trusted_proxies = settings.trusted_proxies
    app.state.web_templates = Jinja2Templates(env=env)
    app.state.auth = build_auth_state(settings)
    app.add_middleware(SecurityHeadersMiddleware)
    app.mount("/static", GuardedStaticFiles(directory=HERE / "static"), name="static")
    app.include_router(build_router())
