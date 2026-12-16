"""Every write route has CSRF; the dangerous ones also need a recent re-auth."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from web_auth_support import configure, make_app

from ota_server.web.auth_deps import require_csrf, require_recent_auth
from ota_server.web.writes import DANGEROUS_ROUTE_NAMES, dangerous_deps, write_deps

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
OWN_CHECKS = {"/login", "/reauth", "/logout"}


def calls(dependant: Dependant) -> set[object]:
    found: set[object] = set()
    for sub in dependant.dependencies:
        found.add(sub.call)
        found |= calls(sub)
    return found


def write_routes(app: FastAPI) -> list[APIRoute]:
    routes = [r for r in app.routes if isinstance(r, APIRoute)]
    return [r for r in routes if WRITE_METHODS & set(r.methods or ()) and r.path not in OWN_CHECKS]


def unprotected(app: FastAPI) -> list[str]:
    return [r.path for r in write_routes(app) if require_csrf not in calls(r.dependant)]


def without_reauth(app: FastAPI) -> list[str]:
    return [
        r.path
        for r in write_routes(app)
        if r.name in DANGEROUS_ROUTE_NAMES and require_recent_auth not in calls(r.dependant)
    ]


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FastAPI:
    configure(monkeypatch, tmp_path)
    return make_app()[0]


def test_every_write_route_has_csrf(app: FastAPI) -> None:
    assert unprotected(app) == []


def test_dangerous_routes_need_reauth(app: FastAPI) -> None:
    assert without_reauth(app) == []


def test_route_list_test_fails_on_unprotected_route(app: FastAPI) -> None:
    app.add_api_route("/bare", lambda: None, methods=["POST"])
    assert unprotected(app) == ["/bare"]


def test_dangerous_check_flags_missing_reauth(app: FastAPI) -> None:
    def regenerate_token() -> None:
        return None

    app.add_api_route("/x/ok", regenerate_token, methods=["POST"], dependencies=write_deps)
    assert without_reauth(app) == ["/x/ok"]


def test_dangerous_deps_pass(app: FastAPI) -> None:
    def delete_tool() -> None:
        return None

    app.add_api_route("/y/ok", delete_tool, methods=["POST"], dependencies=dangerous_deps)
    assert without_reauth(app) == [] and unprotected(app) == []
