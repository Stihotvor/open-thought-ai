"""Shared type of the app-role instance fixture (conftest.py)."""

from dataclasses import dataclass

from ota_server.db.settings import DbSettings


@dataclass
class AppInstance:
    app: DbSettings  # the app role: DML only
    schema: str  # quoted schema name
