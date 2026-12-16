"""The Device page: regenerate the device token (decision D5).

The plaintext is made here, shown once on the response and never stored, logged or put in a URL.
"""

import hashlib
import secrets

from fastapi import APIRouter, Request
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from .. import gateway
from .page_data import render
from .writes import dangerous_deps, unavailable, write_transaction

router = APIRouter()
UPDATE_SQL = (
    "UPDATE settings SET device_token_sha256 = :h, device_token_changed_at = now() WHERE id"
)
NORMAL_CLOSE = 1000


def issue(request: Request) -> tuple[str, str]:
    """One transaction: new hash and audit row. Returns (plaintext, hash) after the commit."""
    plain = secrets.token_urlsafe(32)
    digest = hashlib.sha256(plain.encode()).hexdigest()
    with write_transaction(request, "token_regenerated") as conn:
        if conn.execute(text(UPDATE_SQL), {"h": digest}).rowcount != 1:
            raise unavailable()
    return plain, digest


@router.get("/device")
def device(request: Request) -> Response:
    return render(request, "device.html", "Device")


@router.post("/device/token", dependencies=dangerous_deps)
async def regenerate_token(request: Request) -> Response:
    plain, digest = await run_in_threadpool(issue, request)
    holder = getattr(request.app.state, "token_holder", None)
    if holder is not None:
        holder.set(digest)
    await gateway.slot.close_current(NORMAL_CLOSE)
    return render(request, "token.html", "New device token", token=plain)
