"""Schema names: one Postgres schema per device, named ota_<device_id>.

Models and migrations hold no schema name; they get it from here.
"""

import re
import secrets

from psycopg import sql

DEVICE_ID_PATTERN = re.compile(r"[a-z0-9_]{1,40}")
SCHEMA_PREFIX = "ota_"
SCRATCH_PREFIX = "ota_scratch_"


def schema_name(device_id: str) -> str:
    """The schema name for a device. Raises ValueError for an invalid DEVICE_ID."""
    if not DEVICE_ID_PATTERN.fullmatch(device_id):
        raise ValueError("DEVICE_ID must match ^[a-z0-9_]{1,40}$")
    return SCHEMA_PREFIX + device_id


def quoted_schema_name(device_id: str) -> sql.Identifier:
    """The schema name as a quoted SQL identifier."""
    return sql.Identifier(schema_name(device_id))


def owner_role(device_id: str) -> sql.Identifier:
    """The owner role ota_<device_id>_owner as a quoted identifier."""
    return sql.Identifier(schema_name(device_id) + "_owner")


def app_role(device_id: str) -> sql.Identifier:
    """The app role ota_<device_id>_app as a quoted identifier."""
    return sql.Identifier(schema_name(device_id) + "_app")


def collection_prefix(device_id: str) -> str:
    """The Qdrant collection prefix ota_<device_id>_mem_. Raises ValueError if invalid."""
    return schema_name(device_id) + "_mem_"


def scratch_database_name() -> str:
    """A random scratch database name with the ota_scratch_ prefix."""
    return SCRATCH_PREFIX + secrets.token_hex(8)


def scratch_collection_name() -> str:
    """A random scratch Qdrant collection name with the ota_scratch_ prefix."""
    return SCRATCH_PREFIX + secrets.token_hex(8)
