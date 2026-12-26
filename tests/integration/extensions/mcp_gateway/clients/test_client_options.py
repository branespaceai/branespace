from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
import uuid
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import resolve_plugin_runtime_artifact_stage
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
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import PLUGIN, load_gateway
from tests.support.extensions.runtime_loading import borrowed_mount
from tests.support.substrate.home import sqlite_storage_provider

OWNER = "ai.branespace.integration.mcp"
MODULE = "branespace.app.services.governance.connections.catalog.client_options"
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

    def test_one_client_requires_explicit_selection_and_performs_no_network_or_durable_effect(self):
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("options did DNS")):
            snapshot = self.catalog.issue(**self.query)
            self.assertEqual(len(snapshot.options), 1)
            self.assertEqual(snapshot.options[0].public_name, "MCP Gateway")
            self.assertNotIn("selected", asdict(snapshot))
            self.assertNotIn(ENDPOINT, repr(snapshot))
            for option_id in (None, "", snapshot.options[0].client_id, str(uuid.uuid4())):
                with (
                    self.subTest(option_id=option_id),
                    self.assertRaises(RemoteToolClientOptionsConflict),
                ):
                    self.select(snapshot, option_id=option_id)
            selected = self.select(snapshot)
        self.assertEqual(selected.endpoint_projection.payload["endpoint"], ENDPOINT)
        self.assertEqual(selected.source_binding.payload["origin_class"], "plugin_facet")
        self.assertEqual(
            selected.client_binding.payload["connection_type_id"],
            self.connection.connection_type_id,
        )
        self.assertGreater(selected.connection_revision, 0)
        self.assertNotIn(ENDPOINT, repr(selected))
        self.assertEqual(last_event_sequence(self.home), before)

    def test_static_source_selection_never_reads_or_exposes_the_token_reference(self):
        connection = self.create(static=True)
        query = {
            "source_id": OWNER + ".source.static_bearer",
            "connection_id": connection.connection_id,
        }
        with patch("socket.getaddrinfo", side_effect=AssertionError("options did DNS")):
            snapshot = self.catalog.issue(**query)
            selected = self.catalog.resolve(
                **query,
                remote_client_options_snapshot_id=snapshot.remote_client_options_snapshot_id,
                option_id=snapshot.options[0].option_id,
            )
        self.assertEqual(snapshot.authentication_class, "static_bearer")
        self.assertEqual(
            selected.endpoint_projection.payload["authentication_class"], "static_bearer"
        )
        self.assertNotIn("MCP_TEST_BEARER", repr(snapshot) + repr(selected))
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.catalog.issue(
                source_id=self.query["source_id"], connection_id=connection.connection_id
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

    def test_projection_only_endpoint_mutation_is_not_current_connection_evidence(self):
        with closing(connect_database(database_path(self.home))) as database:
            database.execute(
                "UPDATE connections SET settings_json = ? WHERE connection_id = ?",
                (
                    json.dumps({"endpoint": "https://mcp.example/projection-only"}),
                    self.connection.connection_id,
                ),
            )
            database.commit()
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.catalog.issue(**self.query)

    def test_expiry_capacity_and_cross_catalog_ids_never_auto_select_or_evict(self):
        snapshot = self.catalog.issue(**self.query)
        with (
            closing(self.new_catalog()) as other,
            self.assertRaises(RemoteToolClientOptionsConflict),
        ):
            other.resolve(
                **self.query,
                remote_client_options_snapshot_id=snapshot.remote_client_options_snapshot_id,
                option_id=snapshot.options[0].option_id,
            )
        for _ in range(15):
            self.catalog.issue(**self.query)
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.catalog.issue(**self.query)
        self.select(snapshot)
        self.now[0] += 60
        with self.assertRaises(RemoteToolClientOptionsConflict):
            self.select(snapshot)
        self.catalog.issue(**self.query)
        self.catalog.close()
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.catalog.issue(**self.query)

    def test_stopped_or_replaced_mounted_generation_invalidates_existing_options(self):
        snapshot = self.catalog.issue(**self.query)
        self.assertTrue(
            self.mounted._publish_bounded_onboarding_expansion(
                expected_loading_result=self.runtime, candidate_loading_result=replace(self.runtime)
            )
        )
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.select(snapshot)
        # Replacement invalidates the old publication owner. Exercise stopping
        # independently with a fresh mount of the actual loaded release.
        catalogs = self.enterContext(ExitStack())
        mounted = self.enterContext(_mount(self, self.runtime))
        catalog = catalogs.enter_context(closing(self._catalog_for(mounted)))
        current = catalog.issue(**self.query)
        asyncio.run(mounted.stop())
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            catalog.resolve(
                **self.query,
                remote_client_options_snapshot_id=current.remote_client_options_snapshot_id,
                option_id=current.options[0].option_id,
            )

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

    def _gateway(self):
        return next(
            item for item in self.runtime.function_tool_contributions if item.plugin_id == PLUGIN
        )

    def _replace_clients(self, gateway, clients):
        return replace(
            self.runtime,
            function_tool_contributions=tuple(
                replace(item, remote_clients=clients) if item is gateway else item
                for item in self.runtime.function_tool_contributions
            ),
        )

    def test_source_gateway_artifact_and_steward_edits_preserve_published_selection(self):
        gateway = self._gateway()
        stage = resolve_plugin_runtime_artifact_stage(
            app_home=self.home,
            plugin_id=PLUGIN,
            runtime_artifact_revision=gateway.runtime_artifact_revision,
        )
        paths = (
            self.roots[0] / "integration.mcp/plugin.json",
            stage / "branespace_mcp_gateway.py",
            self.roots[0] / "core.tools/plugin.json",
        )
        for path in paths:
            original = path.read_text()
            mode = path.stat().st_mode & 0o777
            snapshot = self.catalog.issue(**self.query)
            selected = self.select(snapshot)
            try:
                if path.suffix == ".json":
                    value = json.loads(original)
                    if path.parent.name == "core.tools":
                        value["capabilities"]["contracts"] = []
                    else:
                        value["connection_types"][0]["display_name"] = "Changed declaration"
                    path.write_text(json.dumps(value))
                else:
                    path.chmod(mode | 0o200)
                    path.write_text(original + "\n# changed source artifact\n")
                    path.chmod(mode)
                with self.subTest(path=path.name):
                    # ADR-016/159 bind this choice to the already published
                    # release. Disk edits require separately admitted loading.
                    self.assertEqual(self.select(snapshot), selected)
            finally:
                path.chmod(mode | 0o200)
                path.write_text(original)
                path.chmod(mode)

    def test_unactivated_source_edit_cannot_replace_the_selected_runtime_snapshot(self):
        snapshot = self.catalog.issue(**self.query)
        selected = self.select(snapshot)
        path = self.roots[0] / "provider.mcp/branespace_mcp_gateway.py"
        original = path.read_text()
        try:
            path.write_text(original + "\n# This edit has not been activated.\n")
            self.assertEqual(self.select(snapshot), selected)
        finally:
            path.write_text(original)

    def test_zero_or_multiple_compatible_clients_never_supply_a_default_selection(self):
        gateway = self._gateway()
        (client,) = gateway.remote_clients
        second = type(client)(
            dict(client.payload) | {"client_id": client.payload["client_id"] + ".second"}
        )
        for clients in ((), (client, second)):
            changed = self._replace_clients(gateway, clients)
            with (
                self._changed_catalog(changed) as catalog,
                patch(MODULE + ".load_plugin_runtime_providers", return_value=changed),
            ):
                snapshot = catalog.issue(**self.query)
                self.assertEqual(len(snapshot.options), len(clients))
                with self.assertRaises(RemoteToolClientOptionsConflict):
                    catalog.resolve(
                        **self.query,
                        remote_client_options_snapshot_id=snapshot.remote_client_options_snapshot_id,
                        option_id=None,
                    )
                for option in snapshot.options:
                    selected = catalog.resolve(
                        **self.query,
                        remote_client_options_snapshot_id=snapshot.remote_client_options_snapshot_id,
                        option_id=option.option_id,
                    )
                    self.assertEqual(selected.client_binding.payload["client_id"], option.client_id)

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

    def test_complete_catalog_accepts_256_clients_and_rejects_overflow_without_a_prefix(self):
        gateway = self._gateway()
        (client,) = gateway.remote_clients
        for count in (256, 257):
            clients = tuple(
                type(client)(
                    dict(client.payload)
                    | {"client_id": client.payload["client_id"] + f".n{index:03d}"}
                )
                for index in range(count)
            )
            changed = self._replace_clients(gateway, clients)
            with (
                self._changed_catalog(changed) as catalog,
                patch(MODULE + ".load_plugin_runtime_providers", return_value=changed),
            ):
                if count == 257:
                    with self.assertRaises(RemoteToolClientOptionsUnavailable):
                        catalog.issue(**self.query)
                    self.assertEqual(catalog._snapshots, {})
                else:
                    snapshot = catalog.issue(**self.query)
                    self.assertEqual(len(snapshot.options), 256)
                    selected = catalog.resolve(
                        **self.query,
                        remote_client_options_snapshot_id=snapshot.remote_client_options_snapshot_id,
                        option_id=snapshot.options[-1].option_id,
                    )
                    self.assertEqual(
                        selected.client_binding.payload["client_id"],
                        clients[-1].payload["client_id"],
                    )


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
