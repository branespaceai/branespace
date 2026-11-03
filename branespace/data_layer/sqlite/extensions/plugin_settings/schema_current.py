from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSchemaArtifact,
)
from branespace.kernel.ports.extensions.plugin_settings import (
    PluginSettingsSchemaActivationResolver,
)


class SQLitePluginSettingsSchemaCurrentReader:
    """Read schema activation facts from the caller's active transaction."""

    def __init__(
        self,
        *,
        connection: sqlite3.Connection,
        resolver: PluginSettingsSchemaActivationResolver,
    ) -> None:
        self._connection = connection
        self._resolver = resolver

    def __call__(self) -> PluginSettingsSchemaArtifact | None:
        if not self._connection.in_transaction:
            return None
        try:
            facts = SQLitePluginLifecycleStore(self._connection).current_activation_facts()
            return self._resolver(
                lifecycle_records=tuple(item.lifecycle for item in facts),
                activation_events=tuple(
                    item.activation_event for item in facts if item.activation_event is not None
                ),
            )
        except Exception:
            return None


def read_current_plugin_settings_schema(
    path: Path,
    *,
    resolver: PluginSettingsSchemaActivationResolver,
) -> PluginSettingsSchemaArtifact | None:
    """Read one coherent lifecycle/event snapshot from the live database."""

    try:
        with closing(connect_readonly_database(path)) as connection:
            connection.execute("BEGIN")
            try:
                return SQLitePluginSettingsSchemaCurrentReader(
                    connection=connection,
                    resolver=resolver,
                )()
            finally:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
    except OSError, sqlite3.Error:
        return None
