"""Shared type of the app-role instance fixture (conftest.py)."""

from dataclasses import dataclass

from ota_server.db.settings import DbSettings
from ota_server.db.setup_settings import SetupSettings


@dataclass
class AppInstance:
    app: DbSettings  # the app role: DML only
    schema: str  # quoted schema name
    owner: DbSettings  # the owner role: DDL and seeding
    setup_cfg: SetupSettings  # to run setup_instance again
