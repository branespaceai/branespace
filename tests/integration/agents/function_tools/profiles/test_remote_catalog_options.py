"""Real gateway discovery into explicit, durable mixed-source Profile selection."""

from __future__ import annotations

import asyncio
import time
import unittest
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agents.sequential_presets.function_tools import (
    FunctionToolPresetConflict,
    FunctionToolPresetConnectionReviewRequired,
    FunctionToolPresetService,
    FunctionToolPresetUnavailable,
)
from branespace.app.services.agents.tools.preparation.options import (
    FunctionToolOptionsCatalog,
    FunctionToolOptionsUnavailable,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import create_connection
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.integration.agents.function_tools.profiles import test_preset_commands as preset_fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import (
    FUNCTION_TOOLS_PROFILE,
    ORIGIN,
)
from tests.integration.agents.function_tools.profiles.test_tool_options import (
    MODEL_ID,
    MODEL_PROVIDER,
)
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    fault_server,
    reply,
    save_client_selection,
    stage_gateway,
    tool,
)
from tests.support.substrate.home import sqlite_storage_provider

SOURCE = "ai.branespace.integration.mcp"


class RemoteCatalogProfileOptionsTests(unittest.TestCase):
    def setUp(self):
        preset_fixture.FunctionToolPresetCommandTests.setUp(self)
        stage_gateway(self.directory, include_sources=True, include_catalog_caller=True)
        self.service.close()
        asyncio.run(self.mounted.stop())
        runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=(self.root,))
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=runtime
        )
        self.resource_reference = self.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=(),
        )[0].descriptor.resource_reference
        self.authority = RemoteCatalogAuthority(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
        )
        self.addCleanup(self.authority.close)
        self.discovery = RemoteCatalogDiscovery(authority=self.authority)
        self.addCleanup(self.discovery.close)
        self.service = FunctionToolPresetService(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            remote_catalog=self.discovery,
        )
        self.addCleanup(self.service.close)
        handler = next(
            item.handler
            for item in runtime.provider_handlers
            if item.capability_name == "mcp.catalog.read"
        )
        self.http = handler.__wrapped__.__globals__["http"]
        connection = create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id=SOURCE + ".public",
            display_name="Profile's remote source",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={},
            **ORIGIN,
        )
        self.connection_id = connection.connection_id
        query = {"source_id": SOURCE + ".source.public", "connection_id": connection.connection_id}
        options = self.authority.client_options(**query)
        save_client_selection(self.authority, query=query, options=options)
        inspection = self.authority.inspect(
            **query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )
        self.discovery_command = dict(
            authority_requirement_id=inspection.authority_requirement_id,
            # This fixture uses the one-off CLI discovery interface. HTTP uses
            # discover_command with its explicit idempotency key and revisions.
            command_origin="local.cli",
        )
        catalog_grant_command(
            self.authority,
            action="authorize",
            authority_requirement_id=inspection.authority_requirement_id,
        )

    def options(self, *identities):
        return self.service.tool_options(
            model_provider_id=MODEL_PROVIDER,
            model_id=MODEL_ID,
            execution_profile=FUNCTION_TOOLS_PROFILE,
            remote_catalog_operation_ids=identities,
        )

    def test_discover_choose_remote_and_typed_tools_then_reopen_exact_saved_profile(self):
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool("remote-read")]})
        ) as seen:
            observation = self.discovery.discover(**self.discovery_command)
        self.assertEqual(observation.status, "observed", observation)
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Profile selection did network work")
        ):
            self.assertEqual(len(self.options().options), 2)
            options = self.options(observation.operation_id)
            self.assertEqual(len(options.options), 3)
            remote = next(item for item in options.options if item.source_class == "remote_mcp")
            typed = next(
                item for item in options.options if item.source_class == "typed_capability"
            )
            self.assertEqual(
                (remote.risk_class, remote.effect_class, remote.data_egress_class),
                ("critical", "unclassified_external", "external_provider"),
            )
            saved = self.service.create(
                document=preset_fixture.FunctionToolPresetCommandTests.body(self),
                tool_options_snapshot_id=options.tool_options_snapshot_id,
                tool_binding_ids=[remote.binding_id, typed.binding_id],
                **ORIGIN,
            ).preset
            self.assertEqual(
                [item["source_class"] for item in saved.function_tool_bindings],
                ["remote_mcp", "typed_capability"],
            )
            reader = FunctionToolPresetService(
                home=self.home, storage_provider=sqlite_storage_provider(self.home)
            )
            self.addCleanup(reader.close)
            self.assertEqual(reader.get(saved.preset_id), saved)
            from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
                AppFunctionToolPresetEndpoint,
            )

            endpoint = AppFunctionToolPresetEndpoint(
                app_home=self.home,
                plugin_source_roots=(self.root,),
                mounted_runtime=self.mounted,
                storage_provider=sqlite_storage_provider(self.home),
            )
            self.addCleanup(endpoint.close)
            projected = endpoint.get_preset(preset_id=saved.preset_id)
            refreshed = self.options(observation.operation_id)
            for selection in projected.function_tool_bindings:
                current = next(
                    item
                    for item in refreshed.options
                    if item.selection_key == selection.selection_key
                )
                self.assertEqual(
                    selection.connection_id,
                    self.connection_id if selection.source_class == "remote_mcp" else None,
                )
                self.assertIsNone(selection.catalog_operation_id)
                self.assertEqual(selection.review_digest, current.review_digest)
                self.assertNotEqual(selection.binding_id, current.binding_id)
        self.assertEqual(len(seen), 1)
        with closing(connect_readonly_database(database_path(self.home))) as database:
            record = SQLiteSequentialAgentRunCompositionPresetStore(database).get(saved.preset_id)
            events = SQLiteEventStore(database).list_events()
        binding = record.document.function_tool_bindings.bindings[0]
        event = next(
            item for item in events if item.event_type == "kernel.agent_tool.catalog.observed"
        )
        self.assertEqual(binding.payload["observed_catalog_revision"], event.sequence)
        self.assertNotEqual(binding.payload["observed_catalog_revision"], 3)
        self.assertEqual(binding.payload["capability_name"], "mcp.tool.invoke")
        self.assertEqual(binding.payload["ordinal"], 1)
        self.assertNotIn("https://", repr(binding.payload))
        grants = [item for item in events if item.event_type == "kernel.permission.scoped_granted"]
        self.assertEqual(len(grants), 1)
        self.assertEqual(grants[0].payload["capability_name"], "mcp.catalog.read")

    def test_complete_128_tool_catalog_is_selectable_with_the_existing_32_tool_profile_limit(self):
        def page(body, _):
            start = int(body["params"].get("cursor", "0"))
            result = {"tools": [tool(f"tool-{index:03d}") for index in range(start, start + 8)]}
            if start + 8 < 128:
                result["nextCursor"] = str(start + 8)
            return reply(body, result)

        # These schemas and annotations exceed the independent 4,096 wire-token
        # budget in one page. Exercise the full sixteen-page catalog instead.
        with fault_server(self.http, page) as seen:
            observed = self.discovery.discover(**self.discovery_command)
        self.assertEqual(observed.status, "observed", observed)
        options = self.options(observed.operation_id)
        self.assertEqual(len(options.options), 130)
        remote = [item.binding_id for item in options.options if item.source_class == "remote_mcp"]
        self.assertEqual(len(remote), 128)
        with patch("socket.getaddrinfo", side_effect=AssertionError("selection rediscovered")):
            saved = self.service.create(
                document=preset_fixture.FunctionToolPresetCommandTests.body(self),
                tool_options_snapshot_id=options.tool_options_snapshot_id,
                tool_binding_ids=remote[-32:],
                **ORIGIN,
            ).preset
        self.assertEqual(len(saved.function_tool_bindings), 32)
        self.assertEqual(
            [item["ordinal"] for item in saved.function_tool_bindings], list(range(1, 33))
        )
        self.assertEqual(len(seen), 16)

    def test_drift_after_options_prevents_save_and_preserves_explicit_new_selection(self):
        names = iter(("old", "new"))

        def behavior(body, _):
            name = next(names)
            return reply(body, {"tools": [tool(name) | {"title": name}]})

        with fault_server(self.http, behavior):
            old = self.discovery.discover(**self.discovery_command)
            options = self.options(old.operation_id)
            new = self.discovery.discover(**self.discovery_command)
        selected = next(
            item.binding_id for item in options.options if item.source_class == "remote_mcp"
        )
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("stale selection retried")),
            self.assertRaises(FunctionToolPresetConnectionReviewRequired),
        ):
            self.service.create(
                document=preset_fixture.FunctionToolPresetCommandTests.body(self),
                tool_options_snapshot_id=options.tool_options_snapshot_id,
                tool_binding_ids=[selected],
                **ORIGIN,
            )
        self.assertEqual(self.service.list().presets, ())
        current = self.options(new.operation_id)
        remote = next(item for item in current.options if item.source_class == "remote_mcp")
        self.assertEqual(remote.public_name, "new")
        self.assertNotEqual(remote.binding_id, selected)

    def test_expired_or_lost_custody_cannot_be_selected_and_causes_no_rediscovery(self):
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})):
            observed = self.discovery.discover(**self.discovery_command)
        options = self.options(observed.operation_id)
        cached = self.discovery._observations[observed.operation_id]
        self.discovery._observations[observed.operation_id] = replace(
            cached, cutoff_ns=time.monotonic_ns() - 1
        )
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("expired catalog rediscovered")
        ):
            with self.assertRaises(FunctionToolPresetConnectionReviewRequired):
                self.options(observed.operation_id)
            selected = next(
                item.binding_id for item in options.options if item.source_class == "remote_mcp"
            )
            with self.assertRaises(FunctionToolPresetConnectionReviewRequired):
                self.service.create(
                    document=preset_fixture.FunctionToolPresetCommandTests.body(self),
                    tool_options_snapshot_id=options.tool_options_snapshot_id,
                    tool_binding_ids=[selected],
                    **ORIGIN,
                )
        self.assertEqual(self.service.list().presets, ())

    def test_unknown_repeated_or_ambiguous_catalogs_never_become_profile_options(self):
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})):
            first, second = (self.discovery.discover(**self.discovery_command) for _ in range(2))
        with patch("socket.getaddrinfo", side_effect=AssertionError("selection rediscovered")):
            for identities, error in (
                (("not-an-operation",), FunctionToolPresetConflict),
                (({},), FunctionToolPresetConflict),
                ((first.operation_id,) * 2, FunctionToolPresetConflict),
                ((first.operation_id, second.operation_id), FunctionToolPresetUnavailable),
                ((first.operation_id,) * 17, FunctionToolPresetConflict),
            ):
                with (
                    self.subTest(identities=identities),
                    self.assertRaises(error),
                ):
                    self.options(*identities)
        self.assertEqual(self.service.list().presets, ())

    def test_catalog_grant_revocation_does_not_invent_or_require_an_invocation_grant_for_selection(
        self,
    ):
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})):
            observed = self.discovery.discover(**self.discovery_command)
        catalog_grant_command(
            self.authority,
            action="revoke",
            authority_requirement_id=self.discovery_command["authority_requirement_id"],
        )
        with patch("socket.getaddrinfo", side_effect=AssertionError("options rediscovered")):
            self.assertEqual(len(self.options(observed.operation_id).options), 3)
            with self.assertRaises(FunctionToolOptionsUnavailable):
                FunctionToolOptionsCatalog(
                    home=self.directory / "foreign",
                    plugin_source_roots=(self.root,),
                    mounted_runtime=self.mounted,
                    remote_catalog=self.discovery,
                )
        # No invocation occurs in these model/tool handlers; both deliberately
        # raise if catalog/options/Profile work attempts to invoke them.
