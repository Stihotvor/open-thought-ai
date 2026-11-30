"""The History pages: the conversation list and one conversation (decision rule 13)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import Connection
from starlette.responses import Response

from ..db.settings import DbSettings
from . import queries, views
from .page_data import Opener, conn_factory, db_settings, read, render

router = APIRouter()


@router.get("/history")
def history(
    request: Request,
    cursor: str | None = None,
    settings: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
) -> Response:
    position = views.decode_cursor(cursor)

    def show(page: views.HistoryPage) -> Response:
        return render(request, "history.html", "History", page=page)

    return read(
        request,
        "History",
        settings,
        opener,
        lambda conn: views.build_history_page(queries.list_conversations(conn, position)),
        show,
    )


def parse_after(value: str | None) -> int:
    """The turn cursor: a bad or negative value means the start."""
    try:
        return max(int(value or 0), 0)
    except ValueError:
        return 0


def _turns(conn: Connection, conversation_id: str, after: int) -> views.TurnPage:
    if not queries.conversation_exists(conn, conversation_id):
        raise HTTPException(status_code=404)
    return views.build_turn_page(queries.list_turns(conn, conversation_id, after))


@router.get("/history/{conversation_id}")
def conversation(
    request: Request,
    conversation_id: str,
    after: str | None = None,
    settings: DbSettings = Depends(db_settings),
    opener: Opener = Depends(conn_factory),
) -> Response:
    try:  # a malformed id is a 404, not the 422 a uuid.UUID path type would give
        ident = str(UUID(conversation_id))
    except ValueError:
        raise HTTPException(status_code=404) from None
    start = parse_after(after)
    title = "Conversation"

    def show(page: views.TurnPage) -> Response:
        return render(request, "conversation.html", title, page=page, conversation_id=ident)

    return read(request, title, settings, opener, lambda conn: _turns(conn, ident, start), show)
