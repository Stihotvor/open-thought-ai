"""One router for all web routes, guarded as a whole (decision rule 5, M6)."""

from fastapi import APIRouter, Depends

from . import page_history, page_mcp, page_settings, page_status, page_tools
from .guard import admin_guard


def build_router() -> APIRouter:
    router = APIRouter(dependencies=[Depends(admin_guard)])
    for page in (page_status, page_mcp, page_tools, page_settings, page_history):
        router.include_router(page.router)
    return router
