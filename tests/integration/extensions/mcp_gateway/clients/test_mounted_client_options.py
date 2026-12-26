"""Current options use exact mounted facets and independently fresh eligibility."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    load_and_mount_plugin_runtime,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted import mounted_currentness
from branespace.app.services.governance.connections import create_connection
from branespace.app.services.governance.connections.catalog import client_options as options_owner
from branespace.app.services.governance.connections.catalog import runtime_observation
from branespace.app.services.governance.connections.catalog.sources import (
    create_custom_remote_source,
)
from branespace.app.services.governance.connections.lifecycle import (
    contract_resolution as connection_contracts,
)
from branespace.kernel.domain.tools.remote.sources import CUSTOM_REMOTE_SOURCE_SCHEMA_ID
from tests.integration.extensions.mcp_gateway.catalog.test_catalog_caller_runtime import (
    _legacy_loading_result,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import PLUGIN, load_gateway
from tests.support.substrate.home import sqlite_storage_provider

from . import test_client_options as fixture


class MountedRemoteClientOptionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.RemoteClientOptionsTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        fixture.RemoteClientOptionsTests.tearDownClass.__func__(cls)

    create = fixture.RemoteClientOptionsTests.create
    select = fixture.RemoteClientOptionsTests.select
    new_catalog = fixture.RemoteClientOptionsTests.new_catalog

    def setUp(self):
        self.enterContext(
            patch("socket.getaddrinfo", side_effect=AssertionError("metadata performed DNS"))
        )
        fixture.RemoteClientOptionsTests.setUp(self)

    def full_capture(self, catalog, identity, query):
        with (
            closing(
                runtime_observation._CatalogRuntimeObservation(
                    home=catalog._home, roots=catalog._roots, mounted=catalog._mounted
                )
            ) as observation,
            patch.object(
                runtime_observation,
                "load_plugin_runtime_providers",
                wraps=load_plugin_runtime_providers,
            ) as loaded,
        ):
            result = catalog._capture(identity, **query, _runtime_observation=observation)
            observation.require_current()
        loaded.assert_called_once_with(
            home=catalog._home,
            plugin_source_roots=catalog._roots,
            storage_provider=catalog._mounted.loading_result._publication_metadata.storage_provider,
        )
        return result

    def test_repeated_captures_revalidate_without_registration_and_match_full_loading(self):
        identity = str(uuid4())
        before = last_event_sequence(self.home)
        previous = self.full_capture(self.catalog, identity, self.query)
        publication = self.runtime._publication_metadata
        borrow = options_owner._borrow_published_runtime_sources
        phases = []

        @contextmanager
        def observe(**kwargs):
            session = kwargs["storage_session"]
            reader = session.preparation_changes
            with (
                patch.object(reader, "read", wraps=reader.read) as read,
                borrow(**kwargs) as inputs,
            ):
                phases.append((session.admitted_history, read, inputs[0]))
                yield inputs

        with (
            patch.object(options_owner, "_borrow_published_runtime_sources", observe),
            patch.object(
                options_owner,
                "discover_source_plugins",
                wraps=options_owner.discover_source_plugins,
            ) as discovered,
            patch.object(
                connection_contracts,
                "discover_source_plugins",
                side_effect=AssertionError("connection repeated its caller's discovery"),
            ),
            patch.object(
                mounted_currentness,
                "discover_source_plugins",
                side_effect=AssertionError("runtime check repeated its caller's discovery"),
            ),
            patch.object(
                options_owner,
                "load_plugin_runtime_providers",
                side_effect=AssertionError("stable mounted catalog registered again"),
            ),
        ):
            captured = self.catalog._capture(identity, **self.query)
            self.assertEqual(captured, previous)
            snapshot = self.catalog.issue(**self.query)
            selected = self.select(snapshot)
            self.assertEqual(selected.client_binding, captured[1][0].client_binding)
        discovered.assert_not_called()
        self.assertEqual(selected.source_binding.payload["owner_plugin_id"], fixture.OWNER)
        self.assertEqual(selected.client_binding.payload["provider_plugin_id"], PLUGIN)
        self.assertEqual(len(phases), 3)
        self.assertIsNotNone(phases[0][2])
        for history, read, discovery in phases:
            self.assertEqual(history, publication.history)
            read.assert_called_once_with(cursor=publication.cursor, runtime_only=True, scope=None)
            self.assertIs(discovery, phases[0][2])
        self.assertEqual(last_event_sequence(self.home), before)

    def test_missing_publication_stops_issue_before_capture_with_clean_sources(self):
        before = last_event_sequence(self.home)
        with (
            _legacy_loading_result(self.mounted.loading_result),
            patch.object(
                self.catalog, "_capture_inputs", wraps=self.catalog._capture_inputs
            ) as capture,
            self.assertRaises(options_owner.RemoteToolClientOptionsUnavailable),
        ):
            self.catalog.issue(**self.query)
        capture.assert_not_called()
        self.assertFalse(self.catalog._snapshots)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_published_capture_ignores_raw_source_error_but_full_observation_rejects_it(self):
        identity = str(uuid4())
        before = last_event_sequence(self.home)
        expected = self.full_capture(self.catalog, identity, self.query)
        with tempfile.TemporaryDirectory(dir=self.roots[0], prefix="invalid-source-") as folder:
            Path(folder, "plugin.json").write_text("{", encoding="utf-8")
            self.assertEqual(self.catalog._capture(identity, **self.query), expected)
            with self.assertRaises(options_owner.RemoteToolClientOptionsUnavailable):
                self.full_capture(self.catalog, identity, self.query)
        self.assertEqual(self.full_capture(self.catalog, identity, self.query), expected)
        self.assertEqual(self.catalog._capture(identity, **self.query), expected)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_empty_custom_catalog_matches_full_loading_without_a_default(self):
        with (
            tempfile.TemporaryDirectory(prefix="branespace-empty-custom-options-") as temporary,
            ExitStack() as cleanup,
        ):
            root = Path(temporary).resolve()
            runtime, _ = load_gateway(root, include_sources=True)
            cleanup.callback(runtime.close)
            home, roots = root / "home", (root / "plugins",)
            facet = next(
                facet
                for owner in runtime.function_tool_contributions
                for facet in owner.remote_sources
                if facet.payload["authentication_class"] == "none"
            )
            connection = create_connection(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=roots,
                connection_type_id=facet.payload["connection_type_id"],
                display_name="Empty custom catalog fixture",
                settings={"endpoint": fixture.ENDPOINT},
                secret_refs={},
                command_origin="local.cli",
            )
            source = create_custom_remote_source(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=roots,
                connection_id=connection.connection_id,
                content={key: value for key, value in facet.payload.items() if key != "source_id"}
                | {"schema_id": CUSTOM_REMOTE_SOURCE_SCHEMA_ID},
                command_origin="local.cli",
            )
            disable_plugin(
                home=home,
                plugin_source_roots=roots,
                plugin_id=PLUGIN,
                command_origin="local.cli",
            )
            mounted = load_and_mount_plugin_runtime(home=home, plugin_source_roots=roots)
            cleanup.callback(lambda: asyncio.run(mounted.stop()))
            catalog = options_owner.RemoteToolClientOptionsCatalog(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
            )
            cleanup.callback(catalog.close)
            before = last_event_sequence(home)
            query = {"source_id": source.source_brane_id, "connection_id": connection.connection_id}
            with (
                patch.object(
                    options_owner,
                    "load_plugin_runtime_providers",
                    side_effect=AssertionError("empty published catalog registered again"),
                ),
                patch.object(
                    options_owner,
                    "_require_mounted_runtime_current",
                    side_effect=AssertionError("empty participants used executable validator"),
                ),
            ):
                result = catalog.issue(**query)
                identity = result.remote_client_options_snapshot_id
                captured = catalog._capture(identity, **query)
            self.assertEqual(result.options, ())
            self.assertEqual(captured[0], result)
            self.assertEqual(captured[1], ())
            self.assertIs(captured[2], mounted.loading_result)
            self.assertEqual(captured, self.full_capture(catalog, identity, query))
            self.assertEqual(last_event_sequence(home), before)
