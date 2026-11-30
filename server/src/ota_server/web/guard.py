"""The one access check of the web pages (decision rule 4)."""

from ipaddress import ip_address

from fastapi import HTTPException, Request


def admin_guard(request: Request) -> None:
    """404 unless the TCP peer is in the allowlist. Never reads X-Forwarded-For."""
    client = request.client
    if client is None:
        raise HTTPException(status_code=404)
    try:
        peer = ip_address(client.host)
    except ValueError:
        raise HTTPException(status_code=404) from None
    if peer not in request.app.state.web_allowed_clients:
        raise HTTPException(status_code=404)
