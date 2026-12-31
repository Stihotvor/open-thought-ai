"""The History pages: the conversation list and one conversation (decision rule 13).

POST /history/forget is "Forget everything" (docs/data-model.md, Retention and deletion).
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, Response

from .. import gateway
from ..db.settings import DbSettings
from ..pipeline import VoicePipeline
from . import queries, views
from .auth_deps import read_form
from .page_data import Opener, conn_factory, db_settings, read, render
from .writes import dangerous_deps, write_transaction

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


def erase(request: Request) -> None:
    """One transaction: every conversation, then the audit row with the count."""
    detail: dict[str, str | int] = {}
    with write_transaction(request, "history_deleted", detail) as conn:
        detail["deleted"] = queries.delete_history(conn)


@router.post("/history/forget", dependencies=dangerous_deps)
async def forget_everything(request: Request) -> Response:
    """Delete all history: what the server holds in memory, then the database.

    Memory goes first, so that no turn from before the click is saved after the delete. When
    the delete fails, the page answers 503 and only the memory is cleared.
    """
    if (await read_form(request)).get("confirm") != "yes":
        raise HTTPException(status_code=422, detail="Tick the box to confirm")
    await gateway.slot.forget_all()
    source = getattr(request.app.state, "reply_source", None)
    if isinstance(source, VoicePipeline):
        source.unspoken.drop()  # the text that "continue" would speak
    await run_in_threadpool(erase, request)
    return RedirectResponse("/history", status_code=303)
