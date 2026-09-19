"""Raw source growth does not reconstruct a published saved-route release."""

import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins import sources as plugin_sources
from branespace.app.services.governance.connections.catalog import client_options as options_owner
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.contract_sidecars import base_manifest_data

from . import test_client_options as fixture


class ClientSourceDiscoveryScalingTests(unittest.TestCase):
    setUpClass = classmethod(fixture.RemoteClientOptionsTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.RemoteClientOptionsTests.tearDownClass.__func__)
    setUp = fixture.RemoteClientOptionsTests.setUp
    create = fixture.RemoteClientOptionsTests.create
    new_catalog = fixture.RemoteClientOptionsTests.new_catalog

    def test_inert_plugin_growth_keeps_zero_discovery_or_manifest_loads_per_saved_capture(self):
        identity = str(uuid4())
        before = last_event_sequence(self.home)
        expected = self.catalog._capture(identity, **self.query)
        with (
            ExitStack() as sources,
            patch("socket.getaddrinfo", side_effect=AssertionError("metadata performed DNS")),
            patch.object(
                options_owner,
                "discover_source_plugins",
                wraps=options_owner.discover_source_plugins,
            ) as discovered,
            patch.object(
                plugin_sources, "load_plugin_manifest", wraps=plugin_sources.load_plugin_manifest
            ) as manifests,
            patch.object(
                options_owner,
                "load_plugin_runtime_providers",
                side_effect=AssertionError("inert source growth ran registration"),
            ),
        ):
            added = 0
            for total in (0, 12, 36):
                while added < total:
                    directory = sources.enter_context(
                        tempfile.TemporaryDirectory(dir=self.roots[0], prefix="inert-growth-")
                    )
                    Path(directory, "plugin.json").write_text(
                        json.dumps(
                            base_manifest_data(
                                plugin_id=f"ai.fixture.discovery.growth{added}",
                                plugin_type="feature",
                                entrypoints={},
                                capabilities={"provides": [], "requires": []},
                            )
                        ),
                        encoding="utf-8",
                    )
                    added += 1
                for fresh_read in range(2):
                    with self.subTest(extra_plugins=total, fresh_read=fresh_read):
                        manifests.reset_mock()
                        self.assertEqual(self.catalog._capture(identity, **self.query), expected)
                        discovered.assert_not_called()
                        manifests.assert_not_called()
        self.assertEqual(last_event_sequence(self.home), before)

    def test_warm_capture_reuses_declarations_but_rechecks_clients_and_connection(self):
        identity = str(uuid4())
        expected = self.catalog._capture(identity, **self.query)
        before = last_event_sequence(self.home)
        with (
            patch.object(
                options_owner,
                "resolve_activated_connection_type",
                wraps=options_owner.resolve_activated_connection_type,
            ) as declarations,
            patch.object(
                options_owner,
                "resolve_remote_tool_client",
                wraps=options_owner.resolve_remote_tool_client,
            ) as clients,
            patch.object(
                options_owner.SQLiteConnectionStore,
                "get_active_with_event_revision",
                autospec=True,
                side_effect=options_owner.SQLiteConnectionStore.get_active_with_event_revision,
            ) as connections,
            patch("socket.getaddrinfo", side_effect=AssertionError("metadata performed DNS")),
        ):
            for _ in range(3):
                self.assertEqual(self.catalog._capture(identity, **self.query), expected)
            self.assertEqual(declarations.call_count, 0)
            self.assertEqual(clients.call_count, 3 * len(expected[1]))
            self.assertEqual(connections.call_count, 3)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_warm_declaration_does_not_hide_changed_handler_or_closed_mount(self):
        import asyncio
        from dataclasses import replace

        identity = str(uuid4())
        captured = self.catalog._capture(identity, **self.query)
        generation = captured[2]
        handlers = generation.provider_handlers
        provider = captured[1][0].client_binding.payload["invoke_provider_id"]
        chosen = next(
            item
            for item in handlers
            if item.provider_id == provider and item.capability_name == "mcp.tool.invoke"
        )
        self.assertTrue(chosen.accepts_context)
        changed = tuple(
            replace(item, handler=lambda request: None) if item is chosen else item
            for item in handlers
        )
        self.assertFalse(
            next(
                item
                for item in changed
                if item is not chosen
                and item.provider_id == provider
                and item.capability_name == "mcp.tool.invoke"
            ).accepts_context
        )
        try:
            object.__setattr__(generation, "provider_handlers", changed)
            with self.assertRaises(options_owner.RemoteToolClientOptionsUnavailable):
                self.catalog._capture(identity, **self.query)
        finally:
            object.__setattr__(generation, "provider_handlers", handlers)
        self.catalog._capture(identity, **self.query)
        state = self.mounted._published_currentness
        self.assertIsNotNone(state.source_inputs)
        asyncio.run(self.mounted.stop())
        self.assertIsNone(state.source_inputs)
        with self.assertRaises(options_owner.RemoteToolClientOptionsUnavailable):
            self.catalog._capture(identity, **self.query)

    def test_ineligible_borrow_still_pins_state_and_publication_identity(self):
        from dataclasses import replace

        from branespace.app.services.extensions.runtime.mounted import (
            mounted_currentness as currentness,
        )

        self.catalog._capture(str(uuid4()), **self.query)
        state = self.mounted._published_currentness
        publication = self.runtime._publication_metadata
        # This case isolates the None-yield identity fence. The OAuth test
        # independently constructs a genuinely failed unrelated contribution.
        state.namespace_ready = False

        def borrow():
            return currentness._borrow_published_runtime_sources(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                runtime=self.runtime,
            )

        with borrow() as inputs:
            self.assertIsNone(inputs)
        replacement = currentness._PublishedCurrentness(self.runtime, self.home)
        replacement.namespace_ready = False
        try:
            with self.assertRaises(ValueError), borrow() as inputs:
                self.assertIsNone(inputs)
                self.mounted._published_currentness = replacement
        finally:
            self.mounted._published_currentness = state
            replacement.close()
        try:
            with self.assertRaises(ValueError), borrow() as inputs:
                self.assertIsNone(inputs)
                object.__setattr__(self.runtime, "_publication_metadata", replace(publication))
        finally:
            object.__setattr__(self.runtime, "_publication_metadata", publication)
            state.namespace_ready = True
