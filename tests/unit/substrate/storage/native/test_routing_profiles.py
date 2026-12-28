"""Native routing bridges against disposable SQLite facts, not native-engine evidence."""

import importlib
import re
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.routing_presets.fields import RoutingProfileFields
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    AgentRunCompositionPresetDocument,
    new_preset_id,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    RoutingProfileCandidate,
    RoutingProfileDocument,
)
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands

_TIME = "2026-10-01T12:00:00.000Z"
_ADAPTERS = (("oracle", "Oracle"), ("mysql", "MySQL"), ("sqlserver", "SQLServer"))


class _FixtureTransactions:
    """Exercise bridge snapshot/savepoint ownership with real disposable transactions."""

    def __init__(self, connection):
        self._connection = connection
        self.savepoints = 0

    def require_readable(self, connection):
        if connection is not self._connection or not connection.in_transaction:
            raise ValueError("Fixture read requires its coherent transaction.")

    require_writable = require_readable

    def coherent_read(self):
        return (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection)
        )

    @contextmanager
    def savepoint(self):
        self.require_writable(self._connection)
        self.savepoints += 1
        name = f"routing_fixture_{self.savepoints}"
        self._connection.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            self._connection.execute(f"ROLLBACK TO {name}")
            raise
        finally:
            self._connection.execute(f"RELEASE {name}")


class NativeRoutingCurrentProjectionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        initialize_selected_core(home)
        self.database = connect_existing_database(database_path(home))
        self.addCleanup(self.database.close)
        self.transactions = SQLiteUnitOfWork(self.database)
        self.events = SQLiteEventStore(self.database)
        target = (
            AgentRunCompositionPresetService(
                presets=SQLiteAgentRunCompositionPresetStore(self.database),
                events=self.events,
                transactions=self.transactions,
            )
            .create(
                preset_id=new_preset_id(),
                document=AgentRunCompositionPresetDocument(
                    "Basic",
                    "fixture.basic",
                    "fixture.basic.plugin",
                    "fixture.model",
                    "fixture.model.plugin",
                    "synthetic",
                ),
                timestamp=_TIME,
                command_origin="local.cli",
                actor_id="fixture",
            )
            .record
        )
        self.document = RoutingProfileDocument(
            display_name="Route",
            router_provider_id="fixture.router",
            router_plugin_id="fixture.router.plugin",
            router_manifest_digest="sha256:" + "1" * 64,
            router_runtime_artifact_revision="sha256:" + "2" * 64,
            router_settings_revision=None,
            candidates=(
                RoutingProfileCandidate(
                    "basic",
                    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
                    target.preset_id,
                    target.revision,
                    "Short answers",
                ),
            ),
            fallback_alias="basic",
        )

    @staticmethod
    def _sql(statement):
        statement = re.sub(r"%\(([A-Za-z0-9_]+)\)s", r":\1", statement)
        statement = re.sub(
            r"OFFSET 0 ROWS FETCH NEXT (\d+|:[A-Za-z0-9_]+) ROWS ONLY",
            r"LIMIT \1",
            statement,
            flags=re.I,
        )
        statement = re.sub(
            r"FETCH FIRST (\d+|:[A-Za-z0-9_]+) ROWS? ONLY", r"LIMIT \1", statement, flags=re.I
        )
        statement = re.sub(
            r"([A-Za-z_]+)\.routing_profile_id",
            r"json_extract(\1.payload_json,'$.profile_id')",
            statement,
        )
        return statement.replace(" FROM dual", "")

    @contextmanager
    def native(self, dialect, prefix):
        module = importlib.import_module(f"branespace.data_layer.{dialect}.agents.profiles.routing")
        queries = []
        fields = RoutingProfileFields(self.database)
        transactions = _FixtureTransactions(self.database)

        def rows(connection, statement, parameters):
            self.assertIs(connection, self.database)
            values = tuple(
                dict(row) for row in connection.execute(self._sql(statement), parameters)
            )
            queries.append((statement, len(values)))
            yield from values

        def execute(connection, statement, parameters):
            self.assertIs(connection, self.database)
            return connection.execute(self._sql(statement), parameters).rowcount

        with (
            patch.object(module, "RoutingProfileFields", return_value=fields),
            patch.object(module, "iter_rows", rows),
            patch.object(module, "execute", execute),
        ):
            store = getattr(module, prefix + "RoutingProfileStore")(self.database, transactions)
            yield store, queries, transactions

    def mutate(self, store, current=None, *, operation=None, document=None):
        return (
            RoutingProfileCommands(
                profiles=store, events=self.events, transactions=self.transactions
            )
            .mutate(
                operation=operation or ("create" if current is None else "replace"),
                profile_id=new_preset_id() if current is None else current.profile_id,
                document=self.document if document is None else document,
                expected_revision=None if current is None else current.revision,
                timestamp=_TIME,
                command_origin="local.cli",
                actor_id="fixture",
            )
            .record
        )

    def test_lifecycle_and_current_reads_do_not_replay_history(self):
        for dialect, prefix in _ADAPTERS:
            with (
                self.subTest(adapter=dialect),
                self.native(dialect, prefix) as (store, queries, transactions),
            ):
                current = self.mutate(store)
                queries.clear()
                self.assertEqual(store.get(current.profile_id), current)
                self.assertEqual(len(queries), 1)
                self.assertLessEqual(queries[0][1], 8)
                with patch.object(
                    store, "_canonical", side_effect=AssertionError("current path replayed history")
                ):
                    for number in range(99):
                        current = self.mutate(
                            store,
                            current,
                            document=replace(self.document, display_name=f"Route {number}"),
                        )
                    queries.clear()
                    self.assertEqual(store.get(current.profile_id), current)
                    self.assertEqual(len(queries), 1)
                    self.assertLessEqual(queries[0][1], 8)
                    self.assertIn(current, store.list_records(limit=101))
                    self.assertTrue(queries)
                    deleted = self.mutate(store, current, operation="delete")
                    self.assertEqual(store.get(current.profile_id), deleted)
                    self.assertNotIn(deleted, store.list_records(limit=101))
                    self.assertIn(deleted, store.list_records(limit=101, include_deleted=True))
                self.assertEqual(transactions.savepoints, 101)

    def test_missing_current_projection_or_head_fails_closed(self):
        for dialect, prefix in _ADAPTERS:
            with self.subTest(adapter=dialect), self.native(dialect, prefix) as (store, _, _):
                current = self.mutate(store)
                for table in ("routing_profiles", "routing_profile_heads"):
                    with self.subTest(table=table):
                        self.database.execute("SAVEPOINT fixture_corruption")
                        try:
                            self.database.execute(
                                f"DELETE FROM {table} WHERE profile_id=?", (current.profile_id,)
                            )
                            with self.assertRaises(ValueError):
                                store.get(current.profile_id)
                        finally:
                            self.database.execute("ROLLBACK TO fixture_corruption")
                            self.database.execute("RELEASE fixture_corruption")
