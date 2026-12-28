from __future__ import annotations

import json as json
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from pathlib import Path

from branespace.app.services.governance.connections import (
    create_connection,
    disable_connection,
    update_connection,
)
from branespace.app.services.governance.connections.catalog.client_options import (
    RemoteToolClientOptionsCatalog,
    RemoteToolClientOptionsConflict,
    RemoteToolClientOptionsUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionOrigin,
    connection_updated_payload,
)
from tests.support.extensions.mcp_gateway import load_gateway
from tests.support.extensions.runtime_loading import borrowed_mount
from tests.support.substrate.home import sqlite_storage_provider

OWNER = "ai.branespace.integration.mcp"
ENDPOINT = "https://mcp.example/endpoint"


def _mount(case, runtime):
    return borrowed_mount(
        case.runtime, home=case.home, loading_result=runtime, source_roots=case.roots
    )


class RemoteClientOptionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ExitStack() as cleanup:
            cls.root = Path(cleanup.enter_context(tempfile.TemporaryDirectory())).resolve()
            cls.runtime, _ = load_gateway(cls.root, include_sources=True)
            cleanup.callback(cls.runtime.close)
            cls.home, cls.roots = cls.root / "home", (cls.root / "plugins",)
            cls.cleanup = cleanup.pop_all()

    @classmethod
    def tearDownClass(cls):
        cls.cleanup.close()

    def setUp(self):
        self.now = [10.0]
        catalogs = self.enterContext(ExitStack())
        self.mounted = self.enterContext(_mount(self, self.runtime))
        self.catalog = catalogs.enter_context(closing(self.new_catalog()))
        self.connection = self.create()
        self.query = {
            "source_id": OWNER + ".source.public",
            "connection_id": self.connection.connection_id,
        }

    def new_catalog(self):
        return RemoteToolClientOptionsCatalog(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            monotonic=lambda: self.now[0],
        )

    def create(self, *, static=False):
        return create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=OWNER + (".static_bearer" if static else ".public"),
            display_name="Disposable MCP",
            settings={"endpoint": ENDPOINT},
            secret_refs={"bearer_token": "env:MCP_TEST_BEARER_DO_NOT_READ"} if static else {},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def select(self, snapshot, **overrides):
        return self.catalog.resolve(
            **(
                {
                    **self.query,
                    "remote_client_options_snapshot_id": snapshot.remote_client_options_snapshot_id,
                    "option_id": snapshot.options[0].option_id,
                }
                | overrides
            )
        )

    def test_connection_change_disablement_and_other_connection_stale_the_selection(self):
        snapshot = self.catalog.issue(**self.query)
        other = self.create()
        with self.assertRaises(RemoteToolClientOptionsConflict):
            self.select(snapshot, connection_id=other.connection_id)
        update_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Disposable MCP",
            settings={"endpoint": "https://mcp.example/changed"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with self.assertRaises(RemoteToolClientOptionsConflict):
            self.select(snapshot)
        current = self.catalog.issue(**self.query)
        disable_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            connection_id=self.connection.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.select(current)

    def test_same_content_event_stales_the_snapshot_even_with_identical_timestamp(self):
        snapshot = self.catalog.issue(**self.query)
        with closing(connect_database(database_path(self.home))) as database:
            record, revision = SQLiteConnectionStore(database).get_active_with_event_revision(
                self.connection.connection_id
            )
            payload = connection_updated_payload(
                connection_id=record.connection_id,
                display_name=record.display_name,
                connection_type_id=record.connection_type_id,
                declaring_plugin_id=record.declaring_plugin_id,
                connection_type_digest=record.connection_type_digest,
                settings=record.settings,
                secret_refs=record.secret_refs,
                origin=ConnectionOrigin("cli", "trusted_local_command"),
            )
            SQLiteEventStore(database).append(
                event_type=CONNECTION_UPDATED_EVENT_TYPE,
                actor_id=None,
                source=CONNECTION_EVENT_SOURCE,
                payload=payload,
            )
            database.commit()
            after, current = SQLiteConnectionStore(database).get_active_with_event_revision(
                record.connection_id
            )
            self.assertEqual(record, after)
            self.assertGreater(current, revision)
        with self.assertRaises(RemoteToolClientOptionsConflict):
            self.select(snapshot)

    def _catalog_for(self, mounted):
        return RemoteToolClientOptionsCatalog(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=mounted,
        )

    @contextmanager
    def _changed_catalog(self, runtime):
        with _mount(self, runtime) as mounted, closing(self._catalog_for(mounted)) as catalog:
            yield catalog

    def test_missing_or_duplicated_retained_roles_cannot_supply_client_options(self):
        for name in (
            "provider_handlers",
            "provider_contract_sidecars",
            "activated_manifest_digests",
        ):
            values = getattr(self.runtime, name)
            for replacement in (values[:-1], values + (values[-1],)):
                changed = replace(self.runtime, **{name: replacement})
                with (
                    self._changed_catalog(changed) as catalog,
                    self.subTest(name=name, count=len(replacement)),
                    self.assertRaises(RemoteToolClientOptionsUnavailable),
                ):
                    catalog.issue(**self.query)


class ClientOptionsFixture:
    @classmethod
    def setUpClass(cls):
        RemoteClientOptionsTests.setUpClass()
        cls.addClassCleanup(RemoteClientOptionsTests.tearDownClass)

    def setUp(self):
        self.f = RemoteClientOptionsTests()
        self.f.addCleanup = self.enterContext(ExitStack()).callback
        self.f.setUp()


if __name__ == "__main__":
    unittest.main()
