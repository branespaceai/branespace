from __future__ import annotations

import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.connections import create_connection, disable_connection
from branespace.app.services.governance.connections.catalog.client_options import (
    RemoteToolClientOptionsCatalog,
    RemoteToolClientOptionsUnavailable,
)
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommandError,
    CustomRemoteSourceConflict,
    create_custom_remote_source,
    delete_custom_remote_source,
    disable_custom_remote_source,
    read_custom_remote_source,
    update_custom_remote_source,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.connections.remote_sources import (
    RemoteSourceCompareAndSetError,
    RemoteSourcePersistenceError,
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
)
from branespace.kernel.domain.tools.remote.sources import (
    CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
    REMOTE_SOURCE_EVENT_SOURCE,
    REMOTE_SOURCE_EVENTS,
    CustomRemoteSource,
    remote_source_event_payload,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import load_gateway
from tests.support.extensions.runtime_loading import borrowed_mount
from tests.support.substrate.home import sqlite_storage_provider


class CustomRemoteSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ExitStack() as cleanup:
            cls.root = Path(cleanup.enter_context(tempfile.TemporaryDirectory())).resolve()
            cls.runtime, _ = load_gateway(cls.root, include_sources=True)
            cleanup.enter_context(cls.runtime)
            cls.home, cls.roots = cls.root / "home", (cls.root / "plugins",)
            cls.contents = {
                facet.payload["authentication_class"]: {
                    key: value for key, value in facet.payload.items() if key != "source_id"
                }
                | {"schema_id": CUSTOM_REMOTE_SOURCE_SCHEMA_ID}
                for owner in cls.runtime.function_tool_contributions
                for facet in owner.remote_sources
            }
            cls.cleanup = cleanup.pop_all()

    @classmethod
    def tearDownClass(cls):
        cls.cleanup.close()

    def setUp(self):
        self.connection = self.new_connection()
        self.base = {
            "storage_provider": sqlite_storage_provider(self.home),
            "home": self.home,
            "command_origin": "local.cli",
        }
        self.content = dict(self.contents["none"])

    def new_connection(self, *, static=False):
        content = self.contents["static_bearer" if static else "none"]
        return create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=content["connection_type_id"],
            display_name="Disposable custom source",
            settings={"endpoint": "https://mcp.example/private-endpoint"},
            secret_refs={"bearer_token": "env:CUSTOM_SOURCE_TEST_TOKEN_DO_NOT_READ"}
            if static
            else {},
            command_origin="local.cli",
        )

    def create(self, **changes):
        return create_custom_remote_source(
            **(
                self.base
                | {
                    "plugin_source_roots": self.roots,
                    "content": self.content,
                    "connection_id": self.connection.connection_id,
                }
                | changes
            )
        )

    def update(self, source, **changes):
        return update_custom_remote_source(
            **(
                self.base
                | {
                    "plugin_source_roots": self.roots,
                    "content": self.content,
                    "connection_id": source.connection_id,
                    "source_brane_id": source.source_brane_id,
                    "expected_revision": source.revision,
                }
                | changes
            )
        )

    def read(self, source):
        return read_custom_remote_source(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            source_brane_id=source.source_brane_id,
        )

    def database(self):
        return closing(connect_database(database_path(self.home)))

    def test_create_reopen_exact_brane_event_relation_and_metadata_only_content(self):
        static = self.new_connection(static=True)
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("source management did DNS")):
            source = self.create(
                connection_id=static.connection_id, content=self.contents["static_bearer"]
            )
            self.assertEqual(self.read(source), source)
        self.assertEqual(last_event_sequence(self.home), before + 1)
        with self.database() as database:
            brane = SQLiteBraneStore(database).get_brane(source.source_brane_id)
            event = SQLiteEventStore(database).get_event(brane.source_event_id)
            relation = SQLiteRelationStore(database).get_relation(source.relation_id)
            self.assertEqual(brane.brane_type, CUSTOM_REMOTE_SOURCE_SCHEMA_ID)
            self.assertEqual(event.event_type, REMOTE_SOURCE_EVENTS[0])
            self.assertEqual(event.payload["content"], source.content.payload)
            self.assertEqual(event.payload["source_binding_digest"], source.binding.digest)
            self.assertEqual(relation.participants, source.relation_participants)
            self.assertEqual(relation.source_event_id, event.id)
            self.assertLess(
                SQLiteEventStore(database).get_event(source.connection_created_event_id).sequence,
                event.sequence,
            )
            raw = database.execute(
                "SELECT payload_json FROM events WHERE id = ?", (event.id,)
            ).fetchone()[0]
        self.assertNotIn("private-endpoint", raw)
        self.assertNotIn("CUSTOM_SOURCE_TEST_TOKEN", raw)

    def test_replace_advances_same_content_revision_and_atomically_retargets_relation(self):
        source = self.create()
        with self.database() as database:
            first = SQLiteRelationStore(database).get_relation(source.relation_id).source_event_id
        second = self.update(source)
        self.assertNotEqual(source.binding.digest, second.binding.digest)
        with self.database() as database:
            self.assertEqual(
                SQLiteRelationStore(database).get_relation(source.relation_id).source_event_id,
                first,
            )
        other = self.new_connection()
        third = self.update(second, connection_id=other.connection_id)
        self.assertNotEqual(second.relation_digest, third.relation_digest)
        self.assertEqual(third.revision, 3)
        with self.database() as database:
            self.assertEqual(
                SQLiteRelationStore(database).get_relation(third.relation_id).participants,
                third.relation_participants,
            )
            self.assertEqual(
                len(SQLiteRelationStore(database).list_relations_for_brane(third.source_brane_id)),
                1,
            )
        before = last_event_sequence(self.home)
        with self.assertRaises(CustomRemoteSourceConflict):
            self.update(source)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_two_writers_share_one_canonical_revision_fence(self):
        source = self.create()
        barrier = threading.Barrier(2)

        def update(name):
            barrier.wait(timeout=5)
            try:
                return self.update(source, content=self.content | {"public_name": name})
            except CustomRemoteSourceConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update, ("Writer one", "Writer two")))
        self.assertEqual(results.count("conflict"), 1)
        self.assertEqual(sum(type(result) is CustomRemoteSource for result in results), 1)
        self.assertEqual(self.read(source).revision, 2)

    def test_disable_delete_and_rebuild_preserve_terminal_state_and_identity(self):
        source = self.create()
        disabled = disable_custom_remote_source(
            **self.base, source_brane_id=source.source_brane_id, expected_revision=1
        )
        before = last_event_sequence(self.home)
        with self.assertRaises(CustomRemoteSourceCommandError):
            self.update(disabled)
        deleted = delete_custom_remote_source(
            **self.base, source_brane_id=source.source_brane_id, expected_revision=2
        )
        self.assertEqual(last_event_sequence(self.home), before + 1)
        for operation in (delete_custom_remote_source, disable_custom_remote_source):
            with self.assertRaises(CustomRemoteSourceCommandError):
                operation(**self.base, source_brane_id=source.source_brane_id, expected_revision=3)
        disable_connection(**self.base, connection_id=source.connection_id)
        before = last_event_sequence(self.home)
        with self.database() as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteSourceStore(database, transactions=transactions)
            with transactions.transaction():
                database.execute(
                    "DELETE FROM agent_tool_remote_sources WHERE source_brane_id = ?",
                    (source.source_brane_id,),
                )
                database.execute("DELETE FROM relations WHERE id = ?", (source.relation_id,))
                database.execute("DELETE FROM branes WHERE id = ?", (source.source_brane_id,))
            with transactions.transaction() as scope:
                self.assertEqual(
                    store.rebuild(scope=scope, source_brane_id=source.source_brane_id), deleted
                )
            with (
                transactions.transaction() as scope,
                self.assertRaises(RemoteSourceCompareAndSetError),
            ):
                store.create(scope=scope, source=source)
        self.assertEqual(self.read(source), deleted)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_projection_relation_and_adjacency_tampering_fail_closed_and_rebuild_from_events(self):
        source = self.create()
        for sql, args in (
            (
                "UPDATE agent_tool_remote_sources SET state = 'disabled' WHERE source_brane_id = ?",
                (source.source_brane_id,),
            ),
            (
                "UPDATE relation_participants SET target_id = ? WHERE relation_id = ? AND position = 2",
                (str(uuid.uuid4()), source.relation_id),
            ),
            ("DELETE FROM relation_adjacency WHERE relation_id = ?", (source.relation_id,)),
        ):
            with self.subTest(sql=sql), self.database() as database:
                transactions = SQLiteUnitOfWork(database)
                store = SQLiteRemoteSourceStore(database, transactions=transactions)
                with transactions.transaction():
                    database.execute(sql, args)
                with self.assertRaises(CustomRemoteSourceCommandError):
                    self.read(source)
                with transactions.transaction() as scope:
                    self.assertEqual(
                        store.rebuild(scope=scope, source_brane_id=source.source_brane_id), source
                    )
            self.assertEqual(self.read(source), source)

    def test_relation_failure_rolls_back_event_and_partial_brane_even_when_caught(self):
        before = last_event_sequence(self.home)
        with patch.object(
            SQLiteRelationStore,
            "create_relation",
            side_effect=ValueError("private fixture failure"),
        ):
            with self.assertRaises(CustomRemoteSourceCommandError) as raised:
                self.create()
            self.assertNotIn("private", str(raised.exception))
        self.assertEqual(last_event_sequence(self.home), before)
        source = self.create()
        other = self.new_connection()
        before = last_event_sequence(self.home)
        with self.database() as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteSourceStore(database, transactions=transactions)
            replacement = replace(
                source,
                revision=2,
                connection_id=other.connection_id,
                connection_created_event_id=store.connection_creation_event_id(other.connection_id),
            )
            with transactions.transaction() as scope:
                with (
                    patch.object(
                        SQLiteRelationStore, "create_relation", side_effect=ValueError("fixture")
                    ),
                    self.assertRaises(RemoteSourcePersistenceError),
                ):
                    store.compare_and_set(scope=scope, expected=source, replacement=replacement)
                self.assertEqual(store.get(source.source_brane_id), source)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_wrong_declaration_authentication_field_and_disabled_connection_publish_nothing(self):
        before = last_event_sequence(self.home)
        for change in (
            {"endpoint_setting_field": "missing"},
            {"connection_type_declaration_digest": "sha256:" + "0" * 64},
            {"authentication_class": "static_bearer"},
            {"endpoint": "https://unexpected.example/"},
        ):
            with self.subTest(change=change), self.assertRaises(CustomRemoteSourceCommandError):
                self.create(content=self.content | change)
        self.assertEqual(last_event_sequence(self.home), before)
        disable_connection(**self.base, connection_id=self.connection.connection_id)
        before = last_event_sequence(self.home)
        with self.assertRaises(CustomRemoteSourceCommandError):
            self.create()
        self.assertEqual(last_event_sequence(self.home), before)

    def test_untrusted_origin_rejects_before_body_or_home_access(self):
        for origin in (None, "plugin", "agent", ""):
            with (
                self.subTest(origin=origin),
                patch(
                    "branespace.app.services.governance.connections.catalog.sources.resolve_home",
                    side_effect=AssertionError("home accessed"),
                ),
                self.assertRaises(CustomRemoteSourceCommandError),
            ):
                self.create(command_origin=origin, home=object(), content=object())

    def test_custom_source_selection_fences_revision_relation_and_disabled_state(self):
        source = self.create()
        mounted = self.enterContext(
            borrowed_mount(
                self.runtime, home=self.home, loading_result=self.runtime, source_roots=self.roots
            )
        )
        catalog = RemoteToolClientOptionsCatalog(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=mounted,
        )
        self.addCleanup(catalog.close)
        query = {"source_id": source.source_brane_id, "connection_id": source.connection_id}
        with patch("socket.getaddrinfo", side_effect=AssertionError("options did DNS")):
            snapshot = catalog.issue(**query)
            selected = catalog.resolve(
                **query,
                remote_client_options_snapshot_id=snapshot.remote_client_options_snapshot_id,
                option_id=snapshot.options[0].option_id,
            )
            self.assertEqual(selected.source_binding, source.binding)
            updated = self.update(source)
            with self.assertRaises(RemoteToolClientOptionsUnavailable):
                catalog.resolve(
                    **query,
                    remote_client_options_snapshot_id=snapshot.remote_client_options_snapshot_id,
                    option_id=snapshot.options[0].option_id,
                )
            other = self.new_connection()
            self.update(updated, connection_id=other.connection_id)
            with self.assertRaises(RemoteToolClientOptionsUnavailable):
                catalog.issue(**query)
            query["connection_id"] = other.connection_id
            current = catalog.issue(**query)
            disable_custom_remote_source(
                **self.base, source_brane_id=source.source_brane_id, expected_revision=3
            )
            with self.assertRaises(RemoteToolClientOptionsUnavailable):
                catalog.resolve(
                    **query,
                    remote_client_options_snapshot_id=current.remote_client_options_snapshot_id,
                    option_id=current.options[0].option_id,
                )

    def test_ambiguous_connection_creation_and_forged_source_history_cannot_rebuild(self):
        source = self.create()
        with self.database() as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteSourceStore(database, transactions=transactions)
            event = SQLiteEventStore(database).get_event(source.connection_created_event_id)
            with transactions.transaction():
                SQLiteEventStore(database).append(
                    event_type=CONNECTION_CREATED_EVENT_TYPE,
                    source=CONNECTION_EVENT_SOURCE,
                    actor_id=None,
                    payload=event.payload,
                )
            with (
                transactions.transaction() as scope,
                self.assertRaises(RemoteSourcePersistenceError),
            ):
                store.rebuild(scope=scope, source_brane_id=source.source_brane_id)
        self.connection = self.new_connection()
        source = self.create()
        with self.database() as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteSourceStore(database, transactions=transactions)
            first = SQLiteBraneStore(database).get_brane(source.source_brane_id).source_event_id
            fact = dict(SQLiteEventStore(database).get_event(first).payload)
            fact.update(expected_revision=1, revision=3)
            before = dict(
                database.execute(
                    "SELECT * FROM agent_tool_remote_sources WHERE source_brane_id = ?",
                    (source.source_brane_id,),
                ).fetchone()
            )
            with transactions.transaction():
                SQLiteEventStore(database).append(
                    event_type=REMOTE_SOURCE_EVENTS[1],
                    source=REMOTE_SOURCE_EVENT_SOURCE,
                    actor_id=None,
                    payload=fact,
                )
            with (
                transactions.transaction() as scope,
                self.assertRaises(RemoteSourcePersistenceError),
            ):
                store.rebuild(scope=scope, source_brane_id=source.source_brane_id)
            self.assertEqual(
                dict(
                    database.execute(
                        "SELECT * FROM agent_tool_remote_sources WHERE source_brane_id = ?",
                        (source.source_brane_id,),
                    ).fetchone()
                ),
                before,
            )

        # A valid-shaped source fact cannot bind a connection created later.
        future_event_id = str(uuid.uuid4())
        future = replace(
            source,
            source_brane_id=str(uuid.uuid4()),
            revision=1,
            connection_id="conn_" + uuid.uuid4().hex,
            connection_created_event_id=future_event_id,
        )
        kind, payload = remote_source_event_payload(None, future)
        with self.database() as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteSourceStore(database, transactions=transactions)
            events = SQLiteEventStore(database)
            connection_fact = dict(events.get_event(source.connection_created_event_id).payload)
            connection_fact["connection_id"] = future.connection_id
            with transactions.transaction():
                events.append(
                    event_type=kind,
                    source=REMOTE_SOURCE_EVENT_SOURCE,
                    actor_id=None,
                    payload=payload,
                )
                with patch(
                    "branespace.data_layer.sqlite.substrate.events.store.uuid.uuid4",
                    return_value=uuid.UUID(future_event_id),
                ):
                    events.append(
                        event_type=CONNECTION_CREATED_EVENT_TYPE,
                        source=CONNECTION_EVENT_SOURCE,
                        actor_id=None,
                        payload=connection_fact,
                    )
            with (
                transactions.transaction() as scope,
                self.assertRaises(RemoteSourcePersistenceError),
            ):
                store.rebuild(scope=scope, source_brane_id=future.source_brane_id)
            self.assertIsNone(SQLiteBraneStore(database).get_brane(future.source_brane_id))
