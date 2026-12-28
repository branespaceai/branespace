from __future__ import annotations

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.connections import create_connection, disable_connection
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
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.remote.sources import (
    CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
    REMOTE_SOURCE_EVENTS,
    CustomRemoteSource,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import load_gateway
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
