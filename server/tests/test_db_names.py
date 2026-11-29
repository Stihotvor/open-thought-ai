"""Schema names (alembic-migrations T1): DEVICE_ID check and the quoted schema name."""

import pytest

from ota_server.db.names import app_role, owner_role, quoted_schema_name, schema_name


@pytest.mark.parametrize("value", ["", "a" * 41, "Abc", 'a"b'])
def test_invalid_device_id_is_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        schema_name(value)


def test_valid_device_id_gives_quoted_schema_name() -> None:
    assert quoted_schema_name("abc_1").as_string() == '"ota_abc_1"'


def test_forty_character_device_id_is_accepted() -> None:
    device_id = "abcdefghijklmnopqrstuvwxyz0123456789_abc"
    assert len(device_id) == 40
    assert schema_name(device_id) == "ota_" + device_id


def test_role_names_are_quoted_identifiers() -> None:
    assert owner_role("kitchen").as_string() == '"ota_kitchen_owner"'
    assert app_role("kitchen").as_string() == '"ota_kitchen_app"'


@pytest.mark.parametrize("value", ["", "a" * 41, "Abc", 'a"b'])
def test_invalid_device_id_is_rejected_for_roles(value: str) -> None:
    with pytest.raises(ValueError):
        owner_role(value)
    with pytest.raises(ValueError):
        app_role(value)


def test_collection_prefix() -> None:
    from ota_server.db.names import collection_prefix

    assert collection_prefix("kitchen") == "ota_kitchen_mem_"


@pytest.mark.parametrize("value", ["", "a" * 41, "Abc"])
def test_collection_prefix_rejects_invalid_device_id(value: str) -> None:
    from ota_server.db.names import collection_prefix

    with pytest.raises(ValueError):
        collection_prefix(value)


def test_scratch_names_have_prefix_and_differ() -> None:
    from ota_server.db.names import scratch_collection_name, scratch_database_name

    for fn in (scratch_database_name, scratch_collection_name):
        first, second = fn(), fn()
        assert first.startswith("ota_scratch_")
        assert second.startswith("ota_scratch_")
        assert first != second
