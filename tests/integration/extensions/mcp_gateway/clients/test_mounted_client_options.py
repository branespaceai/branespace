"""Current options use exact mounted facets and independently fresh eligibility."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted import mounted_currentness
from branespace.app.services.governance.connections import create_connection
from branespace.app.services.governance.connections.catalog import client_options as options_owner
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

    setUp = fixture.RemoteClientOptionsTests.setUp
    create = fixture.RemoteClientOptionsTests.create
    select = fixture.RemoteClientOptionsTests.select
    new_catalog = fixture.RemoteClientOptionsTests.new_catalog

    def test_repeated_captures_revalidate_without_registration_and_match_full_loading(self):
        identity = str(uuid4())
        before = last_event_sequence(self.home)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("metadata performed DNS")),
            _legacy_loading_result(self.mounted.loading_result),
            patch.object(
                options_owner,
                "_require_mounted_runtime_current",
                side_effect=options_owner._MountedRuntimeNamespaceChanged,
            ),
        ):
            previous = self.catalog._capture(identity, **self.query)
        check = options_owner._require_mounted_runtime_current
        discover = options_owner.discover_source_plugins
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("metadata performed DNS")),
            patch.object(options_owner, "_require_mounted_runtime_current", wraps=check) as current,
            patch.object(options_owner, "discover_source_plugins", wraps=discover) as discovered,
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
        self.assertEqual(current.call_count, 3)
        discovered.assert_not_called()
        self.assertEqual(
            len({id(call.kwargs["_source_discovery"]) for call in current.call_args_list}), 1
        )
        for call in current.call_args_list:
            self.assertTrue(call.kwargs["require_unchanged_activation_namespace"])
            self.assertEqual(set(call.kwargs["selected_plugin_ids"]), {fixture.OWNER, PLUGIN})
        self.assertEqual(last_event_sequence(self.home), before)

    def test_published_capture_ignores_raw_source_error_but_legacy_observation_rejects_it(self):
        identity = str(uuid4())
        before = last_event_sequence(self.home)
        expected = self.catalog._capture(identity, **self.query)
        with tempfile.TemporaryDirectory(dir=self.roots[0], prefix="invalid-source-") as folder:
            Path(folder, "plugin.json").write_text("{", encoding="utf-8")
            self.assertEqual(self.catalog._capture(identity, **self.query), expected)
            with (
                _legacy_loading_result(self.mounted.loading_result),
                self.assertRaises(options_owner.RemoteToolClientOptionsUnavailable),
            ):
                self.catalog._capture(identity, **self.query)
        self.assertEqual(self.catalog._capture(identity, **self.query), expected)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_legacy_empty_custom_catalog_keeps_full_loader_fallback_without_a_default(self):
        with tempfile.TemporaryDirectory(prefix="branespace-empty-custom-options-") as temporary:
            root = Path(temporary).resolve()
            runtime, _ = load_gateway(root, include_sources=True)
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
            runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=roots)
            mounted = mount_plugin_runtime(home=home, loading_result=runtime, source_roots=roots)
            catalog = options_owner.RemoteToolClientOptionsCatalog(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
            )
            before = last_event_sequence(home)
            try:
                with (
                    _legacy_loading_result(runtime),
                    patch(
                        "socket.getaddrinfo", side_effect=AssertionError("metadata performed DNS")
                    ),
                    patch.object(
                        options_owner,
                        "load_plugin_runtime_providers",
                        wraps=load_plugin_runtime_providers,
                    ) as loaded,
                    patch.object(
                        options_owner,
                        "_require_mounted_runtime_current",
                        side_effect=AssertionError("empty participants used executable validator"),
                    ),
                ):
                    result = catalog.issue(
                        source_id=source.source_brane_id, connection_id=connection.connection_id
                    )
                self.assertEqual(result.options, ())
                loaded.assert_called_once_with(
                    home=home, plugin_source_roots=roots, storage_provider=catalog._provider
                )
                self.assertEqual(last_event_sequence(home), before)
            finally:
                catalog.close()
                asyncio.run(mounted.stop())
