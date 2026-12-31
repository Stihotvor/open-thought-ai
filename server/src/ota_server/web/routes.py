"""The web routers (decision rule 4): a public one for /login, a session one for all else."""

from fastapi import APIRouter, Depends

from . import (
    page_auth,
    page_device,
    page_flasher,
    page_history,
    page_mcp,
    page_mcp_server,
    page_settings,
    page_status,
    page_tools,
)
from .auth_deps import require_session
from .guard import admin_guard


def build_router() -> APIRouter:
    """Public: guard only. Session: guard first, then the session check."""
    public = APIRouter(dependencies=[Depends(admin_guard)])
    public.include_router(page_auth.public_router)
    private = APIRouter(dependencies=[Depends(admin_guard), Depends(require_session)])
    pages = (
        page_status,
        page_mcp,
        page_mcp_server,
        page_tools,
        page_settings,
        page_device,
        page_history,
        page_flasher,
        page_auth,
    )
    for page in pages:
        private.include_router(getattr(page, "session_router", None) or page.router)
    root = APIRouter()
    root.include_router(public)
    root.include_router(private)
    return root
