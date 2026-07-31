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
