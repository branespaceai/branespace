"""Saved remote tools join actual gateway custody and retained Profile roles."""

from __future__ import annotations

import asyncio
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.tools.authority.leaf import (
    prepared_function_tool_leaves,
)
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileToolsChanged,
    FunctionToolProfileToolsExpired,
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from branespace.app.services.agents.tools.preparation.selection import saved_tool_connection_ids
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import create_connection, disable_connection
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityUnavailable,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    PreparedRemoteFunctionTool,
    RemoteFunctionToolPreparationExpired,
    RemoteFunctionToolUnavailable,
    prepare_remote_function_tools,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryConflict,
    RemoteCatalogDiscoveryUnavailable,
    RemoteCatalogReadinessExpired,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    SQLiteCatalogOperationStore,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN
from tests.integration.agents.function_tools.profiles.test_tool_options import QUERY
from tests.integration.extensions.mcp_gateway.commands import (
    test_recipient_review as recipient_fixture,
)
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    fault_server,
    reply,
    save_client_selection,
    stage_gateway,
    tool,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault
from tests.support.substrate.home import sqlite_storage_provider

STATIC_TOKEN = "synthetic-approved-tool-credential"
STATIC_REFERENCE = "env:SYNTHETIC_MCP_NEVER_READ"


class RemoteFunctionToolPreparationTests(unittest.TestCase):
    def setUp(
        self,
        *,
        remote_only=False,
        static_bearer=False,
        with_memory=False,
        tool_names=("first", "second"),
        model_policy=None,
    ):
        self.harness = harness = fixture.FunctionToolProfilePreparationTests.harness(
            self, model_policy=model_policy
        )
        memory_selection = {}
        if with_memory:
            from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
                SequentialAgentRunMemoryMode,
            )
            from tests.integration.agents.function_tool_preparation.coordinators import test_memory

            self.memory_log = test_memory.install_memory(harness)
            memory_selection = dict(
                memory_mode=SequentialAgentRunMemoryMode.BOUND,
                memory_plugin_id=test_memory.memory.PROVIDER_ONE_PLUGIN_ID,
                memory_recall_provider_id=test_memory.memory._provider_id(1, "recall"),
                memory_observe_provider_id=test_memory.memory._provider_id(1, "observe"),
                memory_scope_id="fixture.memory.scope.v1",
            )
        stage_gateway(harness.directory, include_sources=True, include_catalog_caller=True)
        asyncio.run(harness.mounted.stop())
        runtime = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        harness.mounted = mount_plugin_runtime(
            home=harness.home, source_roots=(harness.root,), loading_result=runtime
        )
        harness.computer_reference = harness.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )[0].descriptor.resource_reference
        self.presenters = None
        if static_bearer:
            self.generation = str(uuid4())
            self.presenters = InMemoryWebShellPresenterRegistry(
                host_generation_id=self.generation,
                shell_origin=recipient_fixture.ORIGIN,
                actor_id="local.node.operator",
                authority_scope="app_home:" + str(harness.home),
            )
            self.addCleanup(self.presenters.close)
            self.session = self.presenters.redeem(
                bootstrap=WebShellPresenterBootstrap(self.presenters.handoff_code),
                shell_origin=recipient_fixture.ORIGIN,
                actor_id="local.node.operator",
                authority_scope="app_home:" + str(harness.home),
                host_generation_id=self.generation,
            )
        self.authority = RemoteCatalogAuthority(
            storage_provider=runtime._publication_metadata.storage_provider,
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            presenter_registry=self.presenters,
        )
        self.addCleanup(self.authority.close)
        self.vault = RecordingReadWriteVault() if static_bearer else None
        if self.vault is not None:
            self.vault.store_secret(SecretRef.parse(STATIC_REFERENCE), SecretValue(STATIC_TOKEN))
        self.catalog = RemoteCatalogDiscovery(authority=self.authority, vault=self.vault)
        self.addCleanup(self.catalog.close)
        handler = next(
            item.handler
            for item in runtime.provider_handlers
            if item.capability_name == "mcp.catalog.read"
        )
        self.gateway = handler.__wrapped__.__globals__
        self.http = self.gateway["http"]
        source_kind = "static_bearer" if static_bearer else "public"
        connection = create_connection(
            storage_provider=runtime._publication_metadata.storage_provider,
            home=harness.home,
            plugin_source_roots=(harness.root,),
            connection_type_id="ai.branespace.integration.mcp." + source_kind,
            display_name="Remote Profile preparation",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={"bearer_token": STATIC_REFERENCE} if static_bearer else {},
            **ORIGIN,
        )
        self.connection = connection
        query = dict(
            source_id="ai.branespace.integration.mcp.source." + source_kind,
            connection_id=connection.connection_id,
        )
        options = self.authority.client_options(**query)
        save_client_selection(self.authority, query=query, options=options)
        # The normal saved-connection flow reviews fresh options while retaining
        # the canonical connection method chosen in the earlier snapshot.
        inspected = self.authority.inspect_saved(**query)
        self.command = dict(
            authority_requirement_id=inspected.authority_requirement_id,
            # This fixture calls the one-off app/CLI discovery entry point.
            # HTTP discovery requires its separate idempotent command owner.
            command_origin="local.cli",
        )
        if static_bearer:
            self.authority.authorize(
                **query,
                authority_requirement_id=inspected.authority_requirement_id,
                expected_selection_revision=inspected.selection_revision,
                expected_grant_revision=inspected.grant_revision,
                idempotency_key=str(uuid4()),
                command_origin="local.http",
                presenter_proof=recipient_fixture.StaticRecipientReviewTests.proof(self, inspected),
            )
        else:
            catalog_grant_command(
                self.authority,
                action="authorize",
                authority_requirement_id=inspected.authority_requirement_id,
            )
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool(name) for name in tool_names]})
        ):
            self.observation = self.catalog.discover(**self.command)
        self.assertEqual(self.observation.status, "observed", self.observation)
        options = FunctionToolOptionsCatalog(
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            remote_catalog=self.catalog,
        )
        self.addCleanup(options.close)
        model_query = QUERY | {
            "model_contract_id": "model.infer.contextual_tools.v4"
            if harness.preset.document.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
            else "model.infer.contextual_tools.v3"
            if harness.preset.document.execution_profile
            == INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE
            else "model.infer.contextual_tools.v2"
            if harness.preset.document.execution_profile == OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE
            else "model.infer.contextual_tools.v1"
            if harness.preset.document.execution_profile == CONTEXTUAL_FUNCTION_TOOLS_PROFILE
            else "model.infer.tools.v1"
        }
        snapshot = options.issue(
            **model_query,
            remote_catalog_operation_ids=(self.observation.operation_id,),
        )
        typed = [
            item.binding_id for item in snapshot.options if item.source_class == "typed_capability"
        ]
        remote = [item.binding_id for item in snapshot.options if item.source_class == "remote_mcp"]
        bindings = options.resolve(
            **model_query,
            tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
            binding_ids=[*(() if remote_only else (typed[0],)), *reversed(remote)],
        )
        selection = (
            harness.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=harness.computer_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
        )
        fixture.FunctionToolProfilePreparationTests.replace_profile(
            self,
            harness,
            function_tool_bindings=bindings,
            computer_selection_id=selection,
            **memory_selection,
        )

    def arguments(self):
        return fixture.FunctionToolProfilePreparationTests.arguments(self, self.harness) | {
            "remote_catalog": self.catalog
        }

    def test_live_binding_returns_revision_from_one_completed_canonical_read(self):
        calls = []
        original = SQLiteCatalogOperationStore.require_observation_current

        def read(store, expected):
            revision = original(store, expected)
            calls.append(revision)
            return revision

        with patch.object(SQLiteCatalogOperationStore, "require_observation_current", read):
            item, revision = self.catalog._binding_observation(self.observation.operation_id)
        self.assertIs(item.result, self.observation)
        self.assertEqual(calls, [revision])
        self.assertEqual(self.authority._provider.connection_owner.state().active, 0)

    def test_saved_binding_reuses_preliminary_selection_and_checks_each_tool(self):
        options = self.authority._options
        with patch.object(options, "read_selection", wraps=options.read_selection) as read:
            prepared = prepare_remote_function_tools(
                catalog=self.catalog,
                bindings=self.harness.preset.document.function_tool_bindings,
                home=self.harness.home,
                roots=(self.harness.root,),
                mounted=self.harness.mounted,
            )
        self.assertEqual(len(prepared), 2)
        self.assertEqual(read.call_count, 1)
        self.assertIsNotNone(read.call_args.kwargs["_storage_session"])
        self.assertEqual(self.authority._provider.connection_owner.state().active, 0)

    def _change_saved_source_after_materialization(self, *, revoke):
        capture = self.authority._options._capture
        changed = False
        completed = []

        def materialize(*args, **kwargs):
            nonlocal changed
            result = capture(*args, **kwargs)
            if not changed:
                changed = True
                if revoke:
                    catalog_grant_command(
                        self.authority,
                        action="revoke",
                        authority_requirement_id=self.command["authority_requirement_id"],
                    )
                else:
                    disable_connection(
                        storage_provider=self.authority._provider,
                        home=self.harness.home,
                        connection_id=self.connection.connection_id,
                        command_origin="local.cli",
                    )
                completed.append(True)
            return result

        with (
            patch.object(self.authority._options, "_capture", materialize),
            patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")),
            nullcontext() if revoke else self.assertRaises(RemoteFunctionToolUnavailable),
        ):
            prepared = prepare_remote_function_tools(
                catalog=self.catalog,
                bindings=self.harness.preset.document.function_tool_bindings,
                home=self.harness.home,
                roots=(self.harness.root,),
                mounted=self.harness.mounted,
            )
            self.assertEqual(len(prepared), 2)
        self.assertTrue(changed)
        self.assertEqual(completed, [True])
        self.assertEqual(self.authority._provider.connection_owner.state().active, 0)

    def test_saved_definitions_do_not_require_or_restore_discovery_grant(self):
        self._change_saved_source_after_materialization(revoke=True)
        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
            self.assertRaises(RemoteCatalogDiscoveryConflict),
        ):
            self.catalog.discover(**self.command)
        self.assertEqual(seen, [])

    def test_saved_binding_rechecks_disconnect_after_runtime_materialization(self):
        self._change_saved_source_after_materialization(revoke=False)

    def test_catalog_dispatch_has_no_selected_storage_lease(self):
        samples = []

        def respond(body, _):
            samples.append(self.authority._provider.connection_owner.state().active)
            return reply(body, {"tools": [tool("first"), tool("second")]})

        with fault_server(self.http, respond):
            result = self.catalog.discover(**self.command)
        self.assertEqual(result.status, "observed")
        self.assertEqual(samples, [0])

    def test_saved_binding_rechecks_dynamic_source_after_materialization(self):
        from branespace.app.services.governance.connections.catalog.sources import (
            create_custom_remote_source,
            disable_custom_remote_source,
        )
        from branespace.kernel.domain.tools.remote.sources import CUSTOM_REMOTE_SOURCE_SCHEMA_ID

        runtime = self.harness.mounted.loading_result_for_host(
            app_home=self.harness.home, source_roots=(self.harness.root,)
        )
        facet = next(
            facet
            for owner in runtime.function_tool_contributions
            for facet in owner.remote_sources
            if facet.payload["authentication_class"] == "none"
        )
        base = dict(
            storage_provider=self.authority._provider,
            home=self.harness.home,
            command_origin="local.cli",
        )
        source = create_custom_remote_source(
            **base,
            plugin_source_roots=(self.harness.root,),
            connection_id=self.connection.connection_id,
            content={key: value for key, value in facet.payload.items() if key != "source_id"}
            | {"schema_id": CUSTOM_REMOTE_SOURCE_SCHEMA_ID},
        )
        query = dict(source_id=source.source_brane_id, connection_id=source.connection_id)
        options = self.authority.client_options(**query)
        save_client_selection(self.authority, query=query, options=options)
        inspected = self.authority.inspect_saved(**query)
        catalog_grant_command(
            self.authority,
            action="authorize",
            authority_requirement_id=inspected.authority_requirement_id,
        )
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool("dynamic")]})):
            result = self.catalog.discover(
                authority_requirement_id=inspected.authority_requirement_id,
                command_origin="local.cli",
            )
        self.assertEqual(result.status, "observed")
        item, revision = self.catalog._binding_observation(result.operation_id)
        snapshot = item.requirement.saved_selection.payload["remote_client_options_snapshot_id"]
        current = self.catalog._saved_binding_observation_at(revision, snapshot)
        self.assertEqual(current.selection.source_binding, source.binding)
        capture, changed = self.authority._options._capture, []

        def disable(*args, **kwargs):
            result = capture(*args, **kwargs)
            changed.append(
                disable_custom_remote_source(
                    **base,
                    source_brane_id=source.source_brane_id,
                    expected_revision=source.revision,
                )
            )
            return result

        with (
            patch.object(self.authority._options, "_capture", disable),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.catalog._saved_binding_observation_at(revision, snapshot)
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].state, "disabled")
        self.assertEqual(self.authority._provider.connection_owner.state().active, 0)

    def test_mixed_profile_retains_exact_reordered_remote_tools_without_new_effects(self):
        harness = self.harness
        observed = self.catalog._observations[self.observation.operation_id]
        canonical_snapshot = observed.requirement.saved_selection.payload[
            "remote_client_options_snapshot_id"
        ]
        self.assertNotEqual(
            observed.requirement.selection.remote_client_options_snapshot_id, canonical_snapshot
        )
        before = harness.events.list_events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Preparation performed network work")
        ):
            prepared = prepare_function_tool_profile(**self.arguments())
            prepared.require_current()
            self.assertEqual(len(prepared.projections), 1)
            self.assertTrue(
                all(
                    item.binding.payload["remote_client_options_snapshot_id"] == canonical_snapshot
                    for item in prepared.remote_tools
                )
            )
            self.assertEqual(
                [item.binding.payload["remote_tool_id"] for item in prepared.remote_tools],
                ["second", "first"],
            )
            self.assertEqual(
                [item.binding.payload["ordinal"] for item in prepared.remote_tools], [2, 3]
            )
            for item in prepared.remote_tools:
                item.require_current()
                self.assertEqual(item._operation_id, self.observation.operation_id)
                self.assertEqual(item.handler.capability_name, "mcp.tool.invoke")
            computer = fixture.FunctionToolProfilePreparationTests.computer(self, harness)
            binding = prepared.bind_memory_disabled(computer=computer)
            self.assertEqual(
                binding.payload["function_tool_binding_set_digest"],
                harness.preset.document.function_tool_bindings.digest,
            )
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_saved_definitions_survive_discovery_custody_loss_without_refresh_or_renewal(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        restarted = RemoteCatalogDiscovery(authority=self.authority)
        self.addCleanup(restarted.close)
        before = self.harness.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")):
            with self.assertRaises(FunctionToolProfileUnavailable):
                prepare_function_tool_profile(**(self.arguments() | {"remote_catalog": None}))
            recovered = prepare_function_tool_profile(
                **(self.arguments() | {"remote_catalog": restarted})
            )
            self.assertEqual(
                tuple(item.binding for item in recovered.remote_tools),
                tuple(item.binding for item in prepared.remote_tools),
            )
            recovered.require_current()
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                restarted.observation(operation_id=self.observation.operation_id)
            with (
                ThreadPoolExecutor(max_workers=1) as pool,
                self.assertRaises(FunctionToolProfileUnavailable),
            ):
                pool.submit(prepared.require_current).result(timeout=2)
            item = self.catalog._observations[self.observation.operation_id]
            self.catalog._observations[self.observation.operation_id] = replace(
                item, cutoff_ns=time.monotonic_ns() - 1
            )
            prepared.require_current()
            with (
                patch(
                    "time.time_ns", return_value=self.observation.expires_at_epoch_ms * 1_000_000
                ),
                self.assertRaises(FunctionToolProfileUnavailable),
            ):
                prepare_function_tool_profile(**(self.arguments() | {"remote_catalog": restarted}))
            self.assertEqual(
                restarted.inspect_operation(operation_id=self.observation.operation_id).status,
                "observed",
            )
        self.assertEqual(self.harness.events.list_events(), before)

    def test_later_catalog_changes_disable_prepared_tools_without_silent_substitution(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool("changed")]})
        ) as seen:
            latest = self.catalog.discover(**self.command)
        self.assertEqual(latest.status, "observed", latest)
        self.assertEqual(len(seen), 1)
        before = self.harness.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")):
            with self.assertRaises(FunctionToolProfileUnavailable):
                prepared.require_current()
            with self.assertRaises(RemoteFunctionToolUnavailable):
                prepared.remote_tools[0].require_current()
        self.assertEqual(self.harness.events.list_events(), before)

    def test_saved_connection_projection_uses_original_lineage_after_expiry_and_catalog_change(
        self,
    ):
        bindings = tuple(
            item.payload for item in self.harness.preset.document.function_tool_bindings.bindings
        )
        selected = tuple(item for item in bindings if item["source_class"] == "remote_mcp")
        expected = {item["binding_id"]: self.connection.connection_id for item in selected}
        calls = []
        original = SQLiteCatalogOperationStore.historical_observation_at

        def counted(store, revision):
            calls.append(revision)
            return original(store, revision)

        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Projection did network work")),
            patch.object(SQLiteCatalogOperationStore, "historical_observation_at", counted),
            patch("time.time_ns", return_value=self.observation.expires_at_epoch_ms * 1_000_000),
        ):
            before = self.harness.events.list_events()
            self.assertEqual(
                saved_tool_connection_ids(
                    storage_provider=sqlite_storage_provider(self.harness.home),
                    home=self.harness.home,
                    bindings=bindings,
                ),
                expected,
            )
            self.assertEqual(calls, [selected[0]["observed_catalog_revision"]])
            self.assertEqual(self.harness.events.list_events(), before)

        # Later account/catalog choices must not replace the saved coordinate.
        other = create_connection(
            storage_provider=sqlite_storage_provider(self.harness.home),
            home=self.harness.home,
            plugin_source_roots=(self.harness.root,),
            connection_type_id="ai.branespace.integration.mcp.public",
            display_name="Another account for the same contributed source",
            settings={"endpoint": "https://other.example/mcp"},
            secret_refs={},
            **ORIGIN,
        )
        self.assertNotEqual(other.connection_id, self.connection.connection_id)
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool("changed")]})):
            self.assertEqual(self.catalog.discover(**self.command).status, "observed")
        before = self.harness.events.list_events()
        self.assertEqual(
            saved_tool_connection_ids(
                storage_provider=sqlite_storage_provider(self.harness.home),
                home=self.harness.home,
                bindings=bindings,
            ),
            expected,
        )
        for key in (
            "connection_binding_digest",
            "remote_source_binding_digest",
            "remote_client_binding_digest",
            "observed_catalog_digest",
        ):
            with self.subTest(key=key):
                self.assertEqual(
                    saved_tool_connection_ids(
                        storage_provider=sqlite_storage_provider(self.harness.home),
                        home=self.harness.home,
                        bindings=(dict(selected[0]) | {key: "sha256:" + "0" * 64},),
                    ),
                    {},
                )
        self.assertEqual(self.harness.events.list_events(), before)
        with closing(connect_existing_database(database_path(self.harness.home))) as database:
            database.execute("DELETE FROM relations WHERE id = ?", (self.observation.operation_id,))
            database.commit()
        self.assertEqual(
            saved_tool_connection_ids(
                storage_provider=sqlite_storage_provider(self.harness.home),
                home=self.harness.home,
                bindings=bindings,
            ),
            {},
        )

    def test_identical_refresh_preserves_valid_preparation_and_immutable_saved_lineage(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        original = prepared.remote_tools[0]
        self.assertEqual(original._expires_at_epoch_ms, self.observation.expires_at_epoch_ms)
        saved = self.harness.preset
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool("first"), tool("second")]})
        ) as seen:
            refreshed = self.catalog.discover(**self.command)
        self.assertEqual(refreshed.status, "observed", refreshed)
        before = self.harness.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")):
            current = prepare_function_tool_profile(**self.arguments())
            with patch.object(
                self.catalog,
                "_saved_binding_observation_at",
                wraps=self.catalog._saved_binding_observation_at,
            ) as read:
                self.assertEqual(len(prepared.remote_tools), 2)
                prepared.require_current()
                self.assertEqual(read.call_count, 1)
                self.assertEqual(
                    read.call_args.kwargs["readiness_revision"], original._readiness_revision
                )
            current.require_current()
            self.assertEqual(current, prepared)
            self.assertEqual(current.record, saved)
            self.assertNotEqual(
                current.remote_tools[0]._readiness_revision, original._readiness_revision
            )
            self.assertEqual(original._operation_id, self.observation.operation_id)
            self.assertEqual(current.remote_tools[0]._operation_id, original._operation_id)
            self.assertEqual(current.remote_tools[0].binding, original.binding)
            self.assertEqual(current.remote_tools[0].authority_scope, original.authority_scope)
            self.assertEqual(
                current.remote_tools[0]._expires_at_epoch_ms, refreshed.expires_at_epoch_ms
            )
            self.assertEqual(original._expires_at_epoch_ms, self.observation.expires_at_epoch_ms)
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.harness.events.list_events(), before)

    def test_leaf_review_groups_exact_witness_and_checks_every_retained_tool(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        first, second = prepared.remote_tools
        before = self.harness.events.list_events()
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Review rediscovered")),
            patch.object(
                self.catalog,
                "_saved_binding_observation_at",
                wraps=self.catalog._saved_binding_observation_at,
            ) as read,
        ):
            leaves = tuple(prepared_function_tool_leaves(prepared))
            self.assertEqual(len(leaves), 3)
            self.assertEqual(read.call_count, 1)
            self.assertEqual([leaf[3] for leaf in leaves[1:]], ["https://mcp.example/endpoint"] * 2)
            for changed in (
                replace(second, _cutoff_ns=0),
                replace(second, _operation_id=str(uuid4())),
                replace(second, _review_destination="https://changed.invalid/"),
            ):
                with self.subTest(cutoff=changed._cutoff_ns):
                    read.reset_mock()
                    with self.assertRaises(ValueError):
                        tuple(
                            prepared_function_tool_leaves(
                                replace(prepared, remote_tools=(first, changed))
                            )
                        )
                    self.assertEqual(read.call_count, 1)
            with patch.object(
                PreparedRemoteFunctionTool,
                "_require_route_current",
                side_effect=(None, ValueError("changed second route")),
            ) as route:
                with self.assertRaises(ValueError):
                    tuple(prepared_function_tool_leaves(prepared))
                self.assertEqual(route.call_count, 2)
        self.assertEqual(self.harness.events.list_events(), before)

    def test_expired_saved_lineage_uses_explicit_identical_refresh_without_extending_old_run(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        old = prepared.remote_tools[0]
        cutoff, witness = old._cutoff_ns, old._readiness_revision
        saved = self.harness.preset
        before = self.harness.events.list_events()
        future = self.observation.expires_at_epoch_ms * 1_000_000
        with patch("time.time_ns", return_value=future):
            with self.assertRaises(FunctionToolProfileToolsExpired):
                prepare_function_tool_profile(**self.arguments())
            with fault_server(
                self.http,
                lambda body, _: reply(body, {"tools": [tool("first"), tool("second")]}),
            ) as seen:
                refreshed = self.catalog.discover(**self.command)
            self.assertEqual(refreshed.status, "observed", refreshed)
            after_refresh = self.harness.events.list_events()
            self.assertEqual(
                [event.event_type for event in after_refresh[len(before) :]],
                [
                    "kernel.agent_tool.catalog.reserved",
                    "kernel.agent_tool.catalog.dispatch_started",
                    "kernel.agent_tool.catalog.observed",
                ],
            )
            restarted = RemoteCatalogDiscovery(authority=self.authority)
            self.addCleanup(restarted.close)
            with patch(
                "socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")
            ):
                current = prepare_function_tool_profile(
                    **(self.arguments() | {"remote_catalog": restarted})
                )
                current.require_current()
                self.assertEqual(current.record, saved)
                self.assertEqual(current.remote_tools[0].binding, old.binding)
                self.assertEqual(current.remote_tools[0].authority_scope, old.authority_scope)
                self.assertNotEqual(current.remote_tools[0]._readiness_revision, witness)
                self.assertEqual((old._readiness_revision, old._cutoff_ns), (witness, cutoff))
                self.assertEqual(
                    current.remote_tools[0]._expires_at_epoch_ms, refreshed.expires_at_epoch_ms
                )
                self.assertEqual(old._expires_at_epoch_ms, self.observation.expires_at_epoch_ms)
                current.remote_tools[0]._require_lifetime_current()
                with self.assertRaises(RemoteFunctionToolPreparationExpired):
                    old._require_lifetime_current()
                with self.assertRaises(FunctionToolProfileToolsExpired):
                    prepare_function_tool_profile(
                        **(self.arguments() | {"_retained_remote_tools": prepared.remote_tools})
                    )
                with self.assertRaises(RemoteFunctionToolUnavailable):
                    old.require_current()
                with self.assertRaises(FunctionToolProfileUnavailable):
                    prepared.require_current()
                with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                    restarted.observation(operation_id=refreshed.operation_id)
                with (
                    patch("time.time_ns", return_value=refreshed.expires_at_epoch_ms * 1_000_000),
                    self.assertRaises(FunctionToolProfileToolsExpired),
                ):
                    prepare_function_tool_profile(
                        **(self.arguments() | {"remote_catalog": restarted})
                    )
            self.assertEqual(self.harness.events.list_events(), after_refresh)
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.harness.requests(), [])

    def test_expired_saved_readiness_is_distinct_without_network_or_durable_changes(self):
        harness = self.harness
        binding = next(
            item.payload
            for item in harness.preset.document.function_tool_bindings.bindings
            if item.payload["source_class"] == "remote_mcp"
        )
        before = harness.events.list_events()
        calls = (
            (
                lambda: self.catalog._saved_binding_observation_at(
                    binding["observed_catalog_revision"],
                    binding["remote_client_options_snapshot_id"],
                ),
                RemoteCatalogReadinessExpired,
                "remote_catalog_readiness_expired",
            ),
            (
                lambda: prepare_remote_function_tools(
                    catalog=self.catalog,
                    bindings=harness.preset.document.function_tool_bindings,
                    home=harness.home,
                    roots=(harness.root,),
                    mounted=harness.mounted,
                ),
                RemoteFunctionToolPreparationExpired,
                "remote_tool_preparation_unavailable",
            ),
            (
                lambda: prepare_function_tool_profile(**self.arguments()),
                FunctionToolProfileToolsExpired,
                "profile_tools_expired",
            ),
        )
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")):
            for call, expired, code in calls:
                for wall_expired in (True, False):
                    clock = SimpleNamespace(
                        time_ns=Mock(
                            return_value=(self.observation.expires_at_epoch_ms - (not wall_expired))
                            * 1_000_000
                        ),
                        monotonic_ns=Mock(side_effect=(0, 1_000_000)),
                    )
                    with (
                        self.subTest(layer=expired.__name__, wall_expired=wall_expired),
                        patch(
                            "branespace.app.services.governance.connections.catalog.saved_observations.time",
                            clock,
                        ),
                    ):
                        with self.assertRaises(expired) as error:
                            call()
                        self.assertEqual(error.exception.args, (code,))
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_changed_then_identical_catalog_never_revives_old_saved_lineage(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        for definitions in ([tool("changed")], [tool("first"), tool("second")]):
            with fault_server(
                self.http, lambda body, _, items=definitions: reply(body, {"tools": items})
            ):
                observed = self.catalog.discover(**self.command)
            self.assertEqual(observed.status, "observed", observed)
        before = self.harness.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")):
            with (
                patch("time.time_ns", return_value=observed.expires_at_epoch_ms * 1_000_000),
                self.assertRaises(FunctionToolProfileToolsChanged),
            ):
                prepare_function_tool_profile(**self.arguments())
            with self.assertRaises(RemoteFunctionToolUnavailable):
                prepared.remote_tools[0].require_current()
            retained = prepared.remote_tools[0]
            clock = SimpleNamespace(
                monotonic_ns=lambda: retained._cutoff_ns + 1,
                time_ns=lambda: (retained._expires_at_epoch_ms + 1) * 1_000_000,
            )
            with (
                patch(
                    "branespace.app.services.governance.connections.catalog.bindings.time", clock
                ),
                patch(
                    "branespace.app.services.governance.connections.catalog.saved_observations.time",
                    clock,
                ),
                self.assertRaises(RemoteFunctionToolUnavailable),
            ):
                retained._require_result_release_with_observations({})
        self.assertEqual(self.harness.events.list_events(), before)

    def test_changed_invoke_callable_invalidates_the_retained_route(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        handler = prepared.remote_tools[0].handler
        original = handler.handler
        try:
            object.__setattr__(handler, "handler", lambda *args: {"unexpected": "replacement"})
            with self.assertRaises(FunctionToolProfileUnavailable):
                prepared.require_current()
            with self.assertRaises(RemoteFunctionToolUnavailable):
                prepared.remote_tools[0].require_current()
        finally:
            object.__setattr__(handler, "handler", original)
        prepared.require_current()

    def test_metadata_coordinate_substitution_and_cross_home_owner_are_rejected(self):
        harness = self.harness
        bindings = harness.preset.document.function_tool_bindings
        query = dict(
            catalog=self.catalog,
            bindings=bindings,
            home=harness.home,
            roots=(harness.root,),
            mounted=harness.mounted,
        )
        before = harness.events.list_events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Preparation did network work")
        ):
            for key, value in (
                ("remote_tool_id", "invented"),
                ("remote_client_options_snapshot_id", "33333333-3333-4333-8333-333333333333"),
                ("connection_binding_digest", "sha256:" + "f" * 64),
                ("observed_catalog_revision", 1),
            ):
                selected = bindings.bindings
                payload = dict(selected[1].payload) | {key: value}
                if key == "remote_tool_id":
                    payload["observed_remote_definition_digest"] = tool_value_digest(
                        "agent.tool.remote_definition.v1",
                        {
                            name: payload[name]
                            for name in (
                                "remote_tool_id",
                                "public_name",
                                "public_description",
                                "arguments_schema_digest",
                                "arguments_schema_canonical_json",
                            )
                        },
                    )
                changed = SavedToolBinding(payload)
                with (
                    self.subTest(key=key, value=value),
                    self.assertRaises(RemoteFunctionToolUnavailable),
                ):
                    prepare_remote_function_tools(
                        **(
                            query
                            | {"bindings": SavedToolBindingSet((selected[0], changed, selected[2]))}
                        )
                    )
            for changed in (
                {"home": harness.home / "different"},
                {"roots": (harness.root / "different",)},
                {"mounted": object()},
            ):
                with (
                    self.subTest(changed=changed),
                    self.assertRaises(RemoteFunctionToolUnavailable),
                ):
                    prepare_remote_function_tools(**(query | changed))
        self.assertEqual(harness.events.list_events(), before)


class StaticRecipientPreparationTests(unittest.TestCase):
    def test_saved_static_recipient_is_revalidated_without_browser_custody_or_secret_reads(self):
        fixture = RemoteFunctionToolPreparationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp(remote_only=True, static_bearer=True)
        harness = fixture.harness
        authority = RemoteCatalogAuthority(
            storage_provider=sqlite_storage_provider(harness.home),
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
        )
        self.addCleanup(authority.close)
        catalog = RemoteCatalogDiscovery(authority=authority, vault=fixture.vault)
        self.addCleanup(catalog.close)
        fixture.catalog.close()
        before = harness.events.list_events()
        with (
            patch(
                "socket.getaddrinfo",
                side_effect=AssertionError("Metadata revalidation used networking"),
            ),
            patch.object(
                type(fixture.vault),
                "read_secret",
                side_effect=AssertionError("Metadata revalidation read a secret"),
            ),
        ):
            prepared = prepare_remote_function_tools(
                catalog=catalog,
                bindings=harness.preset.document.function_tool_bindings,
                home=harness.home,
                roots=(harness.root,),
                mounted=harness.mounted,
            )
            self.assertEqual(len(prepared), 2)
            for item in prepared:
                item.require_current()
            # Existing acceptance can support invocation metadata. A new catalog
            # grant still requires its original trusted recipient-review surface.
            selected = catalog._saved_binding_observation_at(
                prepared[0].binding.payload["observed_catalog_revision"],
                prepared[0].binding.payload["remote_client_options_snapshot_id"],
            )
            with self.assertRaises(RemoteCatalogAuthorityUnavailable):
                authority._derive_authority(selected.selection, selected.generation)
        self.assertEqual(harness.events.list_events(), before)
