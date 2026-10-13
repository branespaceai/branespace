from __future__ import annotations

from branespace.data_layer.sqlite.database.manager import (
    load_migrations,
)


def seed_event(connection) -> str:
    connection.execute(
        """
        INSERT INTO events (id, event_type, source, payload_json)
        VALUES (?, ?, ?, ?)
        """,
        ("event-1", "kernel.test", "test", "{}"),
    )
    return "event-1"


def expected_migration_versions() -> list[str]:
    return [migration.version for migration in load_migrations()]


def bind_preparation_test_store(test, home, connection):
    """Admit only an intentionally mutable event-reader fixture, never Core startup."""
    from unittest.mock import patch
    from uuid import uuid4

    from branespace.data_layer.sqlite.database.manager import database_path
    from branespace.data_layer.sqlite.extensions.configuration.composition import (
        SQLitePluginConfigurationProvider,
    )
    from branespace.data_layer.sqlite.runtime.initialization import (
        _HEADER_CHECKSUM,
        _HEADER_SQL,
        read_core_storage_header,
    )
    from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

    class MutableEventFixtureHistory:
        """Only isolate event parsing; this fixture cannot represent admitted recovery."""

        def __init__(self, connection, transactions):
            self.connection = connection

        def require_current(self, expected_history):
            if expected_history is not None:
                raise AssertionError("Mutable event fixtures cannot admit a captured history.")
            identity = read_core_storage_header(self.connection)
            return CoreHistoryAdmission(identity, identity.history_id)

    for statement in _HEADER_SQL:
        connection.execute(statement)
    connection.execute(
        "INSERT INTO core_bootstrap_receipt VALUES (1, ?, ?, ?, ?, ?)",
        (str(uuid4()), str(uuid4()), str(uuid4()), "0" * 64, _HEADER_CHECKSUM),
    )
    factory = patch(
        "branespace.app.services.agents.tools.preparation.changes.plugin_configuration_storage",
        return_value=SQLitePluginConfigurationProvider(database_path(home)),
    )
    factory.start()
    test.addCleanup(factory.stop)
    # These malformed-event/cursor tests intentionally have no canonical Core
    # graph. Real history admission is exercised by the native history contracts.
    history = patch(
        "branespace.data_layer.sqlite.substrate.events.profile_preparation_changes.SQLiteHistoryReader",
        MutableEventFixtureHistory,
    )
    history.start()
    test.addCleanup(history.stop)
