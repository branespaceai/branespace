from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleValidationError,
)
from branespace.kernel.services.extensions.plugins.lifecycle import PluginLifecycleService
from tests.support.substrate.home import sqlite_schema_home


class PluginActivationCurrentProjectionTests(unittest.TestCase):
    def setUp(self):
        self.home = sqlite_schema_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.connection = self.enterContext(closing(connect_database(database_path(self.home))))
        self.lifecycle = SQLitePluginLifecycleStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.plugin_id = "ai.branespace.current"
        self.lifecycle.install(
            plugin_id=self.plugin_id,
            name="Current",
            version="1.0.0",
            source_root="/fixture",
            manifest_path="/fixture/plugin.json",
        )

    def append(self, *, plugin_id=None, event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE):
        return self.events.append(
            event_type=event_type,
            source=PLUGIN_EVENT_SOURCE,
            actor_id=None,
            payload={
                "plugin_id": plugin_id or self.plugin_id,
                "name": "Current",
                "version": "1.0.0",
                "manifest_path": "/fixture/plugin.json",
                "manifest_digest": "sha256:" + "a" * 64,
            },
        )

    def test_backfill_cannot_restore_activation_from_an_uninstalled_release(self):
        from branespace.data_layer.sqlite.extensions.plugins.store import (
            complete_activation_projection,
        )

        self.append()
        service = PluginLifecycleService(
            lifecycle=self.lifecycle,
            events=self.events,
            transactions=SQLiteUnitOfWork(self.connection),
        )
        previous = service.uninstall_plugin(plugin_id=self.plugin_id, actor_id=None)
        self.lifecycle.install(
            plugin_id=previous.plugin_id,
            name=previous.name,
            version=previous.version,
            source_root=previous.source_root,
            manifest_path=previous.manifest_path,
        )
        self.connection.execute("UPDATE plugin_lifecycle SET activation_projection_complete=0")
        complete_activation_projection(self.connection)
        self.assertIsNone(self.lifecycle.current_activation_facts()[0].activation_event)

    def test_explicit_backfill_restores_latest_failure_and_marks_complete_atomically(self):
        from branespace.data_layer.sqlite.extensions.plugins.store import (
            complete_activation_projection,
        )

        self.append()
        event = self.append(event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)
        self.connection.execute(
            "UPDATE plugin_lifecycle SET activation_event_id=NULL, "
            "activation_event_sequence=0, activation_projection_complete=0"
        )
        with (
            patch.object(
                SQLiteEventStore, "list_events_by_type", side_effect=LookupError("unavailable")
            ),
            self.assertRaises(LookupError),
        ):
            complete_activation_projection(self.connection)
        with self.assertRaises(PluginLifecycleValidationError):
            self.lifecycle.current_activation_facts()
        complete_activation_projection(self.connection)
        self.assertEqual(self.lifecycle.current_activation_facts()[0].activation_event, event)
        with patch.object(
            SQLiteEventStore, "list_events_by_type", side_effect=AssertionError("repeated backfill")
        ):
            complete_activation_projection(self.connection)

    def test_caught_unknown_savepoint_rollback_cannot_commit_stale_activation(self):
        import sqlite3

        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        initial = self.append()

        class FailedSavepointRollback:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, statement, *args, **kwargs):
                if statement == "ROLLBACK TO SAVEPOINT recipient_rejection_append":
                    raise sqlite3.OperationalError("injected rollback dispatch failure")
                return self.connection.execute(statement, *args, **kwargs)

        failed = FailedSavepointRollback(self.connection)
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            SQLiteUnitOfWork(failed).transaction(),
            patch(
                "branespace.data_layer.sqlite.substrate.events.store.project_activation_event",
                side_effect=LookupError("projection failure"),
            ),
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
        ):
            SQLiteEventStore(failed).append(
                event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload=dict(initial.payload),
            )
        with self.assertRaises(sqlite3.ProgrammingError):
            self.connection.execute("SELECT 1")
        with closing(connect_database(database_path(self.home))) as reopened:
            canonical = SQLiteEventStore(reopened).list_events_by_type(
                event_types=(
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                )
            )
            self.assertEqual(canonical, (initial,))
            self.assertEqual(
                SQLitePluginLifecycleStore(reopened).current_activation_facts()[0].activation_event,
                initial,
            )

    def test_failed_disposal_cannot_restore_connection_only_event_store_sql(self):
        import sqlite3

        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        initial = self.append()

        class FailedDisposal(sqlite3.Connection):
            close_attempts = 0
            override_authorizer_calls = 0

            def execute(self, statement, *args, **kwargs):
                if statement == "ROLLBACK TO SAVEPOINT recipient_rejection_append":
                    raise sqlite3.OperationalError("rollback dispatch unavailable")
                return super().execute(statement, *args, **kwargs)

            def set_authorizer(self, *_args):
                self.override_authorizer_calls += 1

            def close(self):
                self.close_attempts += 1
                raise sqlite3.OperationalError("disposal unavailable")

        failed = sqlite3.connect(
            database_path(self.home), factory=FailedDisposal, isolation_level=None
        )
        failed.row_factory = sqlite3.Row
        # Retiring the handle must invalidate statements already in SQLite's cache.
        failed.execute("BEGIN IMMEDIATE")
        failed.execute("COMMIT")
        failed.execute("SELECT 1")
        failed.execute("PRAGMA database_list")
        try:
            with (
                self.assertRaises(
                    (TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError)
                ),
                SQLiteUnitOfWork(failed).transaction(),
                patch(
                    "branespace.data_layer.sqlite.substrate.events.store.project_activation_event",
                    side_effect=LookupError("projection failure"),
                ),
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
            ):
                SQLiteEventStore(failed).append(
                    event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    source=PLUGIN_EVENT_SOURCE,
                    actor_id=None,
                    payload=dict(initial.payload),
                )
            self.assertEqual(failed.close_attempts, 1)
            self.assertEqual(failed.override_authorizer_calls, 0)
            for statement in ("COMMIT", "SELECT 1", "PRAGMA database_list"):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.DatabaseError):
                    failed.execute(statement)
        finally:
            sqlite3.Connection.close(failed)
        with closing(connect_database(database_path(self.home))) as reopened:
            self.assertEqual(SQLiteEventStore(reopened).head_sequence(), initial.sequence)
            self.assertEqual(
                SQLitePluginLifecycleStore(reopened).current_activation_facts()[0].activation_event,
                initial,
            )


if __name__ == "__main__":
    unittest.main()
