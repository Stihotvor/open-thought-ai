"""Write the settings row. A fixed column allowlist, bind parameters, no token columns."""

from collections.abc import Mapping

from sqlalchemy import Connection, text

COLUMNS = (
    "language",
    "voice",
    "system_prompt",
    "volume",
    "retention_days",
    "memory_retention_days",
    "speech_cap_s",
)
SELECT_SQL = (
    "SELECT language, voice, system_prompt, volume, retention_days, "
    "memory_retention_days, speech_cap_s FROM settings WHERE id FOR UPDATE"
)


def update_settings(conn: Connection, values: Mapping[str, str | int]) -> list[str]:
    """Update the columns whose value differs; return their names (column order).

    Raises ValueError for a name outside the allowlist. No change means no UPDATE.
    """
    if not set(values) <= set(COLUMNS):
        raise ValueError("column not allowed")
    row = conn.execute(text(SELECT_SQL)).mappings().first()
    if row is None:
        raise LookupError("settings row missing")
    changed = [name for name in COLUMNS if name in values and row[name] != values[name]]
    if changed:
        assignments = ", ".join(f"{name} = :{name}" for name in changed)
        sql = f"UPDATE settings SET {assignments}, updated_at = now() WHERE id"  # nosec B608
        conn.execute(text(sql), {name: values[name] for name in changed})
    return changed
