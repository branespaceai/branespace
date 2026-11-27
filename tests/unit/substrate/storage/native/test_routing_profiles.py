"""Native routing bridges against disposable SQLite facts, not native-engine evidence."""

import importlib
import json
import re
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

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
    new_preset_revision,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_EVENT_PREFIX,
    ROUTING_PROFILE_EVENT_SOURCE,
    ROUTING_PROFILE_FAMILY,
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

    def test_context_read_returns_the_same_evidence_without_rescanning_the_key_set(self):
        from branespace.data_layer.common.agent_custody.routing_profiles.queries import query
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.sqlite.agents.routing_presets.store import (
            SQLiteRoutingProfileStore,
        )

        store = SQLiteRoutingProfileStore(self.database, transactions=self.transactions)
        created = self.mutate(store)
        current = self.mutate(
            store, created, document=replace(self.document, display_name="Revised router")
        )
        for profile_id in (current.profile_id, new_preset_id()):
            sql, params, _ = query(dialect="sqlite", profile_id=profile_id)
            expected = [tuple(row) for row in self.database.execute(sql, params)]
            for dialect in ("sqlite", "oracle"):
                with self.subTest(profile_id=profile_id, dialect=dialect):
                    part, columns, maximum = query(
                        dialect=dialect, profile_id=profile_id, joined=True
                    )
                    joined, bindings = statement((part,), dialect=dialect, maximum_rows=maximum)
                    joined = self._sql(joined)
                    actual = [
                        (
                            row["record_role"].removeprefix("rp_"),
                            row["record_key"],
                            row["record_position"],
                            *(row["rp_" + name] for name in columns),
                        )
                        for row in self.database.execute(joined, bindings)
                    ]
                    self.assertCountEqual(expected, actual)
                    plan = self.database.execute("EXPLAIN QUERY PLAN " + joined, bindings)
                    self.assertLessEqual(
                        sum("SCAN routing_keys" in row["detail"] for row in plan), 1
                    )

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

    def test_current_unprojected_event_is_not_silently_ignored(self):
        for dialect, prefix in _ADAPTERS:
            with self.subTest(adapter=dialect), self.native(dialect, prefix) as (store, _, _):
                current = self.mutate(store)
                self.database.execute("SAVEPOINT fixture_corruption")
                try:
                    self.database.execute(
                        "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES (?,?,?,?,?)",
                        (
                            str(uuid4()),
                            "fixture.invalid",
                            "fixture",
                            ROUTING_PROFILE_EVENT_SOURCE,
                            json.dumps({"profile_id": current.profile_id}),
                        ),
                    )
                    with self.assertRaises(ValueError):
                        store.get(current.profile_id)
                finally:
                    self.database.execute("ROLLBACK TO fixture_corruption")
                    self.database.execute("RELEASE fixture_corruption")

    def test_append_hook_failure_rolls_back_event_and_projection_before_outer_commit(self):
        for dialect, prefix in _ADAPTERS:
            with self.subTest(adapter=dialect), self.native(dialect, prefix) as (store, _, _):
                current = self.mutate(store)
                prospective = replace(
                    current,
                    revision=new_preset_revision(),
                    document=replace(self.document, display_name="Interrupted"),
                )
                original = RoutingProfileFields.save
                before = dict(
                    self.database.execute(
                        "SELECT * FROM routing_profiles WHERE profile_id=?", (current.profile_id,)
                    ).fetchone()
                )
                count = self.database.execute("SELECT count(*) FROM events").fetchone()[0]

                def fail(fields, record, event_id, original=original):
                    original(fields, record, event_id)
                    raise RuntimeError("fixture write interrupted")

                # The append owner must undo its event and projection even when
                # the outer command catches the error and commits other work.
                with self.transactions.transaction():
                    with (
                        patch.object(RoutingProfileFields, "save", fail),
                        self.assertRaisesRegex(RuntimeError, "fixture write interrupted"),
                    ):
                        self.events.append(
                            event_type=ROUTING_PROFILE_EVENT_PREFIX + "replaced",
                            actor_id="fixture",
                            source=ROUTING_PROFILE_EVENT_SOURCE,
                            payload={
                                "family": ROUTING_PROFILE_FAMILY,
                                "profile_id": current.profile_id,
                                "previous_revision": current.revision,
                                "command_origin": "local.cli",
                                "record": prospective.payload,
                            },
                        )
                    after = dict(
                        self.database.execute(
                            "SELECT * FROM routing_profiles WHERE profile_id=?",
                            (current.profile_id,),
                        ).fetchone()
                    )
                    self.assertEqual(after, before)
                    self.assertEqual(
                        self.database.execute("SELECT count(*) FROM events").fetchone()[0], count
                    )
                    self.assertEqual(store.get(current.profile_id), current)
                self.assertEqual(store.get(current.profile_id), current)
